"""Migration 015 hardens handed-in work (bug hunt 10 Dec 2026).

WHAT THESE TESTS COVER
  Static checks, as test_hand_in_teacher_work.py does for 014: the rules for
  BUG-Aryaman-01, -02 (withdrawing), -03 and -04 are in 015, and
  db/policies.sql and db/setup_all.sql carry the same definitions, with 015
  before the final policies in setup_all.

WHAT THEY DO NOT COVER
  Running 015 against Postgres. It was run on a PGlite copy of setup_all.sql
  and of the migration route for the 19 Dec fix round (student writes refused,
  teacher and self-study flows still allowed); the live run is the Supabase
  SQL editor.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIGRATION = (ROOT / "db" / "migrations" / "015_hand_in_hardening.sql").read_text(encoding="utf-8")
POLICIES = (ROOT / "db" / "policies.sql").read_text(encoding="utf-8")
SETUP = (ROOT / "db" / "setup_all.sql").read_text(encoding="utf-8")


def _statement(sql: str, start: str, end: str) -> str:
    i = sql.rindex(start)
    text = sql[i : sql.index(end, i) + len(end)]
    text = re.sub(r"--[^\n]*", "", text)
    return " ".join(text.split())


DEFINITIONS = [
    ("create policy grading_results_insert on public.grading_results", "\n    );"),
    ("create policy submissions_delete_own on public.submissions", "submissions.id)));"),
    ("create or replace function public.app_question_in_set", "$fn$;"),
    (
        "create or replace function public.submissions_guard_student_write()",
        "execute function public.submission_answers_guard_student_write();",
    ),
]


def test_students_write_grading_rows_only_on_self_study_work() -> None:
    insert = _statement(MIGRATION, *DEFINITIONS[0])
    assert "and s.student_id = public.app_profile_id() and s.is_self_study" in insert


def test_handed_in_work_cannot_be_withdrawn_once_marking_starts() -> None:
    delete = _statement(MIGRATION, *DEFINITIONS[1])
    assert "not public.app_submission_finalised(id)" in delete
    assert "is_self_study or not exists (select 1 from public.grading_results g" in delete


def test_one_open_hand_in_per_set_and_server_set_details() -> None:
    guard = _statement(MIGRATION, *DEFINITIONS[3])
    assert "You have already handed in this work." in guard
    assert "s.status <> 'reviewed'" in guard
    assert "new.teacher_awarded_score := null;" in guard
    assert "new.submitted_at := now();" in guard
    assert "into new.attempt_number" in guard


def test_answers_only_for_questions_of_the_submissions_own_set() -> None:
    guard = _statement(MIGRATION, *DEFINITIONS[3])
    assert "public.app_question_in_set(new.question_id, v_sub.assessment_id)" in guard
    helper = _statement(MIGRATION, *DEFINITIONS[2])
    assert "security definer" in helper and "q.assessment_id = p_assessment_id" in helper
    assert "revoke all on function public.app_question_in_set(text, text) from public, anon;" in MIGRATION


def test_policies_and_setup_all_carry_the_same_definitions_as_015() -> None:
    for start, end in DEFINITIONS:
        expected = _statement(MIGRATION, start, end)
        assert _statement(POLICIES, start, end) == expected, start
        assert _statement(SETUP, start, end) == expected, start
    assert SETUP.index("-- Source: db/migrations/015_hand_in_hardening.sql") < SETUP.index(
        "-- Source: db/policies.sql"
    )
    assert MIGRATION.lstrip().startswith("-- 015") and "begin;" in MIGRATION and "commit;" in MIGRATION


def test_readme_says_a_new_project_runs_setup_all_only() -> None:
    readme = (ROOT / "db" / "migrations" / "README.md").read_text(encoding="utf-8")
    assert "New project: run `db/setup_all.sql` only." in readme
    assert "`015_hand_in_hardening.sql`" in readme
