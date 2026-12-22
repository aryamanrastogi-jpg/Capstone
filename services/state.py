"""Central Streamlit session-state initialisation.

This is the ONLY module that seeds session state. Pages must call
`init_session_state()` (app.py does it once per run) and then use the accessors
here rather than touching st.session_state keys directly.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import streamlit as st

from data.sample_data import DEMO_STUDENT_ID, build_sample_classes, build_sample_data
from models import (
    Assessment,
    Classroom,
    GradingResult,
    Role,
    StudyCamp,
    Submission,
    User,
)
from services.supabase_client import get_connection_status

ASSESSMENTS = "assessments"
SUBMISSIONS = "submissions"
GRADING_RESULTS = "grading_results"
USERS = "users"
STUDY_CAMPS = "study_camps"
CLASSES = "classes"
CURRENT_USER_ID = "current_user_id"
DEMO_MODE = "demo_mode"
BACKEND_MESSAGE = "backend_message"
BACKEND_IS_ERROR = "backend_is_error"
INITIALISED = "_campprep_initialised"
# Set once a visitor leaves the landing page for the sample data.
ENTERED_DEMO = "entered_demo"
# The student's in-progress or last mock exam. Practice only, never persisted.
MOCK_EXAM = "mock_exam"


def init_session_state(load_samples: bool = True) -> None:
    """Seed session state exactly once per browser session."""
    if st.session_state.get(INITIALISED):
        return

    status = get_connection_status()

    assessments: List[Assessment] = []
    submissions: List[Submission] = []
    results: List[GradingResult] = []
    users: List[User] = []

    if load_samples:
        assessments, submissions, results, users = build_sample_data()

    st.session_state[ASSESSMENTS] = assessments
    st.session_state[SUBMISSIONS] = submissions
    st.session_state[GRADING_RESULTS] = results
    st.session_state[USERS] = users
    st.session_state[CLASSES] = build_sample_classes() if load_samples else []
    st.session_state[STUDY_CAMPS] = []
    # Start as a student - they are the primary users of the app.
    student_ids = [u.id for u in users if u.is_student]
    st.session_state[CURRENT_USER_ID] = (
        DEMO_STUDENT_ID
        if DEMO_STUDENT_ID in student_ids
        else (student_ids[0] if student_ids else None)
    )
    st.session_state[DEMO_MODE] = status.demo_mode
    st.session_state[BACKEND_MESSAGE] = status.message
    st.session_state[BACKEND_IS_ERROR] = status.is_error
    st.session_state[INITIALISED] = True


# --------------------------------------------------------------------------
# Accessors
# --------------------------------------------------------------------------
def get_assessments() -> List[Assessment]:
    return st.session_state.setdefault(ASSESSMENTS, [])


def get_submissions() -> List[Submission]:
    return st.session_state.setdefault(SUBMISSIONS, [])


def get_grading_results() -> List[GradingResult]:
    return st.session_state.setdefault(GRADING_RESULTS, [])


def get_users() -> List[User]:
    return st.session_state.setdefault(USERS, [])


def get_study_camps() -> List[StudyCamp]:
    return st.session_state.setdefault(STUDY_CAMPS, [])


def get_mock_exam() -> Optional[Any]:
    """The current `MockExam`, if the student has started one this session."""
    return st.session_state.get(MOCK_EXAM)


def set_mock_exam(exam: Optional[Any]) -> None:
    st.session_state[MOCK_EXAM] = exam


def get_classes() -> List[Classroom]:
    """Every teacher's classes in demo mode, each with its live code, if any.

    The Supabase backend keeps these in `classes` and `class_invites`, where a
    code can be revoked and the history is kept. Demo mode has no history to
    keep: one current code per class, gone when the session ends.
    """
    return st.session_state.setdefault(CLASSES, [])


def get_current_user() -> Optional[User]:
    """Who the app is acting as.

    A real signed-in profile always wins. The demo dropdown only decides
    anything when nobody is signed in - otherwise a signed-in student could
    select the teacher from it and the whole point of authenticating would be
    lost. The dropdown is hidden in that state too, but the precedence is
    settled here rather than relying on the sidebar to hide it.
    """
    from services.auth_service import current_user as authenticated_user

    signed_in = authenticated_user()
    if signed_in is not None:
        return signed_in

    user_id = st.session_state.get(CURRENT_USER_ID)
    return next((u for u in get_users() if u.id == user_id), None)


def identity_line(user: User) -> str:
    """Who the page is for: "Signed in as ..." for a real account, "Viewing as ..."
    in the demo, where nobody is signed in and the sidebar picks a sample person
    (BUG-019)."""
    from services.auth_service import current_user as authenticated_user

    verb = "Signed in as" if authenticated_user() is not None else "Viewing as"
    return f"{verb} {user.display_name}"


# Session keys that hold one person's in-progress work: uploads, drafts, mock
# exam answers, flash messages. Cleared whenever the person using the app
# changes, so nothing one user typed or uploaded is shown to the next.
_PER_USER_KEYS = (
    MOCK_EXAM,
    "upload_extracted",
    "my_questions_rows",
    "my_questions_extracted",
    "create_assessment_rows",
    "practice_request",
    "_roster_notice",
    "_profile_flash",
)
_PER_USER_PREFIXES = (
    "student_upload_extracted",
    "mock_answer_",
    "mock_exam_topics",
    "answer_",
    "student_split_",
    "upload_",
    "hints_",
    "mq_",
    "ca_",
    "hand_in_",
    "student_home_",
    "review_grading_",
    "study_camp_",
    "practice_",
    "my_class_remove",
    "admin_cancel_code",
    "admin_demote_who",
)


def clear_user_session_keys() -> None:
    """Forget every per-user draft, upload and mock exam in this session."""
    try:
        keys = list(st.session_state.keys())
    except Exception:  # noqa: BLE001 - no session state available
        return
    for key in keys:
        if key in _PER_USER_KEYS or str(key).startswith(_PER_USER_PREFIXES):
            st.session_state.pop(key, None)


def set_current_user(user_id: str) -> None:
    if st.session_state.get(CURRENT_USER_ID) != user_id:
        clear_user_session_keys()
    st.session_state[CURRENT_USER_ID] = user_id


def get_current_role() -> Role:
    user = get_current_user()
    return user.role if user else Role.STUDENT


def is_student() -> bool:
    return get_current_role() is Role.STUDENT


def is_teacher() -> bool:
    return get_current_role() is Role.TEACHER


def get_current_teacher() -> str:
    """Display name of the signed-in teacher, for the sidebar."""
    user = get_current_user()
    return user.display_name if user else "Unknown"


def should_show_landing() -> bool:
    """True until the visitor signs in or chooses to explore the demo."""
    from services.auth_service import current_user as authenticated_user

    if authenticated_user() is not None:
        return False
    return not st.session_state.get(ENTERED_DEMO, False)


def enter_demo() -> None:
    st.session_state[ENTERED_DEMO] = True


def leave_demo() -> None:
    clear_user_session_keys()
    st.session_state[ENTERED_DEMO] = False


def is_demo_mode() -> bool:
    return get_connection_status().demo_mode


def backend_status() -> Dict[str, Any]:
    """Asked fresh on every run: signing in or out changes the answer."""
    status = get_connection_status()
    return {
        "demo_mode": status.demo_mode,
        "message": status.message,
        "is_error": status.is_error,
    }


def reset_to_samples() -> None:
    """Restore the seeded demo dataset (used by the sidebar reset control).

    Keeps whoever is using the app (if they exist in the seed) instead of
    silently switching to the demo student, and drops per-user drafts, uploads,
    the mock exam and demo-only class codes, which would outlive the sample data.
    """
    keep_user_id = st.session_state.get(CURRENT_USER_ID)
    clear_user_session_keys()
    st.session_state.pop(CLASSES, None)
    st.session_state[INITIALISED] = False
    init_session_state(load_samples=True)
    if keep_user_id and any(u.id == keep_user_id for u in get_users()):
        st.session_state[CURRENT_USER_ID] = keep_user_id
