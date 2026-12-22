"""Storage backends.

WHAT THIS IS
  One interface, two implementations. `SessionRepository` keeps everything in
  Streamlit session state, which is what demo mode has always done.
  `SupabaseRepository` puts the same objects in Postgres.

  `assessment_service` talks to whichever one `get_repository()` returns and
  cannot tell the difference. That is the whole point: the pages, the analytics
  and the grading code never learn where the data lives.

WHY THE INTERFACE IS SHAPED LIKE SESSION STATE AND NOT LIKE SQL
  It would be tempting to expose something richer here - filters, joins, paging
  - now that a real database is underneath. That would leak SQL thinking into
  every caller and make the session-state backend impossible to keep honest.
  So the interface stays deliberately small and list-shaped, and the Supabase
  implementation does the work of making that efficient.

ON SCOPING
  Every method that returns a student's data takes a `student_id` and filters on
  it. That filtering is real work in the session backend and belt-and-braces in
  the Supabase one, where db/policies.sql would refuse the rows anyway. Both are
  kept: the Python filter is what protects demo mode, and the policy is what
  protects everything else.
"""

from __future__ import annotations

import secrets
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Sequence

from postgrest.exceptions import APIError
from postgrest.types import ReturnMethod

from models import (
    DEFAULT_CLASS_NAME,
    Assessment,
    ClassMembership,
    Classroom,
    GradingResult,
    Role,
    StudyCamp,
    Submission,
    SubmissionStatus,
    User,
)
from services import mappers
from services import state as store


# A class code gets read aloud in a classroom and copied off a whiteboard, so
# the alphabet leaves out the pairs that get misread: O/0 and I/1. This must
# stay in step with the check constraint and the generator in
# db/migrations/003_roster.sql.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 6

# A position no real question set reaches, used to step a question out of the
# way while positions are reshuffled. See SupabaseRepository._sync_questions.
_PARKED_POSITION = 100_000


def generate_class_code() -> str:
    """A random class code. `secrets`, not `random`: this is a join credential."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------
class Repository(ABC):
    """Everything the application needs to store and retrieve."""

    # --- Assessments ---
    @abstractmethod
    def list_assessments(self) -> List[Assessment]: ...

    @abstractmethod
    def get_assessment(self, assessment_id: str) -> Optional[Assessment]: ...

    @abstractmethod
    def save_assessment(self, assessment: Assessment) -> Assessment: ...

    @abstractmethod
    def delete_assessment(self, assessment_id: str) -> bool: ...

    # --- Submissions ---
    @abstractmethod
    def list_submissions(
        self,
        assessment_id: Optional[str] = None,
        student_id: Optional[str] = None,
    ) -> List[Submission]: ...

    @abstractmethod
    def get_submission(self, submission_id: str) -> Optional[Submission]: ...

    @abstractmethod
    def save_submission(self, submission: Submission) -> Submission: ...

    @abstractmethod
    def set_submission_status(
        self, submission_id: str, status: SubmissionStatus
    ) -> None: ...

    @abstractmethod
    def delete_submission(self, submission_id: str) -> bool: ...

    # --- Grading ---
    @abstractmethod
    def list_grading_results(
        self, submission_id: Optional[str] = None
    ) -> List[GradingResult]: ...

    @abstractmethod
    def save_grading_result(self, result: GradingResult) -> GradingResult: ...

    def save_grading_results(self, results: Sequence[GradingResult]) -> None:
        """The first marking of a piece of work: every question, or none."""
        for result in results:
            self.save_grading_result(result)

    # --- Users ---
    @abstractmethod
    def list_users(self) -> List[User]: ...

    @abstractmethod
    def save_user(self, user: User) -> User: ...

    # --- Study camps ---
    @abstractmethod
    def list_study_camps(self, student_id: Optional[str] = None) -> List[StudyCamp]: ...

    @abstractmethod
    def save_study_camp(self, camp: StudyCamp) -> StudyCamp: ...

    @abstractmethod
    def delete_study_camp(self, camp_id: str) -> bool: ...

    # --- Classes (db/migrations/013_classes_and_schools.sql) ---
    # A teacher's named classes, oldest first. Each has its own join code.
    @abstractmethod
    def list_classes(self, teacher_id: str) -> List[Classroom]: ...

    @abstractmethod
    def create_class(self, teacher_id: str, name: str) -> Classroom: ...

    @abstractmethod
    def rename_class(self, teacher_id: str, class_id: str, name: str) -> bool: ...

    @abstractmethod
    def delete_class(self, teacher_id: str, class_id: str) -> bool: ...

    @abstractmethod
    def my_class(self, student_id: str) -> Optional[ClassMembership]: ...

    # --- Rosters ---
    # Joining is consensual in both directions: a teacher issues a code, and a
    # student chooses to enter it. Neither writes the other's row. On the
    # Supabase backend these are `security definer` functions rather than table
    # writes, because `profiles.teacher_id` is deliberately not writable - see
    # db/migrations/003_roster.sql.
    @abstractmethod
    def get_class_code(self, teacher_id: str) -> Optional[str]: ...

    @abstractmethod
    def rotate_class_code(self, teacher_id: str, class_id: Optional[str] = None) -> str:
        """Issue a new code for one class, revoking its old one.

        With no class: the teacher's first class, made ("My class") if they have
        none - the same thing rotate_class_code() with no argument does in SQL.
        """

    @abstractmethod
    def join_class(self, student_id: str, code: str) -> Optional[str]: ...

    @abstractmethod
    def leave_class(self, student_id: str) -> None: ...

    @abstractmethod
    def remove_from_roster(self, teacher_id: str, student_id: str) -> bool: ...


# --------------------------------------------------------------------------
# Session state backend (demo mode)
# --------------------------------------------------------------------------
class SessionRepository(Repository):
    """The original store: Python lists living in st.session_state.

    Objects are held by reference, so a caller mutating a returned model is
    mutating the store. That has always been true here and several pages rely on
    it. `SupabaseRepository` deliberately does NOT behave that way, which is why
    `assessment_service` now saves explicitly after every mutation rather than
    trusting the reference.
    """

    def list_assessments(self) -> List[Assessment]:
        return list(store.get_assessments())

    def get_assessment(self, assessment_id: str) -> Optional[Assessment]:
        return next(
            (a for a in store.get_assessments() if a.id == assessment_id), None
        )

    def save_assessment(self, assessment: Assessment) -> Assessment:
        assessments = store.get_assessments()
        for index, existing in enumerate(assessments):
            if existing.id == assessment.id:
                kept = {q.id for q in assessment.questions}
                removed = {q.id for q in existing.questions} - kept
                if removed:
                    self._drop_question_work(assessment.id, removed)
                assessments[index] = assessment
                return assessment
        assessments.append(assessment)
        return assessment

    def delete_assessment(self, assessment_id: str) -> bool:
        assessments = store.get_assessments()
        for index, existing in enumerate(assessments):
            if existing.id == assessment_id:
                assessments.pop(index)
                self._drop_assessment_work(assessment_id)
                return True
        return False

    # The database cascades these deletes (ON DELETE CASCADE); session state
    # has no foreign keys, so the same clean-up is done by hand. Without it a
    # deleted set's marks would live on in the averages and the analytics.
    def _drop_question_work(self, assessment_id: str, question_ids: set) -> None:
        for submission in store.get_submissions():
            if submission.assessment_id == assessment_id:
                for question_id in question_ids:
                    submission.answers.pop(question_id, None)
        results = store.get_grading_results()
        results[:] = [r for r in results if r.question_id not in question_ids]

    def _drop_assessment_work(self, assessment_id: str) -> None:
        submissions = store.get_submissions()
        gone = {s.id for s in submissions if s.assessment_id == assessment_id}
        submissions[:] = [s for s in submissions if s.id not in gone]
        results = store.get_grading_results()
        results[:] = [r for r in results if r.submission_id not in gone]

    def list_submissions(
        self,
        assessment_id: Optional[str] = None,
        student_id: Optional[str] = None,
    ) -> List[Submission]:
        subs = list(store.get_submissions())
        if assessment_id:
            subs = [s for s in subs if s.assessment_id == assessment_id]
        if student_id:
            subs = [s for s in subs if s.student_id == student_id]
        return subs

    def get_submission(self, submission_id: str) -> Optional[Submission]:
        return next(
            (s for s in store.get_submissions() if s.id == submission_id), None
        )

    def save_submission(self, submission: Submission) -> Submission:
        submissions = store.get_submissions()
        for index, existing in enumerate(submissions):
            if existing.id == submission.id:
                submissions[index] = submission
                return submission
        submissions.append(submission)
        return submission

    def set_submission_status(
        self, submission_id: str, status: SubmissionStatus
    ) -> None:
        submission = self.get_submission(submission_id)
        if submission is not None:
            submission.status = status

    def delete_submission(self, submission_id: str) -> bool:
        submissions = store.get_submissions()
        kept = [s for s in submissions if s.id != submission_id]
        if len(kept) == len(submissions):
            return False
        submissions[:] = kept
        results = store.get_grading_results()
        results[:] = [r for r in results if r.submission_id != submission_id]
        return True

    def list_grading_results(
        self, submission_id: Optional[str] = None
    ) -> List[GradingResult]:
        results = list(store.get_grading_results())
        if submission_id:
            results = [r for r in results if r.submission_id == submission_id]
        return results

    def save_grading_result(self, result: GradingResult) -> GradingResult:
        results = store.get_grading_results()
        for index, existing in enumerate(results):
            if (
                existing.submission_id == result.submission_id
                and existing.question_id == result.question_id
            ):
                results[index] = result
                return result
        results.append(result)
        return result

    def list_users(self) -> List[User]:
        return list(store.get_users())

    def save_user(self, user: User) -> User:
        users = store.get_users()
        for index, existing in enumerate(users):
            if existing.id == user.id:
                users[index] = user
                return user
        users.append(user)
        return user

    def list_study_camps(self, student_id: Optional[str] = None) -> List[StudyCamp]:
        camps = list(store.get_study_camps())
        if student_id:
            camps = [c for c in camps if c.student_id == student_id]
        return camps

    def save_study_camp(self, camp: StudyCamp) -> StudyCamp:
        camps = store.get_study_camps()
        for index, existing in enumerate(camps):
            if existing.id == camp.id:
                camps[index] = camp
                return camp
        camps.append(camp)
        return camp

    def delete_study_camp(self, camp_id: str) -> bool:
        camps = store.get_study_camps()
        for index, existing in enumerate(camps):
            if existing.id == camp_id:
                camps.pop(index)
                return True
        return False

    # --- Classes -------------------------------------------------------
    def list_classes(self, teacher_id: str) -> List[Classroom]:
        return [c for c in store.get_classes() if c.teacher_id == teacher_id]

    def create_class(self, teacher_id: str, name: str) -> Classroom:
        classroom = Classroom(teacher_id=teacher_id, name=name)
        store.get_classes().append(classroom)
        return classroom

    def rename_class(self, teacher_id: str, class_id: str, name: str) -> bool:
        for classroom in self.list_classes(teacher_id):
            if classroom.id == class_id:
                # Validated like a new class, so a blank or long name is refused.
                classroom.name = Classroom(teacher_id=teacher_id, name=name).name
                return True
        return False

    def delete_class(self, teacher_id: str, class_id: str) -> bool:
        classes = store.get_classes()
        for index, classroom in enumerate(classes):
            if classroom.id == class_id and classroom.teacher_id == teacher_id:
                classes.pop(index)
                # What the foreign key does in Postgres: anyone left in the class
                # stays on the teacher's roster, in no class.
                for user in store.get_users():
                    if user.class_id == class_id:
                        user.class_id = None
                return True
        return False

    def my_class(self, student_id: str) -> Optional[ClassMembership]:
        users = store.get_users()
        student = next((u for u in users if u.id == student_id), None)
        if student is None or not student.teacher_id:
            return None
        teacher = next((u for u in users if u.id == student.teacher_id), None)
        classroom = next(
            (c for c in store.get_classes() if c.id == student.class_id), None
        )
        return ClassMembership(
            teacher_name=teacher.display_name if teacher else "your teacher",
            class_name=classroom.name if classroom else None,
            teacher_school=teacher.school if teacher else None,
        )

    # --- Rosters -------------------------------------------------------
    def get_class_code(self, teacher_id: str) -> Optional[str]:
        classes = self.list_classes(teacher_id)
        return classes[0].code if classes else None

    def rotate_class_code(self, teacher_id: str, class_id: Optional[str] = None) -> str:
        classes = self.list_classes(teacher_id)
        if class_id is None:
            classroom = classes[0] if classes else self.create_class(
                teacher_id, DEFAULT_CLASS_NAME
            )
        else:
            classroom = next((c for c in classes if c.id == class_id), None)
            if classroom is None:
                raise ValueError("That class is not yours.")
        # One live code per class, so writing the new one revokes the old by
        # replacing it - the same guarantee the Supabase function gives.
        classroom.code = generate_class_code()
        return classroom.code

    def join_class(self, student_id: str, code: str) -> Optional[str]:
        wanted = (code or "").strip().upper()
        classroom = next(
            (c for c in store.get_classes() if c.code and c.code == wanted), None
        )
        if classroom is None:
            return None

        student = next((u for u in store.get_users() if u.id == student_id), None)
        if student is None or not student.is_student:
            return None

        student.teacher_id = classroom.teacher_id
        student.class_id = classroom.id
        return classroom.teacher_id

    def leave_class(self, student_id: str) -> None:
        for user in store.get_users():
            if user.id == student_id:
                user.teacher_id = None
                user.class_id = None

    def remove_from_roster(self, teacher_id: str, student_id: str) -> bool:
        for user in store.get_users():
            if user.id == student_id and user.teacher_id == teacher_id:
                user.teacher_id = None
                user.class_id = None
                return True
        return False


# --------------------------------------------------------------------------
# Supabase backend
# --------------------------------------------------------------------------
class SupabaseRepository(Repository):
    """Postgres via PostgREST.

    TWO THINGS TO KNOW WHEN READING THIS

    1. Parent and child rows are written in two steps - the assessment then its
       questions, the camp then its sessions. PostgREST has no transaction
       across requests, so a save that fails halfway leaves the parent without
       its children. Leaf children (answers, sessions) are therefore
       deleted-then-inserted, so a retry converges instead of accumulating
       duplicates. Questions are the exception - see `_sync_questions`.

    2. Children are fetched with one `in_` query for the whole batch rather than
       one query per parent. Listing a term of submissions is otherwise a
       hundred round trips.
    """

    def __init__(self, client: Any, student_reads: bool = False) -> None:
        self._client = client
        # BUG-001: a student cannot read `questions` for a set they do not own
        # (that table carries the model answers), so their reads go through
        # the `student_questions` view instead. See `_question_rows`.
        self._student_reads = student_reads

    # --- small helpers -------------------------------------------------
    def _rows(self, table: str) -> List[Dict[str, Any]]:
        return self._client.table(table).select("*").execute().data or []

    def _children(
        self, table: str, key: str, parent_ids: List[str]
    ) -> Dict[str, List[Dict[str, Any]]]:
        """All child rows for a batch of parents, grouped by parent id."""
        grouped: Dict[str, List[Dict[str, Any]]] = {pid: [] for pid in parent_ids}
        if not parent_ids:
            return grouped
        response = (
            self._client.table(table).select("*").in_(key, parent_ids).execute()
        )
        for row in response.data or []:
            grouped.setdefault(row[key], []).append(row)
        return grouped

    def _replace_children(
        self, table: str, key: str, parent_id: str, rows: List[Dict[str, Any]]
    ) -> None:
        self._client.table(table).delete().eq(key, parent_id).execute()
        if rows:
            self._client.table(table).insert(rows).execute()

    # --- Assessments ---------------------------------------------------
    def _question_rows(self, assessment_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """Question rows for a batch of assessments, grouped by assessment id.

        For a student (BUG-001) the rows come from `student_questions`, which
        has no model_answer or marking_criteria, so a teacher's or a shared set
        loads without its answers. Their OWN sets are then read from
        `questions` as well - RLS returns only those - and override the view
        rows by id, because grading a student's own typed-up set needs the
        answers they wrote.
        """
        if not self._student_reads:
            return self._children("questions", "assessment_id", assessment_ids)
        grouped = self._children("student_questions", "assessment_id", assessment_ids)
        owned = self._children("questions", "assessment_id", assessment_ids)
        for assessment_id, rows in owned.items():
            if not rows:
                continue
            by_id = {r["id"]: r for r in grouped.get(assessment_id, [])}
            by_id.update({r["id"]: r for r in rows})
            grouped[assessment_id] = list(by_id.values())
        return grouped

    def list_assessments(self) -> List[Assessment]:
        rows = self._rows("assessments")
        questions = self._question_rows([r["id"] for r in rows])
        # A set whose questions this user cannot read is left out rather than
        # failing the whole listing ("must contain at least one question").
        return [
            mappers.assessment_from_rows(row, questions[row["id"]])
            for row in rows
            if questions.get(row["id"])
        ]

    def get_assessment(self, assessment_id: str) -> Optional[Assessment]:
        rows = (
            self._client.table("assessments")
            .select("*")
            .eq("id", assessment_id)
            .execute()
            .data
            or []
        )
        if not rows:
            return None
        questions = self._question_rows([assessment_id]).get(assessment_id, [])
        if not questions:
            return None
        return mappers.assessment_from_rows(rows[0], questions)

    def save_assessment(self, assessment: Assessment) -> Assessment:
        row, question_rows = mappers.assessment_to_rows(assessment)
        existing = (
            self._client.table("questions")
            .select("id,position")
            .eq("assessment_id", assessment.id)
            .execute()
            .data
            or []
        )
        # Removed questions go first. Deleting one cascades to the answers and
        # marks given for it, and the database refuses that for work a teacher
        # has reviewed. Refused here, before anything else is written, the set
        # is left exactly as it was rather than renamed but not re-questioned.
        wanted = {r["id"] for r in question_rows}
        stale = [r["id"] for r in existing if r["id"] not in wanted]
        if stale:
            self._client.table("questions").delete().in_("id", stale).execute()
        self._client.table("assessments").upsert(row).execute()
        self._sync_questions(existing, question_rows)
        return assessment

    def _sync_questions(
        self, existing: List[Dict[str, Any]], rows: List[Dict[str, Any]]
    ) -> None:
        """Bring the question rows in line WITHOUT deleting surviving questions.

        Questions are not leaves: `submission_answers` and `grading_results`
        reference them with ON DELETE CASCADE. Delete-then-insert (as used for
        answers and study sessions) would therefore silently erase every
        student answer and every teacher-approved mark on the set whenever it
        is re-saved - sharing it, renaming it, fixing a typo. So only questions
        that were actually removed are deleted (by `save_assessment`, first);
        the rest are upserted in place here.

        `unique (assessment_id, position)` is checked row by row, so a reorder
        that swaps two positions would collide mid-upsert. Moved questions are
        parked on a high position first to clear the way.
        """
        wanted = {r["id"]: r["position"] for r in rows}
        moved = [
            r for r in existing
            if r["id"] in wanted and r.get("position") != wanted[r["id"]]
        ]
        for offset, r in enumerate(moved):
            self._client.table("questions").update(
                {"position": _PARKED_POSITION + offset}
            ).eq("id", r["id"]).execute()

        if rows:
            self._client.table("questions").upsert(rows).execute()

    def delete_assessment(self, assessment_id: str) -> bool:
        # Questions go with it: the foreign key is ON DELETE CASCADE.
        response = (
            self._client.table("assessments")
            .delete()
            .eq("id", assessment_id)
            .execute()
        )
        return bool(response.data)

    # --- Submissions ---------------------------------------------------
    def list_submissions(
        self,
        assessment_id: Optional[str] = None,
        student_id: Optional[str] = None,
    ) -> List[Submission]:
        query = self._client.table("submissions").select("*")
        if assessment_id:
            query = query.eq("assessment_id", assessment_id)
        if student_id:
            query = query.eq("student_id", student_id)
        rows = query.execute().data or []
        answers = self._children(
            "submission_answers", "submission_id", [r["id"] for r in rows]
        )
        return [
            mappers.submission_from_rows(row, answers.get(row["id"], []))
            for row in rows
        ]

    def get_submission(self, submission_id: str) -> Optional[Submission]:
        rows = (
            self._client.table("submissions")
            .select("*")
            .eq("id", submission_id)
            .execute()
            .data
            or []
        )
        if not rows:
            return None
        answers = (
            self._client.table("submission_answers")
            .select("*")
            .eq("submission_id", submission_id)
            .execute()
            .data
            or []
        )
        return mappers.submission_from_rows(rows[0], answers)

    def save_submission(self, submission: Submission) -> Submission:
        row, answer_rows = mappers.submission_to_rows(submission)
        self._client.table("submissions").upsert(row).execute()
        self._replace_children(
            "submission_answers", "submission_id", submission.id, answer_rows
        )
        return submission

    def set_submission_status(
        self, submission_id: str, status: SubmissionStatus
    ) -> None:
        self._client.table("submissions").update({"status": status.value}).eq(
            "id", submission_id
        ).execute()

    def delete_submission(self, submission_id: str) -> bool:
        # Answers and results go with it (ON DELETE CASCADE). RLS lets a
        # student delete their own work until a teacher has reviewed it.
        response = (
            self._client.table("submissions").delete().eq("id", submission_id).execute()
        )
        return bool(response.data)

    # --- Grading -------------------------------------------------------
    def list_grading_results(
        self, submission_id: Optional[str] = None
    ) -> List[GradingResult]:
        from services import auth_service

        viewer = auth_service.current_user()
        source = (
            "teacher_grading_results"
            if viewer is not None and viewer.is_teacher
            else "student_grading_results"
        )
        query = self._client.table(source).select("*")
        if submission_id:
            query = query.eq("submission_id", submission_id)
        return [mappers.grading_result_from_row(r) for r in query.execute().data or []]

    def save_grading_result(self, result: GradingResult) -> GradingResult:
        # An explicit insert or update, never an upsert. Under RLS, Postgres
        # needs SELECT on EVERY column for INSERT ... ON CONFLICT DO UPDATE,
        # and teacher_note, errors and correct_elements are withheld from
        # direct reads (db/policies.sql), so an upsert is refused outright.
        # Both writes return nothing for the same reason.
        row = mappers.grading_result_to_row(result)
        existing = (
            self._client.table("grading_results")
            .select("submission_id")
            .eq("submission_id", result.submission_id)
            .eq("question_id", result.question_id)
            .limit(1)
            .execute()
            .data
        )
        if existing:
            self._update_grading_result(result, row)
            return result
        try:
            self._client.table("grading_results").insert(
                row, returning=ReturnMethod.minimal
            ).execute()
        except APIError as exc:
            # Another request saved this result between the check and the
            # insert (unique_violation). Treat it as the re-grade it now is.
            if exc.code != "23505":
                raise
            self._update_grading_result(result, row)
        return result

    def save_grading_results(self, results: Sequence[GradingResult]) -> None:
        # One insert is one transaction, so a failure leaves nothing behind.
        if not results:
            return
        try:
            self._client.table("grading_results").insert(
                [mappers.grading_result_to_row(r) for r in results],
                returning=ReturnMethod.minimal,
            ).execute()
        except APIError as exc:
            # Already marked, in another tab (unique_violation). Those marks
            # stay: the teacher may have started deciding on them.
            if exc.code != "23505":
                raise

    def _update_grading_result(self, result: GradingResult, row: Dict[str, Any]) -> None:
        """A re-grade or a teacher's review decision, written in place.

        Only a teacher may change a saved result (grading_results_update_teacher
        in db/policies.sql). For anyone else RLS would match no row and the
        update would "succeed" having changed nothing, so it is refused here
        instead of reporting a save that never happened.
        """
        from services import auth_service

        viewer = auth_service.current_user()
        if viewer is None or not viewer.is_teacher:
            raise PermissionError(
                "This result is already saved, and only a teacher can change it."
            )
        changes = {
            k: v for k, v in row.items() if k not in ("submission_id", "question_id")
        }
        self._client.table("grading_results").update(
            changes, returning=ReturnMethod.minimal
        ).eq("submission_id", result.submission_id).eq(
            "question_id", result.question_id
        ).execute()

    # --- Users ---------------------------------------------------------
    def list_users(self) -> List[User]:
        return [mappers.user_from_row(r) for r in self._rows("profiles")]

    def save_user(self, user: User) -> User:
        # Only display_name and year_group are writable by a signed-in user;
        # `role` is refused by the column grant in db/policies.sql. Sending the
        # whole row would fail, so the update is narrowed to what is allowed.
        self._client.table("profiles").update(
            {"display_name": user.display_name, "year_group": user.year_group}
        ).eq("id", user.id).execute()
        return user

    # --- Study camps ---------------------------------------------------
    def list_study_camps(self, student_id: Optional[str] = None) -> List[StudyCamp]:
        query = self._client.table("study_camps").select("*")
        if student_id:
            query = query.eq("student_id", student_id)
        rows = query.execute().data or []
        sessions = self._children("study_sessions", "camp_id", [r["id"] for r in rows])
        return [
            mappers.study_camp_from_rows(row, sessions.get(row["id"], []))
            for row in rows
        ]

    def save_study_camp(self, camp: StudyCamp) -> StudyCamp:
        row, session_rows = mappers.study_camp_to_rows(camp)
        # Insert, not upsert. There is no UPDATE policy on study_camps, by
        # design: the baseline must not be rewritten after the fact. An existing
        # camp keeps the row it has, and only its sessions move.
        is_new = not self._camp_exists(camp.id)
        if is_new:
            self._client.table("study_camps").insert(row).execute()
        try:
            # Written in place, in one request. When the days were deleted first
            # and then inserted, one failed request lost the whole camp.
            if session_rows:
                self._client.table("study_sessions").upsert(session_rows).execute()
        except Exception:
            if is_new:
                try:
                    self.delete_study_camp(camp.id)
                except Exception:  # noqa: BLE001 - best effort; the first error matters
                    pass
            raise
        return camp

    def _camp_exists(self, camp_id: str) -> bool:
        rows = (
            self._client.table("study_camps")
            .select("id")
            .eq("id", camp_id)
            .execute()
            .data
            or []
        )
        return bool(rows)

    def delete_study_camp(self, camp_id: str) -> bool:
        response = (
            self._client.table("study_camps").delete().eq("id", camp_id).execute()
        )
        return bool(response.data)

    # --- Rosters -------------------------------------------------------
    # These go through RPC rather than table writes. `profiles.teacher_id` is
    # not in the column grant, so no UPDATE from here could set it; the
    # `security definer` functions in db/migrations/003_roster.sql are the only
    # path, and each checks the caller before it writes.
    #
    # Note the `student_id` / `teacher_id` arguments are the caller's own id and
    # are NOT sent for join/leave: the function reads auth.uid() instead, so a
    # caller cannot ask it to act on somebody else's row.
    # Classes are plain table reads and writes: the `classes_own` policy in
    # db/migrations/013_classes_and_schools.sql lets a teacher see and change
    # their own classes and nothing else. Who sits in a class is still only
    # changed by the functions, through join_class and friends.
    def list_classes(self, teacher_id: str) -> List[Classroom]:
        rows = (
            self._client.table("classes")
            .select("id, teacher_id, name, created_at")
            .eq("teacher_id", teacher_id)
            .order("created_at")
            .execute()
            .data
            or []
        )
        codes = (
            self._client.table("class_invites")
            .select("code, class_id")
            .eq("teacher_id", teacher_id)
            .eq("revoked", False)
            .execute()
            .data
            or []
        )
        live = {c["class_id"]: c["code"] for c in codes if c.get("class_id")}
        return [mappers.classroom_from_row(r, live.get(r["id"])) for r in rows]

    def create_class(self, teacher_id: str, name: str) -> Classroom:
        rows = (
            self._client.table("classes")
            .insert({"teacher_id": teacher_id, "name": name})
            .execute()
            .data
        )
        return mappers.classroom_from_row(rows[0])

    def rename_class(self, teacher_id: str, class_id: str, name: str) -> bool:
        rows = (
            self._client.table("classes")
            .update({"name": name})
            .eq("id", class_id)
            .eq("teacher_id", teacher_id)
            .execute()
            .data
        )
        return bool(rows)

    def delete_class(self, teacher_id: str, class_id: str) -> bool:
        rows = (
            self._client.table("classes")
            .delete()
            .eq("id", class_id)
            .eq("teacher_id", teacher_id)
            .execute()
            .data
        )
        return bool(rows)

    def my_class(self, _student_id: str) -> Optional[ClassMembership]:
        # my_class() reads auth.uid(); a student cannot read their teacher's
        # profile row, so this function is how the teacher's name gets here.
        rows = self._client.rpc("my_class", {}).execute().data or []
        if not rows:
            return None
        row = rows[0]
        return ClassMembership(
            teacher_name=row.get("teacher_name") or "your teacher",
            class_name=row.get("class_name"),
            teacher_school=row.get("teacher_school"),
        )

    def get_class_code(self, teacher_id: str) -> Optional[str]:
        classes = self.list_classes(teacher_id)
        return classes[0].code if classes else None

    def rotate_class_code(self, _teacher_id: str, class_id: Optional[str] = None) -> str:
        if class_id is None:
            return self._client.rpc("rotate_class_code", {}).execute().data
        return (
            self._client.rpc("rotate_class_code", {"p_class_id": class_id})
            .execute()
            .data
        )

    def join_class(self, _student_id: str, code: str) -> Optional[str]:
        try:
            return (
                self._client.rpc("join_class", {"p_code": code}).execute().data
            )
        except Exception:  # noqa: BLE001 - an invalid code is a normal outcome
            return None

    def leave_class(self, _student_id: str) -> None:
        self._client.rpc("leave_class", {}).execute()

    def remove_from_roster(self, _teacher_id: str, student_id: str) -> bool:
        return bool(
            self._client.rpc(
                "remove_from_roster", {"p_student_id": student_id}
            ).execute().data
        )


# --------------------------------------------------------------------------
# Which backend is in use
# --------------------------------------------------------------------------
_forced: Optional[Repository] = None


def get_repository() -> Repository:
    """The active backend, decided per run.

    Supabase is used only when it is configured AND somebody is signed in.
    Credentials alone are not enough: db/policies.sql grants to `authenticated`,
    so an anonymous session can read nothing and write nothing. Handing the app
    a Supabase repository in that state would produce an app that silently loses
    every write, which is worse than demo mode and much harder to diagnose.

    NOTHING IS CACHED ACROSS RUNS HERE, DELIBERATELY
      The answer depends on who is signed in, and that is a property of the
      browser session, not of the server process. One Streamlit process serves
      every connected browser, so a module-level cache would hand the second
      person to sign in the first person's client - and with it, the first
      person's rows. The client itself is cached, in `st.session_state`, which
      is per session; what is rebuilt each run is only the thin wrapper.
    """
    if _forced is not None:
        return _forced

    from services.auth_service import authenticated_client, current_role

    client = authenticated_client()
    if client is None:
        return SessionRepository()
    # Anything other than a confirmed teacher reads like a student: the
    # narrower path is the safe default.
    return SupabaseRepository(client, student_reads=current_role() is not Role.TEACHER)


def set_repository(repository: Optional[Repository]) -> None:
    """Test hook: force a backend, or pass None to go back to detecting it."""
    global _forced
    _forced = repository
