"""Handing in, marking and results: fixes from the 22 Dec 2026 bug hunt.

The hunt walked the signed-in pages in a real browser, on a local Postgres
loaded with db/setup_all.sql. These tests keep what it found from coming back.
Each section says what used to go wrong.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import List, Sequence

import pandas as pd
import pytest
from postgrest.exceptions import APIError
from streamlit.runtime.scriptrunner import StopException
from streamlit.testing.v1 import AppTest

from components import layout
from components.layout import as_typed, distinct_labels, local_time
from models import (
    Assessment,
    GradingResult,
    Question,
    ReviewStatus,
    Role,
    StudyCamp,
    StudySession,
    Submission,
    User,
)
from services import admin_service
from services import analytics_service as analytics
from services import assessment_service as service
from services import grading_service, mappers, state, study_camp_service
from services import mock_exam_service as exams
from services import report_service as reports
from services.repository import SessionRepository, SupabaseRepository, set_repository
from tests.test_repository import FakeSupabase

APP = str(Path(__file__).resolve().parent.parent / "app.py")
SET = "as_linear01"
QUESTIONS = ("q_lin_1", "q_lin_2")


def _work(student: str = "usr_s01", name: str = "Adi", days_ago: int = 0, **extra) -> Submission:
    """Work handed in on the demo teacher's first set."""
    fields = dict(
        assessment_id=SET,
        student_identifier=name,
        submission_text=f"Written by {student}",
        answers={question: f"Answer by {student}" for question in QUESTIONS},
        student_id=student,
        submitted_at=datetime.now() - timedelta(days=days_ago),
    )
    return Submission(**{**fields, **extra})


def _marks(work: Submission, *statuses: ReviewStatus) -> List[GradingResult]:
    """One result per question, 1.5 out of 2 each."""
    return [
        GradingResult(
            submission_id=work.id,
            question_id=question,
            max_marks=2,
            suggested_score=1.5,
            confidence=0.6,
            student_feedback="Nearly there.",
            teacher_note="Check the method mark.",
            review_status=status,
        )
        for question, status in zip(QUESTIONS, statuses)
    ]


APPROVED, WAITING, FLAGGED = (
    ReviewStatus.APPROVED,
    ReviewStatus.AWAITING_REVIEW,
    ReviewStatus.FLAGGED,
)


def _demo(
    role: str,
    page: str,
    work: Sequence[Submission] = (),
    marks: Sequence[GradingResult] = (),
) -> AppTest:
    """A demo page as the sample teacher or student, holding only this work.

    A student's session has no model answers, as on Supabase, so a teacher's
    set is handed in rather than scored on the spot.
    """
    at = AppTest.from_file(APP, default_timeout=90)
    at.run()
    user = next(u for u in at.session_state["users"] if u.role.value == role)
    at.session_state["current_user_id"] = user.id
    at.session_state["entered_demo"] = True
    at.session_state["submissions"] = list(work)
    at.session_state["grading_results"] = list(marks)
    if role == "student":
        for assessment in at.session_state["assessments"]:
            for question in assessment.questions:
                question.model_answer = ""
    at.run()
    at.switch_page(f"views/{page}.py").run()
    assert not at.exception, at.exception
    return at


def _picker(at: AppTest, label: str):
    return next(s for s in at.selectbox if s.label.startswith(label))


def _press(at: AppTest, label: str) -> None:
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception, at.exception


def _text(elements) -> str:
    return " | ".join(str(e.value) for e in elements)


def _offline(*_args, **_kwargs):
    raise RuntimeError("connection lost")


# --------------------------------------------------------------------------
# The marking page went back to the first student after every decision
# --------------------------------------------------------------------------
def test_marking_stays_on_the_student_the_teacher_picked() -> None:
    at = _demo(
        "teacher",
        "review_grading",
        [_work("usr_s01", "Adi"), _work("usr_s02", "Bela"), _work("usr_s03", "Citra")],
    )
    _picker(at, "Submission").select_index(1).run()

    _press(at, "Grade this submission")
    assert at.header[0].value.startswith("Bela")
    _press(at, "Accept as-is")
    assert at.header[0].value.startswith("Bela")
    assert "1/2 reviewed" in _picker(at, "Submission").options[1]

    # Told the truth about what the student sees meanwhile: nothing yet.
    assert "The student sees no score until you have decided" in _text(at.caption)


def test_the_picker_follows_every_pick_in_a_row() -> None:
    """Remembering the choice must not swallow the next one."""
    at = _demo("teacher", "review_grading", [_work("usr_s01", "Adi"), _work("usr_s02", "Bela")])
    for index in (1, 0, 1, 0):
        _picker(at, "Submission").select_index(index).run()
        assert _picker(at, "Submission").index == index

    # Nor may a hand-in that arrives at the same moment; and the choice is
    # still there after a look at another page.
    at.session_state["submissions"] = [
        _work("usr_s03", "Citra", days_ago=1), *at.session_state["submissions"]
    ]
    _picker(at, "Submission").select_index(1).run()
    for _ in range(2):
        picker = _picker(at, "Submission")
        assert len(picker.options) == 3
        assert picker.options[picker.index].startswith("Bela")
        at.switch_page("views/dashboard.py").run()
        at.switch_page("views/review_grading.py").run()


# --------------------------------------------------------------------------
# The list changed between loading the page and pressing the button, and the
# button then acted on the first person in the list
# --------------------------------------------------------------------------
def test_a_list_that_changes_back_keeps_the_latest_choice(monkeypatch) -> None:
    """The first widget came back with it, and with the choice made before."""

    class Server:
        """Keeps every widget's value, as Streamlit does when a page stops early."""

        session_state: dict = {}

        def selectbox(self, _label, options, index, format_func, key, help):
            return self.session_state.setdefault(key, options[index])

    server = Server()
    monkeypatch.setattr(layout, "st", server)
    draw = lambda labels: layout.steady_selectbox("Set", labels, key="set")  # noqa: E731
    one, two = {"a": "Algebra", "b": "Fractions"}, {"a": "Algebra", "b": "Fractions", "c": "New"}

    assert draw(one) == "a"
    assert draw(two) == "a"
    server.session_state["set_1"] = "b"  # the student switches to Fractions
    assert draw(two) == draw(one) == draw(two) == "b"


def test_a_set_that_is_removed_is_not_swapped_for_another() -> None:
    """The press meant for it was used on the first set in the list."""
    teacher = _demo("teacher", "upload_responses")
    sets = teacher.session_state["assessments"]
    first, picked = _picker(teacher, "Assessment").options[:2]
    _picker(teacher, "Assessment").select_index(1).run()
    _picker(teacher, "Student").set_value("usr_s03").run()
    next(t for t in teacher.text_area if t.label == "Student response *").input("x = 5").run()
    sets[:] = [a for a in sets if not picked.startswith(a.title)]
    _press(teacher, "Confirm submission")
    assert "assessment you had chosen has been removed" in _text(teacher.markdown)
    assert teacher.session_state["submissions"] == []
    assert _picker(teacher, "Assessment").options[0] == first
    _press(teacher, "Confirm submission")
    assert len(teacher.session_state["submissions"]) == 1

    student = _demo("student", "student_home")
    sets = student.session_state["assessments"]
    picked = _picker(student, "Which piece of work").options[1]
    _picker(student, "Which piece of work").select_index(1).run()
    next(t for t in student.text_area if t.key.startswith("hand_in_")).input("x = 5")
    sets[:] = [a for a in sets if not picked.startswith(a.title)]
    _press(student, "Hand in")
    assert "removed or archived" in _text(student.warning)
    assert [c.value for c in student.code] == ["x = 5"], "what was typed can be copied"
    assert student.session_state["submissions"] == []
    student.run()
    assert "removed or archived" not in _text(student.warning)


def test_a_new_teacher_is_told_that_students_come_first(monkeypatch) -> None:
    """The page asked for an anonymous code, and the database refused every upload."""
    at = _demo("teacher", "upload_responses")
    monkeypatch.setattr(state, "is_demo_mode", lambda: False)
    at.session_state["users"] = [u for u in at.session_state["users"] if u.role.value != "student"]
    at.run()
    assert "No students have joined your classes yet" in _text(at.info)
    assert not [b for b in at.button if b.label == "Confirm submission"]


def test_signing_out_forgets_what_was_picked_and_typed(monkeypatch) -> None:
    kept = {"current_user_id": "usr_s01"}
    personal = dict.fromkeys(
        ("student_home_set", "student_home_set_2", "upload_student", "hand_in_as_1_q_1",
         "review_grading_submission", "my_class_remove", "study_camp_topics", "practice_checked"),
        "Adi",
    )
    server = SimpleNamespace(session_state={**kept, **personal})
    monkeypatch.setattr(state, "st", server)
    state.clear_user_session_keys()
    assert server.session_state == kept


def test_practice_stays_on_the_student_when_the_class_changes() -> None:
    at = _demo("teacher", "practice_generator")
    _picker(at, "Whose results").set_value("usr_s03").run()
    _a_student_joins(at)
    at.run().run()
    assert _picker(at, "Whose results").value == "usr_s03"


def _a_student_joins(at: AppTest) -> None:
    classmate = next(u for u in at.session_state["users"] if u.is_student)
    at.session_state["users"] = [
        *at.session_state["users"],
        classmate.model_copy(update={"id": "usr_new", "display_name": "S-9999"}),
    ]


def test_the_student_picked_is_the_one_removed() -> None:
    at = _demo("teacher", "my_class")
    _press(at, "Remove from class")
    assert "Choose a student first" in _text(at.error)

    _picker(at, "Student").set_value("usr_s03").run()
    _a_student_joins(at)
    _press(at, "Remove from class")
    in_class = {u.id for u in at.session_state["users"] if u.teacher_id}
    assert in_class == {"usr_s01", "usr_s02", "usr_s04", "usr_new"}


def test_an_upload_goes_to_the_student_picked() -> None:
    at = _demo("teacher", "upload_responses")
    next(t for t in at.text_area if t.label == "Student response *").input("x = 5").run()
    _press(at, "Confirm submission")
    assert "Choose the student" in _text(at.markdown)
    assert at.session_state["submissions"] == []

    _picker(at, "Student").set_value("usr_s03").run()
    _a_student_joins(at)
    _press(at, "Confirm submission")
    assert [s.student_id for s in at.session_state["submissions"]] == ["usr_s03"]


def test_answers_survive_a_set_added_while_the_student_was_writing() -> None:
    at = _demo("student", "student_home")
    sets = at.session_state["assessments"]
    _picker(at, "Which piece of work").set_value(sets[1].id).run()
    next(t for t in at.text_area if t.key.startswith("hand_in_")).input("My long answer")
    # Same title as well, so the label of the set being written on changes too.
    at.session_state["assessments"] = [sets[1].model_copy(update={"id": "as_new"}), *sets]
    _press(at, "Hand in")
    [saved] = at.session_state["submissions"]
    assert saved.assessment_id == sets[1].id
    assert "My long answer" in saved.answers.values()


def test_admin_acts_on_the_teacher_and_the_code_picked(monkeypatch) -> None:
    teachers = [admin_service.TeacherRow(f"usr_t{n}", f"Teacher {n}", 0) for n in (2, 3)]
    # Two codes with one label: only the last could be cancelled.
    codes = [
        admin_service.InviteRow(n, "Ms Rao", 1, 0, None, None, None, None) for n in (1, 2)
    ]
    done = []
    ok = admin_service.AdminOutcome(True, "Done.")
    for name, stand_in in {
        "is_unlocked": lambda: True,
        "list_teachers": lambda: (teachers, None),
        "list_teacher_invites": lambda: (codes, None),
        "demote_teacher": lambda who, _release: done.append(who) or ok,
        "cancel_teacher_invite": lambda code: done.append(code) or ok,
    }.items():
        monkeypatch.setattr(admin_service, name, stand_in)
    for name in ("ADMIN_PASSKEY", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
        monkeypatch.setenv(name, "https://example.test")
    at = AppTest.from_file(str(Path(APP).parent / "views" / "admin.py"), default_timeout=60)
    at.run()

    _press(at, "Cancel code")
    assert "Choose a code first" in _text(at.error)
    _press(at, "Remove teacher access")
    assert "Choose a teacher first" in _text(at.error)
    assert done == []

    _picker(at, "Teacher").select_index(1)
    next(t for t in at.text_input if "REMOVE" in t.label).input("REMOVE")
    teachers.insert(0, admin_service.TeacherRow("usr_t1", "Teacher 1", 0))
    _press(at, "Remove teacher access")
    _picker(at, "Cancel an active code").select_index(0)
    _press(at, "Cancel code")
    assert done == ["usr_t3", 1]


def test_the_marking_list_is_oldest_first() -> None:
    at = _demo(
        "teacher",
        "review_grading",
        [_work("usr_s02", "Bela"), _work("usr_s01", "Adi", days_ago=1)],
    )
    assert [o.split(" ")[0] for o in _picker(at, "Submission").options] == ["Adi", "Bela"]


def test_questions_are_marked_and_shown_in_the_order_of_the_set() -> None:
    work = _work()
    backwards = _marks(work, APPROVED, APPROVED)[::-1]

    teacher = _demo("teacher", "review_grading", [work], backwards)
    teacher.toggle[0].set_value(False).run()
    student = _demo("student", "student_home", [work], backwards)
    for at, heading in ((teacher, "### Question "), (student, "**Q")):
        shown = [m.value for m in at.markdown if str(m.value).startswith(heading)]
        assert [text[len(heading)] for text in shown] == ["1", "2"]


# --------------------------------------------------------------------------
# Two options with one label: picking either opened the last of them
# --------------------------------------------------------------------------
def test_labels_that_repeat_get_a_detail_then_their_id() -> None:
    assert distinct_labels({"a": "Adi", "b": "Bela"}, {"a": "10A"}) == {"a": "Adi", "b": "Bela"}
    assert distinct_labels(
        {"a": "Adi", "b": "Adi", "c": "Adi", "d": "Bela"}, {"a": "10A", "b": "10B", "c": "10B"}
    ) == {"a": "Adi · 10A", "b": "Adi · 10B (b)", "c": "Adi · 10B (c)", "d": "Bela"}


def test_two_sets_with_one_title_can_both_be_handed_in() -> None:
    at = _demo("student", "student_home")
    first, second = at.session_state["assessments"][:2]
    second.title, second.topic = first.title, first.topic
    second.assessment_type = first.assessment_type
    at.run()

    opened = set()
    for index in range(len(_picker(at, "Which piece of work").options)):
        _picker(at, "Which piece of work").select_index(index).run()
        opened.add(next(t.key for t in at.text_area if t.key.startswith("hand_in_")))
    assert len(opened) == len(at.session_state["assessments"])


def test_two_students_with_one_name_can_both_be_marked_and_removed() -> None:
    at = _demo("teacher", "review_grading", [_work("usr_s01"), _work("usr_s02")])
    for index, student in enumerate(("usr_s01", "usr_s02")):
        _picker(at, "Submission").select_index(index).run()
        _press(at, "Grade this submission")
        assert f"Written by {student}" in _text(at.text)

    for user in at.session_state["users"]:
        if user.is_student:
            user.display_name = "Adi"
    at.switch_page("views/my_class.py").run()
    assert not at.exception, at.exception
    names = _picker(at, "Student").options
    assert len(names) > 1 and len(set(names)) == len(names)


# --------------------------------------------------------------------------
# A marking that failed half-way: some questions could never be marked, and
# the student was shown the rest as their full mark
# --------------------------------------------------------------------------
def test_a_first_marking_is_one_request_so_it_is_saved_whole_or_not_at_all() -> None:
    db = FakeSupabase()
    marks = _marks(_work(), WAITING, WAITING)
    SupabaseRepository(db).save_grading_results(marks)
    assert db.operations == [("grading_results", "insert")]
    assert len(db.tables["grading_results"]) == 2


def test_marking_twice_keeps_the_marks_that_are_there() -> None:
    db = FakeSupabase()
    repo = SupabaseRepository(db)
    decided = _marks(_work(), APPROVED, APPROVED)
    repo.save_grading_results(decided)
    repo.save_grading_results(
        [r.model_copy(update={"review_status": WAITING}) for r in decided]
    )
    assert {r["review_status"] for r in db.tables["grading_results"]} == {"approved"}


def test_any_other_refusal_to_save_a_marking_is_raised() -> None:
    def refuse(_name):
        raise APIError({"code": "42501", "message": "not allowed"})

    with pytest.raises(APIError):
        SupabaseRepository(SimpleNamespace(table=refuse)).save_grading_results(
            _marks(_work(), WAITING)
        )


def test_a_failed_save_on_the_marking_page_is_said_plainly(monkeypatch) -> None:
    at = _demo("teacher", "review_grading", [_work()])
    with monkeypatch.context() as broken:
        broken.setattr(SessionRepository, "save_grading_result", _offline)
        _press(at, "Grade this submission")
        assert "could not be graded just now" in _text(at.error)
    _press(at, "Grade this submission")

    with monkeypatch.context() as broken:
        broken.setattr(SessionRepository, "save_grading_result", _offline)
        _press(at, "Accept as-is")
        assert "could not be saved just now" in _text(at.error)
        assert "Currently recorded" not in _text(at.caption)
    assert not any(r.is_reviewed for r in at.session_state["grading_results"])


# --------------------------------------------------------------------------
# Unchecked AI marks came out through the average and the weakest topic
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "statuses, self_study, counted",
    [
        ((WAITING, WAITING), False, 0),
        ((APPROVED, WAITING), False, 0),
        ((APPROVED, FLAGGED), False, 0),
        ((APPROVED, APPROVED), False, 2),
        ((WAITING, WAITING), True, 2),  # a student's own estimate still counts
    ],
)
def test_handed_in_work_counts_once_the_teacher_has_decided_it_all(
    statuses, self_study, counted
) -> None:
    from data.sample_data import build_sample_data

    assessments = next(
        part for part in build_sample_data() if part and type(part[0]).__name__ == "Assessment"
    )
    work = _work(is_self_study=self_study)
    frame = analytics.student_dataframe(
        "usr_s01", _marks(work, *statuses), assessments, [work]
    )
    assert len(frame) == counted


def test_my_work_shows_no_average_while_the_teacher_is_still_marking() -> None:
    work = _work()
    at = _demo("student", "student_home", [work], _marks(work, APPROVED, WAITING))
    shown = {m.label: m.value for m in at.metric}
    assert shown["Average score"] == "No marks yet"
    assert shown["Weakest topic"] == "Pending first test"
    assert "Waiting for your teacher" in _text(at.caption)


# --------------------------------------------------------------------------
# A hand-in that failed half-way was counted as handed in, without its answers
# --------------------------------------------------------------------------
def test_new_work_that_fails_to_save_is_taken_back_out(monkeypatch) -> None:
    taken_back = []
    monkeypatch.setattr(
        service,
        "get_repository",
        lambda: SimpleNamespace(save_submission=_offline, delete_submission=taken_back.append),
    )
    work = _work()
    with pytest.raises(RuntimeError, match="connection lost"):
        service.save_new_submission(work)
    assert taken_back == [work.id]


@pytest.mark.parametrize("failed_clean_ups", [1, 2])
def test_a_hand_in_that_fails_half_way_can_be_tried_again(monkeypatch, failed_clean_ups) -> None:
    """The work is saved, its answers are not, and taking it back fails too.

    While it can't be taken back it must not count as handed in: the page would
    say so, drop what was typed, and remove the work on the next run.
    """
    at = _demo("student", "student_home")
    save, delete = SessionRepository.save_submission, SessionRepository.delete_submission
    left = {"save": 1, "delete": failed_clean_ups}

    def fails(request: str) -> bool:
        left[request] -= 1
        return left[request] >= 0

    def flaky_save(self, work):
        if self.list_submissions(student_id=work.student_id):  # the database's own rule
            raise RuntimeError("You have already handed in this work.")
        if fails("save"):
            save(self, work.model_copy(update={"answers": {}}))
            raise RuntimeError("connection lost")
        return save(self, work)

    def flaky_delete(self, work_id):
        if fails("delete"):
            raise RuntimeError("connection lost")
        return delete(self, work_id)

    monkeypatch.setattr(SessionRepository, "save_submission", flaky_save)
    monkeypatch.setattr(SessionRepository, "delete_submission", flaky_delete)

    next(t for t in at.text_area if t.key.startswith("hand_in_")).input("x = 5")
    for _ in range(failed_clean_ups):
        _press(at, "Hand in")
        assert "could not be handed in" in _text(at.error)
        assert "You handed in" not in _text(at.success)
    at.run()
    assert len(at.session_state["submissions"]) == 1, "the teacher can still read it"
    _press(at, "Hand in")
    saved = at.session_state["submissions"]
    assert len(saved) == 1 and "x = 5" in saved[0].answers.values()
    assert "Handed in" in _text(at.success)


def test_work_that_cannot_be_saved_is_said_plainly(monkeypatch) -> None:
    """A teacher's upload and a student's own self-study: each crashed the page."""
    teacher = _demo("teacher", "upload_responses")
    _picker(teacher, "Student").set_value("usr_s03").run()
    next(t for t in teacher.text_area if t.label == "Student response *").input("x = 5").run()
    student = _demo("student", "student_home")
    for question in student.session_state["assessments"][0].questions:
        question.model_answer = "x = 5"
    student.run()
    next(t for t in student.text_area if t.key.startswith("answer_")).input("x = 5").run()

    monkeypatch.setattr(SessionRepository, "save_submission", _offline)
    for at, button in ((teacher, "Confirm submission"), (student, "Get my estimate")):
        _press(at, button)
        assert "just now" in _text(at.error) and "try again" in _text(at.error)
        assert at.session_state["submissions"] == []


# --------------------------------------------------------------------------
# A second click while the work was being marked stops the page half-way
# --------------------------------------------------------------------------
def _stop_the_page_once(monkeypatch, owner, name: str, after: bool = False) -> None:
    """The page stops at this call, as Streamlit does it when something else is clicked."""
    real, left = getattr(owner, name), [1]

    def stopped(*args, **kwargs):
        done = real(*args, **kwargs) if after or not left else None
        if left:
            left.pop()
            raise StopException()
        return done

    monkeypatch.setattr(owner, name, stopped)


def _own_set_answered() -> AppTest:
    at = _demo("student", "student_home")
    for question in at.session_state["assessments"][0].questions:
        question.model_answer = "x = 5"
    at.run()
    next(t for t in at.text_area if t.key.startswith("answer_")).input("x = 5").run()
    return at


@pytest.mark.parametrize("name", ["grade_submission_outcomes", "save_grading_results"])
def test_an_estimate_stopped_while_marking_is_finished_on_the_next_visit(monkeypatch, name) -> None:
    """It used up an attempt and showed nowhere, and the answers were gone."""
    at = _own_set_answered()
    owner = SessionRepository if name == "save_grading_results" else grading_service
    _stop_the_page_once(monkeypatch, owner, name)
    _press(at, "Get my estimate")
    at.switch_page("views/study_camp.py").run()
    at.switch_page("views/student_home.py").run()
    (work,) = at.session_state["submissions"]
    assert "Your estimate is below" in _text(at.success) and "x = 5" in work.submission_text
    assert {r.submission_id for r in at.session_state["grading_results"]} == {work.id}
    assert [b.label for b in at.button if b.label.startswith("Submit attempt")] == ["Submit attempt 2"]


def test_work_not_saved_whole_keeps_what_was_typed(monkeypatch) -> None:
    at = _own_set_answered()
    _stop_the_page_once(monkeypatch, SessionRepository, "save_submission", after=True)
    _press(at, "Get my estimate")
    at.run()
    assert "x = 5" in [t.value for t in at.text_area]
    _press(at, "Get my estimate")
    (work,) = at.session_state["submissions"]
    assert work.attempt_number == 1 and "Your estimate is below" in _text(at.success)


def test_marking_that_keeps_failing_is_said_once_and_loses_nothing(monkeypatch) -> None:
    at = _own_set_answered()
    _stop_the_page_once(monkeypatch, grading_service, "grade_submission_outcomes")
    _press(at, "Get my estimate")
    monkeypatch.setattr(grading_service, "grade_submission_outcomes", _offline)
    at.run()
    assert "are saved, but could not be marked just now" in _text(at.error)
    at.run()
    assert not at.error and not at.exception
    assert len(at.session_state["submissions"]) == 1


@pytest.mark.parametrize("name", ["save_submission", "save_grading_results"])
def test_confirm_pressed_again_while_marking_saves_the_upload_once(monkeypatch, name) -> None:
    """The second copy stayed: only the student can delete work."""
    at = _demo("teacher", "upload_responses")
    _picker(at, "Student").set_value("usr_s03").run()
    next(t for t in at.text_area if t.label == "Student response *").input("x = 5").run()
    _stop_the_page_once(monkeypatch, SessionRepository, name, after=name == "save_submission")
    _press(at, "Confirm submission")
    at.run()
    _press(at, "Confirm submission")
    (work,) = at.session_state["submissions"]
    assert "saved and graded" in _text(at.success)
    assert {r.submission_id for r in at.session_state["grading_results"]} == {work.id}
    _press(at, "Confirm submission")
    assert "already saved and marked" in _text(at.info)
    assert at.session_state["submissions"] == [work]


def test_a_corrected_split_is_not_refused_as_already_saved() -> None:
    at = _demo("teacher", "upload_responses")
    _picker(at, "Student").set_value("usr_s03").run()
    at.radio[0].set_value("Upload a file").run()
    chosen_set = next(
        a for a in at.session_state["assessments"] if a.id == _picker(at, "Assessment").value
    )
    text = "\n".join(f"{n}. answer {n}" for n, _ in enumerate(chosen_set.questions, start=1))
    for first_answer in ("answer 1", "answer 1", "answer 1, corrected"):
        at.session_state["upload_extracted"] = {"text": text, "filename": "answers.txt"}
        at.run()
        next(t for t in at.text_area if t.key and t.key.startswith("upload_split_")).input(
            first_answer
        ).run()
        _press(at, "Confirm submission")
    question = chosen_set.questions[0].id
    saved = [(s.attempt_number, s.answers[question]) for s in at.session_state["submissions"]]
    assert saved == [(1, "answer 1"), (2, "answer 1, corrected")]


def test_a_mock_exam_is_there_once_after_a_save_that_stopped(monkeypatch) -> None:
    sets = [
        Assessment(
            id=f"as_{topic}", title=topic, grade_level=10, topic=topic,
            questions=[Question(id=f"q_{topic}", question_text=topic, model_answer="4", max_marks=2)],
        )
        for topic in ("Algebra", "Number")
    ]
    exam = exams.build_exam("usr_s01", sets, ["Algebra", "Number"], pd.DataFrame(columns=analytics.FRAME_COLUMNS))
    exams.submit_exam(exam, {item.question.id: "4" for item in exam.items})
    fake = FakeSupabase()
    set_repository(SupabaseRepository(fake))
    try:
        _stop_the_page_once(monkeypatch, service, "save_grading_results")
        with pytest.raises(StopException):
            exams.save_to_history(exam, "S-1101", sets)
        assert len(fake.tables["submissions"]) == 1
        assert len(exams.save_to_history(exam, "S-1101", sets)) == 2
        assert len(fake.tables["submissions"]) == len(fake.tables["grading_results"]) == 2
    finally:
        set_repository(None)


# --------------------------------------------------------------------------
# One failed request must not lose what was there, or end in an error page
# --------------------------------------------------------------------------
def _camp() -> StudyCamp:
    days = [
        StudySession(day=day, topic="Number", questions=["2 + 2?"], completed=day == 1,
                     score=1 if day == 1 else None)
        for day in (1, 2, 3)
    ]
    return StudyCamp(student_id="usr_s01", topics=["Number"], duration_days=3, sessions=days)


def test_a_failed_save_does_not_lose_the_study_camp(monkeypatch) -> None:
    """The days were deleted in one request and put back in the next."""
    fake, camp = FakeSupabase(), _camp()
    repository = SupabaseRepository(fake)
    table = fake.table

    def no_days(name: str):
        query = table(name)
        if name == "study_sessions":
            query.insert = query.upsert = _offline
        return query

    monkeypatch.setattr(fake, "table", no_days)
    with pytest.raises(RuntimeError):
        repository.save_study_camp(camp)
    assert fake.tables["study_camps"] == [], "a camp without days is no use"

    monkeypatch.setattr(fake, "table", table)
    repository.save_study_camp(camp)
    study_camp_service.record_session_result(camp, 2, 1)
    monkeypatch.setattr(fake, "table", no_days)
    with pytest.raises(RuntimeError):
        repository.save_study_camp(camp)
    monkeypatch.setattr(fake, "table", table)
    assert [s.score for s in repository.list_study_camps("usr_s01")[0].sessions] == [1, None, None]


@pytest.mark.parametrize(
    "role, page, call, button",
    [
        ("teacher", "my_class", "remove_from_roster", "Remove from class"),
        ("teacher", "my_class", "create_class", "Add class"),
        ("student", "my_class", "leave_class", "Leave class"),
        ("student", "my_questions", "save_assessment", "Take a copy"),
        ("student", "study_camp", "save_study_camp", "Mark this session done"),
        ("student", "study_camp", "delete_study_camp", "Start over"),
    ],
)
def test_a_button_whose_save_fails_says_so(monkeypatch, role, page, call, button) -> None:
    at = _demo(role, page)
    if page == "study_camp":
        at.session_state["study_camps"] = [_camp()]
    if button == "Take a copy":
        shared = at.session_state["assessments"][0]
        shared.is_shared, shared.student_created, shared.owner_id = True, True, "usr_s02"
    at.run()
    if button == "Remove from class":
        _picker(at, "Student").set_value("usr_s03").run()
    if button == "Add class":
        next(t for t in at.text_input if t.label == "Add a class").input("Year 9")
    monkeypatch.setattr(SessionRepository, call, _offline)
    _press(at, button)
    assert "could not be saved just now" in _text(at.error)


def test_an_edit_that_failed_half_way_can_be_saved_again(monkeypatch) -> None:
    """It was refused as "changed somewhere else", by its own first half."""
    at = _demo("teacher", "create_assessment")
    at.session_state["assessments"][0].owner_id = at.session_state["current_user_id"]
    at.run()
    save, left = SessionRepository.save_assessment, [1]

    def half(self, assessment):
        if left:
            left.pop()
            stored = self.get_assessment(assessment.id)
            save(self, assessment.model_copy(update={"questions": stored.questions}))
            raise RuntimeError("connection lost")
        return save(self, assessment)

    monkeypatch.setattr(SessionRepository, "save_assessment", half)
    _press(at, "Edit")
    title = next(t for t in at.text_input if t.label.startswith("Assessment title") and t.value)
    title.input("Renamed set").run()
    _press(at, "Save changes")
    assert "could not be saved" in _text(at.error)
    _press(at, "Save changes")
    assert "Saved changes to **Renamed set**" in _text(at.success)


# --------------------------------------------------------------------------
# Choices and drafts that did not match what was on screen
# --------------------------------------------------------------------------
def test_accepting_a_mark_clears_the_draft_beside_it() -> None:
    """The browser shows what was typed for as long as the box keeps its key."""
    work = _work()
    at = _demo("teacher", "review_grading", [work], _marks(work, WAITING, WAITING))
    at.number_input[0].set_value(0.5).run()
    boxes = at.number_input[0].key, at.text_area[0].key
    _press(at, "Accept as-is")
    assert at.number_input[0].value == 1.5
    assert at.number_input[0].key != boxes[0] and at.text_area[0].key != boxes[1]


def test_a_decision_is_saved_even_if_the_status_label_is_not(monkeypatch) -> None:
    """The page said it was not saved, while the student could already read the mark."""
    work = _work()
    real, left = SessionRepository.set_submission_status, [1]

    def once(self, *args):
        if left:
            left.pop()
            raise RuntimeError("connection lost")
        return real(self, *args)

    monkeypatch.setattr(SessionRepository, "set_submission_status", once)
    at = _demo("teacher", "review_grading", [work], _marks(work, WAITING, APPROVED))
    _press(at, "Accept as-is")
    assert not at.error, _text(at.error)
    assert at.session_state["submissions"][0].status.value == "reviewed"

    work = _work()
    monkeypatch.setattr(SessionRepository, "set_submission_status", _offline)
    at = _demo("teacher", "review_grading", [work], _marks(work, WAITING, APPROVED))
    _press(at, "Accept as-is")
    assert not at.error, _text(at.error)


@pytest.mark.parametrize("page", ["study_camp", "mock_exam"])
def test_topics_picked_stay_when_a_mark_comes_in(page) -> None:
    at = _demo("student", page)
    for question in (q for a in at.session_state["assessments"] for q in a.questions):
        question.model_answer = "x = 5"
    work = _work()
    at.session_state["submissions"] = [work]
    at.session_state["grading_results"] = _marks(work, APPROVED, APPROVED)
    at.run()
    topics = at.multiselect[0]
    other = next(o for o in topics.options if o not in topics.value)
    topics.set_value([other]).run()
    at.session_state["grading_results"] = [
        r.model_copy(update={"suggested_score": 0, "teacher_approved_score": 0})
        for r in at.session_state["grading_results"]
    ]
    at.session_state["submissions"] = [work, _work(days_ago=1, assessment_id="as_percent01", answers={})]
    at.run()
    assert at.multiselect[0].value == [other]


def test_a_camp_starts_on_the_students_own_date(monkeypatch) -> None:
    at = _demo("student", "study_camp")
    work = _work()
    at.session_state["submissions"] = [work]
    at.session_state["grading_results"] = [
        r.model_copy(update={"teacher_approved_score": 0}) for r in _marks(work, APPROVED, APPROVED)
    ]
    at.session_state["study_camps"] = []
    at.run()
    monkeypatch.setattr(layout, "local_time", lambda when: datetime(2031, 5, 4, 1))
    _press(at, "Start my study camp")
    assert str(at.session_state["study_camps"][0].started_on) == "2031-05-04"


def test_two_students_with_one_name_can_be_told_apart(monkeypatch) -> None:
    adi = User(id="usr_1", display_name="Adi", role=Role.STUDENT, class_id="c1", year_group=10)
    other = adi.model_copy(update={"id": "usr_2", "class_id": "c2"})
    classes = [SimpleNamespace(id="c1", name="10A"), SimpleNamespace(id="c2", name="10B")]
    monkeypatch.setattr(layout.roster_service, "list_classes", lambda _teacher: classes)
    assert layout.student_labels("usr_t", [adi, other]) == {
        "usr_1": "Adi · 10A · Year 10", "usr_2": "Adi · 10B · Year 10",
    }
    monkeypatch.setattr(layout.roster_service, "list_classes", _offline)
    assert layout.student_labels("usr_t", [adi, other])["usr_2"] == "Adi · Year 10 (usr_2)"


def test_the_downloads_keep_namesakes_apart_and_questions_in_order() -> None:
    assessment = Assessment(
        id=SET, title="Weekly homework", grade_level=10, topic="Algebra",
        questions=[Question(id=q, question_text=q, model_answer="", max_marks=2) for q in QUESTIONS],
    )
    work = [_work("usr_1", "Adi"), _work("usr_2", "Adi")]
    marks = [m for piece in work for m in reversed(_marks(piece, APPROVED, APPROVED))]
    report = reports.build_report(marks, [assessment], work, {"usr_1": "Adi · 10A", "usr_2": "Adi · 10B"})
    assert [(r.student, r.question) for r in report.rows] == [
        (name, question) for name in ("Adi · 10A", "Adi · 10B") for question in QUESTIONS
    ]
    assert report.summary[0].students == 2


# --------------------------------------------------------------------------
# Marks the student could not get to
# --------------------------------------------------------------------------
def test_a_mark_on_an_older_piece_can_still_be_found() -> None:
    work = [_work(days_ago=days) for days in range(7)]
    at = _demo("student", "student_home", work, _marks(work[-1], APPROVED, APPROVED))
    assert not [e for e in at.expander if "3/4" in e.label]
    next(t for t in at.toggle if t.label == "Show older work (2 more)").set_value(True).run()
    assert [e for e in at.expander if "3/4" in e.label]


def test_an_archived_set_still_shows_the_marks_it_says_are_kept() -> None:
    work = _work()
    at = _demo("student", "student_home", [work], _marks(work, APPROVED, APPROVED))
    assert "Your teacher has marked it" in _text(at.success)

    at.session_state["assessments"][0].is_archived = True
    at.run()
    options = _picker(at, "Which piece of work").options
    title = at.session_state["assessments"][0].title
    _picker(at, "Which piece of work").select_index(
        next(i for i, option in enumerate(options) if option.startswith(title))
    ).run()
    assert "This assessment is archived" in _text(at.info)
    assert [e for e in at.expander if "3/4" in e.label]


# --------------------------------------------------------------------------
# "Work out 2*3*4" reached the student as "Work out 234"
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "typed, shown",
    [
        ("Work out 2*3*4.", r"Work out 2\*3\*4."),
        ("3*(x + 1)*2 and 2**3", r"3\*(x + 1)\*2 and 2\*\*3"),
        ("A pen costs $5 and a book costs $8.", r"A pen costs \$5 and a book costs \$8."),
        ("$20,000 or ($8)", r"\$20,000 or (\$8)"),
        # Left alone: spaced stars are safe already, and these are meant.
        ("5 * 3 * 2", "5 * 3 * 2"),
        ("**Well done**, now *check* it", "**Well done**, now *check* it"),
        ("Solve $3x + 5 = 20$", "Solve $3x + 5 = 20$"),
        (r"Already \$5 and \$6", r"Already \$5 and \$6"),
        ("$$3x + 5 = 20$$", "$$3x + 5 = 20$$"),
        ("**Part (a)**(2 marks)", "**Part (a)**(2 marks)"),
        ("**Q2**(3 marks) Work out 2*3*4", r"**Q2**(3 marks) Work out 2\*3\*4"),
        ("*f*(x) = 2*x*y", r"*f*(x) = 2\*x\*y"),
        ("(a)**Find** the area", "(a)**Find** the area"),
        ("What does `print(2*3*4)` cost, `$5` or `$8`?", "What does `print(2*3*4)` cost, `$5` or `$8`?"),
        # Not meant: powers typed with two stars, and a star that opens nothing.
        ("Simplify x**2 + y**2", r"Simplify x\*\*2 + y\*\*2"),
        ("**Work out** 2**3 and 4**2.", r"**Work out** 2\*\*3 and 4\*\*2."),
        ("*Show working: 2*3*4", r"*Show working: 2\*3\*4"),
        ("", ""),
    ],
)
def test_multiplication_and_money_are_shown_as_typed(typed, shown) -> None:
    assert as_typed(typed) == shown


def test_the_hand_in_form_shows_the_question_as_the_teacher_typed_it() -> None:
    at = _demo("student", "student_home")
    at.session_state["assessments"][0].questions[0].question_text = "Work out 2*3*4."
    at.run()
    assert r"Work out 2\*3\*4." in " ".join(t.label for t in at.text_area)


# --------------------------------------------------------------------------
# Times were shown in UTC, so early-morning work said the day before
# --------------------------------------------------------------------------
def test_times_are_shown_in_the_readers_own_time_zone(monkeypatch) -> None:
    stored = datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc)

    def reading_from(zone):
        monkeypatch.setattr(layout.st, "context", SimpleNamespace(timezone=zone))
        return f"{local_time(stored):%d %b, %H:%M}"

    assert reading_from("Asia/Jakarta") == "23 Dec, 06:30"
    assert reading_from(None) == reading_from("Not/AZone") == "22 Dec, 23:30"
    demo = datetime(2026, 12, 22, 9, 0)
    assert local_time(demo) == demo


def test_times_are_saved_with_their_time_zone() -> None:
    """Without one the database reads them as UTC, whatever clock they came from."""
    here = datetime(2026, 12, 22, 14, 51)  # this computer's clock, no zone
    abroad = datetime(2026, 12, 22, 23, 30, tzinfo=timezone(timedelta(hours=7)))
    work = _work("usr_s02", "Bela")
    for when in (here, abroad):
        work.submitted_at = when
        saved = datetime.fromisoformat(mappers.submission_to_rows(work)[0]["submitted_at"])
        assert saved.tzinfo is not None
        assert saved == when.astimezone(timezone.utc)
