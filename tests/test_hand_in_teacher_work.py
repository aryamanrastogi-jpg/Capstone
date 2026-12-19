"""Students hand in work their teacher set (migration 014).

WHAT THESE TESTS COVER
  * My Work shows answer boxes and a Hand in button for a teacher's set whose
    answers the student cannot see (on Supabase that is every teacher set,
    BUG-001), and Hand in saves the work for the teacher's Review queue
    (is_self_study False) without marking it in the student's session.
  * Handed-in work says so instead of offering the form again, and shows no
    score until the teacher has decided every question.
  * The migration keeps its promises (static checks, as test_admin.py does for
    011): a student may insert non-self-study work only as 'pending' and only
    for their own teacher's live set, answers go in once before any marking,
    and db/policies.sql and db/setup_all.sql carry the same definitions.

WHAT THEY DO NOT COVER
  Running 014 against Postgres. The live run is the Supabase SQL editor.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest

from models import GradingResult, ReviewStatus, Submission
from services import assessment_service as service

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "app.py")
MIGRATION = ROOT / "db" / "migrations" / "014_hand_in_teacher_work.sql"
MIGRATION_015 = ROOT / "db" / "migrations" / "015_hand_in_hardening.sql"


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------
def _student_on_teacher_set_without_answers() -> AppTest:
    """The demo student on My Work, with the teacher's sets loaded the way a
    student's Supabase session loads them: no model answers."""
    at = AppTest.from_file(APP, default_timeout=90)
    at.run()
    student = next(u for u in at.session_state["users"] if u.role.value == "student")
    at.session_state["current_user_id"] = student.id
    at.session_state["entered_demo"] = True
    for assessment in at.session_state["assessments"]:
        if not assessment.student_created:
            for question in assessment.questions:
                question.model_answer = ""
    # Start from no work at all, so the first set is not handed in yet.
    at.session_state["submissions"] = []
    at.session_state["grading_results"] = []
    at.run()
    at.switch_page("views/student_home.py").run()
    assert not at.exception, at.exception
    return at


def _hand_in_button(at: AppTest):
    return [b for b in at.button if getattr(b, "label", "") == "Hand in"]


def test_a_teacher_set_offers_answer_boxes_and_a_hand_in_button() -> None:
    at = _student_on_teacher_set_without_answers()
    assert _hand_in_button(at), "no Hand in button on a teacher's set"
    assert any(t.key and t.key.startswith("hand_in_") for t in at.text_area)
    info = " ".join(str(i.value) for i in at.info)
    assert "is marked by your teacher" in info
    assert "cannot score it here" not in info


def test_hand_in_saves_unmarked_work_for_the_teachers_review_queue() -> None:
    at = _student_on_teacher_set_without_answers()
    boxes = [t for t in at.text_area if t.key and t.key.startswith("hand_in_")]
    boxes[0].input("a = -8, because I took 10 from both sides")
    _hand_in_button(at)[0].click().run()
    assert not at.exception, at.exception

    saved = at.session_state["submissions"]
    assert len(saved) == 1
    work = saved[0]
    assert work.is_self_study is False
    assert work.is_segmented and "a = -8" in work.submission_text
    # Nothing is marked in the student's session: the teacher marks it.
    assert at.session_state["grading_results"] == []

    page = " ".join(str(s.value) for s in at.success)
    assert "You handed in" in page
    assert not _hand_in_button(at), "the form is offered again after handing in"
    captions = " ".join(str(c.value) for c in at.caption)
    assert "Waiting for your teacher to mark it" in captions


def test_hand_in_with_every_box_empty_is_refused() -> None:
    at = _student_on_teacher_set_without_answers()
    _hand_in_button(at)[0].click().run()
    assert at.session_state["submissions"] == []
    assert any("at least one answer" in str(e.value) for e in at.error)


# --------------------------------------------------------------------------
# The helper and the recent-work rule
# --------------------------------------------------------------------------
def _work(student: str, assessment: str, *, self_study: bool, days_ago: int = 0) -> Submission:
    return Submission(
        assessment_id=assessment,
        student_identifier="S",
        submission_text="x",
        student_id=student,
        is_self_study=self_study,
        submitted_at=datetime.now() - timedelta(days=days_ago),
    )


def test_handed_in_work_is_the_latest_hand_in_for_that_student_and_set() -> None:
    old = _work("s1", "a1", self_study=False, days_ago=3)
    new = _work("s1", "a1", self_study=False, days_ago=1)
    others = [
        _work("s1", "a1", self_study=True),
        _work("s2", "a1", self_study=False),
        _work("s1", "a2", self_study=False),
    ]
    assert service.handed_in_work("s1", "a1", [old, new, *others]) is new
    assert service.handed_in_work("s1", "a1", others[:1]) is None


def test_a_suggested_score_is_not_finalised_until_the_teacher_decides() -> None:
    result = GradingResult(
        submission_id="x", question_id="q", max_marks=2, suggested_score=2,
        confidence=0.9, student_feedback="f", teacher_note="n",
    )
    assert not result.is_finalised
    result.review_status = ReviewStatus.APPROVED
    assert result.is_finalised


# --------------------------------------------------------------------------
# The migration
# --------------------------------------------------------------------------
def _guard(sql: str) -> str:
    start = sql.rindex("create or replace function public.submissions_guard_student_write()")
    end = sql.index(
        "execute function public.submission_answers_guard_student_write();", start
    )
    return sql[start:end]


def test_a_student_hands_in_only_pending_work_on_their_own_teachers_live_set() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    helper = sql[sql.index("function public.app_is_my_teachers_set"):]
    helper = helper[: helper.index("$fn$;")]
    for rule in ("not a.is_archived", "not a.student_created", "a.owner_id = me.teacher_id"):
        assert rule in helper, rule
    guard = _guard(sql)
    assert "new.status = 'pending' and public.app_is_my_teachers_set(new.assessment_id)" in guard
    # A student still never writes 'reviewed', and never updates handed-in work.
    assert "if new.status = 'reviewed' then" in guard
    assert "Only your teacher can change work they uploaded." in guard
    # Answers go in once, before anything is marked.
    assert "tg_op = 'INSERT'" in guard and "app_submission_has_results" in guard
    assert "revoke all on function public.app_is_my_teachers_set(text) from public, anon;" in sql


def test_policies_and_setup_all_carry_the_same_guards_as_014() -> None:
    # 015 rewrote these guards on top of 014 (bug hunt 10 Dec), so the latest
    # definition is 015's; it keeps every 014 rule checked above.
    migration = _guard(MIGRATION_015.read_text(encoding="utf-8"))
    for rule in (
        "new.status = 'pending' and public.app_is_my_teachers_set(new.assessment_id)",
        "if new.status = 'reviewed' then",
        "Only your teacher can change work they uploaded.",
        "app_submission_has_results",
    ):
        assert rule in migration, rule
    policies = (ROOT / "db" / "policies.sql").read_text(encoding="utf-8")
    setup = (ROOT / "db" / "setup_all.sql").read_text(encoding="utf-8")
    assert _guard(policies) == migration
    assert _guard(setup) == migration
    assert "function public.app_submission_has_results" in policies
    assert setup.index("-- Source: db/migrations/014_hand_in_teacher_work.sql") < setup.index(
        "-- Source: db/policies.sql"
    )
