"""AI calls are counted per account per day (SEC-Aryaman-02).

WHAT THESE TESTS COVER
  Every way the app uses the AI books a call first; the limit holds across
  sessions; a refused or unreachable count means no AI call; the work is still
  marked and saved; one grading that runs twice counts once. The database is a
  stand-in that counts per account, as book_ai_call() does. The rules in the
  migration are checked as text.

WHAT THEY DO NOT COVER
  Running 016 against Postgres. It was run on a PGlite copy of setup_all.sql
  and of the migration route (26 Dec 2026): limits, a new day, a deleted
  account, and every direct write by a student refused.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from models import ErrorType, Question, Subject
from services import ai_grading_service as ai
from services import auth_service, llm_service
from utils import config
from utils.config import Settings

ROOT = Path(__file__).resolve().parent.parent
MIGRATION = (ROOT / "db" / "migrations" / "016_ai_daily_limits.sql")
QUESTION = Question(
    id="q1", question_text="Solve 2x = 8.", model_answer="Divide by 2: x = 4", max_marks=2
)
GOOD_GRADE = json.dumps(
    {
        "suggested_score": 2,
        "confidence": 0.9,
        "correct_elements": ["Divides both sides."],
        "errors": [],
        "student_feedback": "Clear method, well set out.",
        "teacher_note": "",
    }
)


class Database:
    """Counts calls per account, whatever session they come from."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used: dict = {}
        self.asked = 0
        self.down = False

    def session(self, user_id: str):
        """One browser's signed-in client."""
        def rpc(name, params=None):
            assert name == "book_ai_call" and not params

            def execute():
                self.asked += 1
                if self.down:
                    raise ConnectionError("offline")
                used = self.used.get(user_id, 0)
                if used >= self.limit:
                    return SimpleNamespace(data={"allowed": False})
                self.used[user_id] = used + 1
                return SimpleNamespace(data={"allowed": True})

            return SimpleNamespace(execute=execute)

        session = SimpleNamespace(user=SimpleNamespace(id=user_id))
        return SimpleNamespace(auth=SimpleNamespace(get_session=lambda: session), rpc=rpc)


@pytest.fixture
def model(monkeypatch):
    """The provider the settings select: a fake, reached the way the app does."""
    fake = ai.FakeGradingModel([GOOD_GRADE])
    ai.register_provider("fakeprov", lambda settings: fake)
    settings = Settings(llm_api_key="k", llm_model="fakeprov:m")
    monkeypatch.setattr(ai, "get_settings", lambda: settings)
    yield fake
    ai.unregister_provider("fakeprov")


@pytest.fixture
def sign_in(monkeypatch):
    def as_(database: Database, user_id: str) -> None:
        client = database.session(user_id)
        monkeypatch.setattr(auth_service, "session_client", lambda: client)

    return as_


def _grade(answer: str) -> ai.AIGradingOutcome:
    return ai.grade_with_ai(QUESTION, answer, "sub_1")


# --------------------------------------------------------------------------
# The limit
# --------------------------------------------------------------------------
def test_one_account_cannot_make_more_ai_calls_than_its_limit(model, sign_in):
    database = Database(limit=3)
    outcomes = []
    for n in range(8):
        sign_in(database, "student-1")  # a new session every time
        outcomes.append(_grade(f"x = {n}"))

    assert len(model.calls) == 3
    assert [o.used_ai for o in outcomes] == [True] * 3 + [False] * 5


def test_the_limit_is_per_account(model, sign_in):
    database = Database(limit=1)
    sign_in(database, "student-1")
    assert _grade("x = 1").used_ai and not _grade("x = 2").used_ai
    sign_in(database, "student-2")
    assert _grade("x = 1").used_ai


def test_over_the_limit_the_work_is_still_marked_and_the_page_can_say_why(model, sign_in):
    from services import ai_usage_service

    sign_in(Database(limit=0), "student-1")
    assert not ai_usage_service.limit_reached()
    outcome = _grade("x = 4")

    assert outcome.path == ai.PATH_RULE_BASED
    assert outcome.result.max_marks == 2
    assert ai.ai_problem([outcome]) == ai.AI_LIMIT
    assert ai_usage_service.limit_reached()


def test_no_count_means_no_ai_call(model, sign_in):
    database = Database(limit=5)
    database.down = True
    sign_in(database, "student-1")
    outcome = _grade("x = 4")

    assert not model.calls
    assert outcome.path == ai.PATH_RULE_BASED
    assert ai.ai_problem([outcome]) == ai.AI_BUSY


@pytest.mark.parametrize("answer", [None, [], {}, {"allowed": None}, {"allowed": "yes"}, "ok"])
def test_an_unclear_answer_from_the_database_is_a_no(model, monkeypatch, answer):
    client = Database(limit=5).session("student-1")
    client.rpc = lambda *a: SimpleNamespace(execute=lambda: SimpleNamespace(data=answer))
    monkeypatch.setattr(auth_service, "session_client", lambda: client)
    _grade("x = 4")
    assert not model.calls


def test_a_refused_account_does_not_ask_the_database_on_every_hint(model, sign_in):
    database = Database(limit=0)
    sign_in(database, "student-1")
    for n in range(20):
        _grade(f"x = {n}")
    assert database.asked == 1


# --------------------------------------------------------------------------
# Every use of the AI is counted
# --------------------------------------------------------------------------
def _grading():
    _grade("x = 4")


def _guidance():
    from services import hint_service

    hint_service.guidance_for(QUESTION)


def _ladder():
    from services import hint_service

    hint_service.escalating_pointers(
        QUESTION, [ErrorType.ARITHMETIC_ERROR], Subject.MATHEMATICS, 1, "x = 5"
    )


def _practice():
    from services import practice_service

    practice_service.generate_practice_questions(
        "Percentages", ErrorType.ARITHMETIC_ERROR, "Core", 2
    )


def _import():
    from services import question_import

    question_import.ai_import_questions("1. Solve 2x = 8.")


@pytest.mark.parametrize("use", [_grading, _guidance, _ladder, _practice, _import])
def test_each_use_is_booked_once_and_refused_over_the_limit(model, sign_in, use):
    database = Database(limit=1)
    sign_in(database, "student-1")
    use()
    assert len(model.calls) == 1 and database.used == {"student-1": 1}

    sign_in(Database(limit=0), "student-2")
    llm_service.clear_cache()
    use()
    assert len(model.calls) == 1


def test_the_provider_is_only_ever_reached_through_the_counted_model():
    """A new call to a provider that skips the count must fail here."""
    callers = {
        path.relative_to(ROOT).as_posix()
        for folder in ("services", "components", "views", "scripts")
        for path in (ROOT / folder).rglob("*.py")
        if re.search(r"\.complete\(|generate_content\(|_PROVIDERS\.get|GeminiGradingModel\(",
                     path.read_text(encoding="utf-8"))
    }
    assert callers == {
        "services/ai_grading_service.py",  # get_grading_model, grade_with_ai
        "services/ai_usage_service.py",  # the counted model
        "services/gemini_provider.py",  # the provider itself
        "services/llm_service.py",  # ask_json, with a model from get_model
    }


# --------------------------------------------------------------------------
# One grading counts once
# --------------------------------------------------------------------------
def test_the_same_grading_run_again_is_not_a_second_call(model, sign_in):
    database = Database(limit=5)
    sign_in(database, "student-1")
    first, second = _grade("x = 4"), _grade("x = 4")

    assert first.used_ai and second.used_ai
    assert len(model.calls) == 1 and database.used == {"student-1": 1}


def test_two_runs_of_one_click_at_the_same_time_count_once(sign_in, monkeypatch):
    def slow(system, user):
        time.sleep(0.2)
        return GOOD_GRADE

    fake = ai.FakeGradingModel(responder=slow)
    ai.register_provider("fakeprov", lambda settings: fake)
    settings = Settings(llm_api_key="k", llm_model="fakeprov:m")
    monkeypatch.setattr(ai, "get_settings", lambda: settings)
    database = Database(limit=5)
    sign_in(database, "student-1")
    outcomes = []
    runs = [threading.Thread(target=lambda: outcomes.append(_grade("x = 4"))) for _ in range(3)]
    try:
        for run in runs:
            run.start()
        for run in runs:
            run.join(10)
    finally:
        ai.unregister_provider("fakeprov")

    assert [o.used_ai for o in outcomes] == [True] * 3
    assert len(fake.calls) == 1 and database.used == {"student-1": 1}


def _busy(system, user):
    raise ConnectionError("503")


def test_a_failed_grading_run_twice_counts_once(model, sign_in):
    database = Database(limit=50)
    sign_in(database, "student-1")
    model._responder = _busy
    assert not _grade("x = 4").used_ai and not _grade("x = 4").used_ai
    assert len(model.calls) == 1 and database.used == {"student-1": 1}


def test_a_busy_ai_does_not_use_up_the_day_and_comes_back(model, sign_in, monkeypatch):
    from services import ai_usage_service

    database = Database(limit=50)
    sign_in(database, "student-1")
    model._responder = _busy
    outcomes = [_grade(f"x = {n}") for n in range(40)]
    assert database.used == {"student-1": ai_usage_service.MAX_FAILURES}
    assert ai.ai_problem(outcomes) == ai.AI_BUSY and not ai_usage_service.limit_reached()

    model._responder = None
    later = time.monotonic() + ai_usage_service.RETRY_SECONDS + 1
    monkeypatch.setattr(ai_usage_service.time, "monotonic", lambda: later)
    assert _grade("x = 0").used_ai


def test_a_few_failed_answers_do_not_stop_the_rest_of_the_paper(model, sign_in):
    sign_in(Database(limit=50), "student-1")
    model._responder = lambda s, u: _busy(s, u) if len(model.calls) <= 3 else GOOD_GRADE
    outcomes = [_grade(f"x = {n}") for n in range(10)]
    assert [o.used_ai for o in outcomes] == [False] * 3 + [True] * 7


def test_a_sign_in_lost_during_a_call_still_falls_back(model, sign_in, monkeypatch):
    sign_in(Database(limit=50), "student-1")

    def signed_out(system, user):
        monkeypatch.setattr(auth_service, "session_client", lambda: None)
        return "{cut off"

    model._responder = signed_out
    assert _grade("x = 4").path == ai.PATH_RULE_BASED


def test_the_hints_say_when_the_limit_is_reached(monkeypatch):
    from components import ai_limit, guidance

    said = []
    monkeypatch.setattr(ai_limit.st, "info", lambda text, icon=None: said.append(text))
    monkeypatch.setattr(ai_limit.ai_usage_service, "limit_reached", lambda: True)
    guidance.guidance_list([])
    assert "today's AI help" in said[0]


def test_an_unusable_hint_reply_can_be_asked_for_again_after_a_minute(
    model, sign_in, monkeypatch
):
    from services import ai_usage_service

    sign_in(Database(limit=50), "student-1")
    model._responder = lambda system, user: "{cut off"
    assert llm_service.ask_json(llm_service.get_model(), "s", "u") is None
    model._responder = lambda system, user: '{"ok": 1}'
    later = time.monotonic() + ai_usage_service.RETRY_SECONDS + 1
    monkeypatch.setattr(ai_usage_service.time, "monotonic", lambda: later)
    assert llm_service.ask_json(llm_service.get_model(), "s", "u") == {"ok": 1}


def test_an_unusable_reply_can_be_asked_for_again_after_a_minute(model, sign_in, monkeypatch):
    from services import ai_usage_service

    sign_in(Database(limit=50), "student-1")
    model._responder = lambda system, user: "{cut off"
    assert not _grade("x = 4").used_ai
    model._responder = None
    later = time.monotonic() + ai_usage_service.RETRY_SECONDS + 1
    monkeypatch.setattr(ai_usage_service.time, "monotonic", lambda: later)
    assert _grade("x = 4").used_ai


def test_a_kept_reply_is_never_given_to_another_account(model, sign_in):
    database = Database(limit=5)
    sign_in(database, "student-1")
    _grade("x = 4")
    sign_in(database, "student-2")
    _grade("x = 4")
    assert database.used == {"student-1": 1, "student-2": 1}


# --------------------------------------------------------------------------
# What the pages say
# --------------------------------------------------------------------------
def _limited(monkeypatch):
    from services import grading_service

    real = grading_service.grade_submission_outcomes

    def limited(*args, **kwargs):
        return [
            ai.AIGradingOutcome(o.result, ai.PATH_RULE_BASED, "rules", None, ai.LIMIT_REASON)
            for o in real(*args, **kwargs)
        ]

    monkeypatch.setattr(grading_service, "grade_submission_outcomes", limited)


def test_my_work_saves_the_attempt_and_says_the_daily_limit_is_reached(monkeypatch):
    from tests.test_form_page_fixes import _app_as

    at = _app_as("student")
    me = at.session_state["current_user_id"]
    before = len([s for s in at.session_state["submissions"] if s.student_id == me])
    _limited(monkeypatch)
    sets = at.selectbox[0]
    sets.set_value(next(o for o in sets.options if o.startswith("Percentages"))).run()
    at.text_area[0].input("x = 5").run()
    next(
        b for b in at.button if b.label.startswith(("Submit attempt", "Get my estimate"))
    ).click().run()

    assert not at.exception, at.exception
    assert any("today's AI help" in w.value for w in at.warning)
    assert not any("AI marker was busy" in w.value for w in at.warning)
    after = [s for s in at.session_state["submissions"] if s.student_id == me]
    assert len(after) == before + 1


def test_a_mock_exam_remembers_that_the_limit_was_reached(monkeypatch):
    from services import mock_exam_service as exams
    from models.mock_exam import MockExam, MockExamItem

    _limited(monkeypatch)
    fields = MockExamItem.model_fields
    extra = {
        name: "x" for name, field in fields.items() if field.is_required() and name != "question"
    }
    item = MockExamItem(question=QUESTION, **extra)
    exam = MockExam.model_construct(
        id="exam_1", items=[item], submitted_at=None, results=[], answers={}
    )
    monkeypatch.setattr(exams, "is_expired", lambda *a: False)
    exams.submit_exam(exam, {"q1": "x = 4"})
    assert exam.ai_unavailable and exam.ai_limit_reached and exam.results


@pytest.mark.parametrize("page", ["practice_generator", "study_camp"])
def test_pages_that_use_the_ai_show_the_note(monkeypatch, page):
    from services import ai_usage_service
    from tests.test_form_page_fixes import _app_as
    from tests.test_hand_in_and_marking_fixes import _camp

    at = _app_as("student")
    camp = _camp()
    camp.student_id = at.session_state["current_user_id"]
    at.session_state["study_camps"] = [camp]
    monkeypatch.setattr(ai_usage_service, "limit_reached", lambda: True)
    at.switch_page(f"views/{page}.py").run()
    assert not at.exception, at.exception
    assert any("today's AI help" in i.value for i in at.info)


@pytest.mark.parametrize("problem, said", [("limit", "today's AI help"), ("busy", "unavailable")])
def test_review_grading_says_why_the_ai_did_not_mark(problem, said):
    from tests.test_form_page_fixes import _app_as

    at = _app_as("teacher")
    at.session_state["review_grading_ai_busy"] = problem
    at.switch_page("views/review_grading.py").run()
    assert not at.exception, at.exception
    assert any(said in w.value for w in at.warning)


def test_an_uploaded_response_is_saved_and_the_teacher_is_told(monkeypatch):
    from tests.test_hand_in_and_marking_fixes import _demo, _picker, _press

    at = _demo("teacher", "upload_responses")
    _limited(monkeypatch)
    _picker(at, "Student").set_value("usr_s03").run()
    next(t for t in at.text_area if t.label == "Student response *").input("x = 5").run()
    _press(at, "Confirm submission")
    assert any("today's AI help" in w.value for w in at.warning)
    assert len(at.session_state["submissions"]) == 1
    assert at.session_state["grading_results"]


def test_the_mock_exam_page_says_the_limit_was_reached(monkeypatch):
    from tests.test_bug_hunt_fixes_26_nov import _demo, _marked_exam

    at = _demo("student")
    exam = _marked_exam(monkeypatch, by_ai=False, student_id=at.session_state["current_user_id"])
    exam.ai_unavailable = exam.ai_limit_reached = True
    at.session_state["mock_exam"] = exam
    at.switch_page("views/mock_exam.py").run()
    assert not at.exception, at.exception
    assert any("today's AI help" in w.value for w in at.warning)


def test_a_topic_only_the_ai_can_write_for_does_not_say_try_again_in_a_minute(monkeypatch):
    from components import ai_limit

    said = []
    monkeypatch.setattr(ai_limit.st, "error", lambda text, icon=None: said.append(text))
    monkeypatch.setattr(ai_limit.st, "info", lambda text, icon=None: said.append(text))
    monkeypatch.setattr(ai_limit.ai_usage_service, "limit_reached", lambda: True)
    ai_limit.topic_error(ValueError("Try again in a minute"), "Quadratics")
    assert "Quadratics" in said[-1] and "come back tomorrow" in said[-1] and "minute" not in " ".join(said)


def test_the_import_button_says_so(monkeypatch):
    from components import question_import
    from services import ai_usage_service

    state: dict = {}
    monkeypatch.setattr(question_import.st, "session_state", state)
    monkeypatch.setattr(question_import.importer, "ai_import_questions", lambda text: None)
    monkeypatch.setattr(ai_usage_service, "limit_reached", lambda: True)
    question_import._read_with_ai({"error": "e", "ai": "a"}, "1. Solve 2x = 8.")
    assert "today's AI help" in state["e"]


def test_the_privacy_details_mention_the_count():
    assert "how many ai calls" in " ".join(config.PRIVACY_DETAILS).lower()


# --------------------------------------------------------------------------
# Migration 016, as text
# --------------------------------------------------------------------------
def _plain(sql: str) -> str:
    return " ".join(re.sub(r"--[^\n]*", "", sql).split())


def test_the_count_is_closed_to_app_users():
    sql = _plain(MIGRATION.read_text(encoding="utf-8"))
    for table in ("ai_usage", "ai_daily_limits"):
        assert f"alter table public.{table} enable row level security;" in sql
        assert f"revoke all on public.{table} from public, anon, authenticated;" in sql
    assert "create policy" not in sql
    assert "create or replace function public.book_ai_call() returns jsonb" in sql
    assert "revoke all on function public.book_ai_call() from public, anon;" in sql


def test_the_booking_checks_the_limit_under_a_lock_and_counts():
    """The behaviour was run on PGlite; this keeps the rules from being dropped."""
    sql = _plain(MIGRATION.read_text(encoding="utf-8"))
    steps = [
        "pg_advisory_xact_lock(",
        "where o.day < v_day for update skip locked);",
        "and (a.auth_user_id = v_uid or a.email_hash = v_hash);",
        "if v_used >= v_limit then return jsonb_build_object('allowed', false,",
        "values (v_day, v_uid, v_hash, 1)",
        "do update set calls = a.calls + 1;",
        "return jsonb_build_object('allowed', true,",
    ]
    places = [sql.index(step) for step in steps]
    assert places == sorted(places)
    assert "values ('student', 300), ('teacher', 800)" in sql


def test_setup_all_carries_016_before_the_final_policies():
    migration = _plain(MIGRATION.read_text(encoding="utf-8"))
    body = migration[migration.index("begin;") + 6 : migration.rindex("commit;")].strip()
    setup = _plain((ROOT / "db" / "setup_all.sql").read_text(encoding="utf-8"))
    assert body in setup
    assert setup.index(body) < setup.rindex("create or replace function public.app_profile_id()")
