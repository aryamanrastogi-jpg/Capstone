"""Review Grading - the teacher approves, edits, or flags every AI suggestion.

Nothing on this page is final until a teacher acts on it. AI output is only ever
presented as a recommendation, and the approved score is stored separately from
the suggested score so the two can always be compared.
"""

from __future__ import annotations

from typing import List

import streamlit as st

from components.layout import (
    ai_disclaimer,
    as_typed,
    distinct_labels,
    empty_state,
    how_it_works,
    local_time,
    page_header,
    privacy_notice,
    steady_selectbox,
)
from components.navigation import goto
from components.report_downloads import report_downloads
from components.status_badges import (
    confidence_badge,
    review_status_badge,
    review_status_label,
)
from models import GradingResult, ReviewStatus, Submission
from services import assessment_service as service
from services import attempt_service
from services import state as store
from services.ai_grading_service import AI_LIMIT, ai_problem, grading_engine_note
from services.ai_usage_service import LIMIT_MESSAGE
from services.grading_service import apply_teacher_decision, grade_submission_outcomes

# Set when the last grading ran without the AI; shown once after the rerun.
AI_BUSY_KEY = "review_grading_ai_busy"
# How often the score and feedback boxes of a result have been drawn afresh.
REDRAWN_KEY = "review_grading_redrawn"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _submission_label(
    submission: Submission, results: List[GradingResult], titles: dict
) -> str:
    """Picker label, built from data already loaded.

    Labels are computed up front rather than looked up inside `format_func`:
    a lookup there costs two repository round trips per option on every
    rerun against Supabase, and it runs outside the script in AppTest.
    """
    reviewed = sum(1 for r in results if r.is_reviewed)
    progress = f"{reviewed}/{len(results)} reviewed" if results else "not graded"
    title = titles.get(submission.assessment_id, "Unknown assessment")
    return f"{submission.student_identifier} · {title} · {progress}"


def _box_key(box: str, result: GradingResult) -> str:
    name = f"{result.submission_id}_{result.question_id}"
    return f"{box}_{name}_{st.session_state.get(REDRAWN_KEY, {}).get(name, 0)}"


def _forget_edits(result: GradingResult) -> None:
    """Draw the score and feedback boxes afresh, from the saved decision.

    The boxes are keyed, so Streamlit keeps whatever was last typed in them and
    ignores `value=`. After Accept that would leave abandoned edits on screen
    next to an approved AI score - and a later "Save my edits" would quietly
    record them. Dropping the state is not enough: the browser goes on showing
    what was typed for as long as the key stays the same.
    """
    redrawn = st.session_state.setdefault(REDRAWN_KEY, {})
    name = f"{result.submission_id}_{result.question_id}"
    redrawn[name] = redrawn.get(name, 0) + 1


def _save_decision(
    result: GradingResult,
    score: float | None,
    feedback: str | None,
    status: ReviewStatus,
) -> bool:
    """Record a teacher decision, then persist it. False if it was not saved."""
    # On a copy, so that a failed save does not leave the card saying "Approved".
    decided = apply_teacher_decision(
        result.model_copy(), status=status, score=score, feedback=feedback
    )
    try:
        service.save_grading_result(decided)
    except Exception:  # noqa: BLE001 - shown plainly, never a traceback
        st.error(
            "Your decision could not be saved just now. Please try again in a minute.",
            icon=":material/error:",
        )
        return False
    return True


# Teacher-only page. Navigation already keeps students out; this is the second
# line of defence if the page is reached directly.
_viewer = store.get_current_user()
if _viewer is None or not _viewer.is_teacher:
    st.error("Sign in as a teacher to use this page.", icon=":material/error:")
    st.stop()

page_header(
    "Review Grading",
    "Check every suggestion before it counts towards a student's result.",
)

ai_disclaimer(grading_engine_note())

how_it_works(
    "**Approve** accepts the suggestion unchanged.",
    "**Edit** records your own score or wording.",
    "**Flag** sets the result aside for a second look without approving it.",
)

assessments = service.list_assessments_for_teacher()
submissions = service.list_submissions_for_review()

if not assessments:
    empty_state(
        "There are no assessments yet, so there is nothing to review.",
        "Create an assessment, then add some responses.",
        icon=":material/assignment_late:",
    )
    if st.button("Create an assessment", type="primary"):
        goto("Create Assessment")
    st.stop()

if not submissions:
    empty_state(
        "No responses have been submitted yet.",
        "Add a response on the Upload Responses page and it will appear here.",
        icon=":material/inbox:",
    )
    if st.button("Upload a response", type="primary"):
        goto("Upload Responses")
    st.stop()

# ---------------------------------------------------------------------------
# Pick a submission
# ---------------------------------------------------------------------------
titles = {a.id: a.title for a in assessments}

filter_col, sub_col = st.columns([1, 2])
with filter_col:
    only_pending = st.toggle(
        "Show only items awaiting review or flagged",
        value=True,
        help="Turn this off to revisit results you have already approved, edited or flagged.",
    )


_review_ids = {s.id for s in submissions}
all_results = [
    r for r in service.list_grading_results() if r.submission_id in _review_ids
]
results_by_submission: dict[str, List[GradingResult]] = {}
for _result in all_results:
    results_by_submission.setdefault(_result.submission_id, []).append(_result)


def _has_pending(submission_id: str) -> bool:
    results = results_by_submission.get(submission_id, [])
    # Flagged results still need a decision, so they stay in the queue.
    return (not results) or any(not r.is_finalised for r in results)


# Oldest first. The database returns them in no fixed order, and the one just
# marked used to jump to the end of the list.
candidates = sorted(
    (s for s in submissions if (not only_pending) or _has_pending(s.id)),
    key=lambda s: s.submitted_at,
)

if not candidates:
    st.success(
        "Every submission has been reviewed. Turn off the filter above to look back "
        "over your decisions.",
        icon=":material/task_alt:",
    )
    st.divider()
    report_downloads(all_results, assessments, submissions, key_prefix="review")
    privacy_notice()
    st.stop()

labels = distinct_labels(
    {
        s.id: _submission_label(s, results_by_submission.get(s.id, []), titles)
        for s in candidates
    },
    {s.id: f"{local_time(s.submitted_at):%d %b, %H:%M}" for s in candidates},
)

with sub_col:
    selected_id = steady_selectbox("Submission", labels, key="review_grading_submission")

submission = service.get_submission(selected_id)
if submission is None:
    st.error("That submission could not be found.", icon=":material/error:")
    st.stop()

assessment = service.get_assessment(submission.assessment_id)
if assessment is None:
    st.error(
        "The assessment for this submission no longer exists, so it cannot be reviewed.",
        icon=":material/error:",
    )
    st.stop()

# ---------------------------------------------------------------------------
# Ensure grading results exist
# ---------------------------------------------------------------------------
results = attempt_service.in_question_order(
    assessment, service.list_grading_results(submission.id)
)
_ai_problem = st.session_state.pop(AI_BUSY_KEY, "")
if _ai_problem == AI_LIMIT:
    st.warning(
        f"{LIMIT_MESSAGE} Check these suggestions with extra care.",
        icon=":material/hourglass_top:",
    )
elif _ai_problem:
    st.warning(
        "The AI marker was unavailable (busy, or over its free daily limit), so "
        "the built-in checker made these suggestions. Check them with extra care.",
        icon=":material/hourglass_top:",
    )
if not results:
    st.info("This submission has not been graded yet.", icon=":material/info:")
    # Keyed by the work, so a press is never used on another student's.
    if st.button("Grade this submission", type="primary", key=f"grade_{submission.id}"):
        try:
            with st.spinner("Marking the response. This can take a minute..."):
                outcomes = grade_submission_outcomes(
                    assessment.questions,
                    submission.submission_text,
                    submission.id,
                    answers=submission.answers or None,
                )
                service.save_grading_results([o.result for o in outcomes])
        except Exception:  # noqa: BLE001 - shown plainly, never a traceback
            st.error(
                "This could not be graded just now. Please try again in a minute.",
                icon=":material/error:",
            )
        else:
            st.session_state[AI_BUSY_KEY] = ai_problem(outcomes)
            st.rerun()
    st.stop()

st.divider()

# ---------------------------------------------------------------------------
# The student response
# ---------------------------------------------------------------------------
head_left, head_right = st.columns([3, 1])
with head_left:
    st.header(f"{submission.student_identifier} · {assessment.title}")
    st.caption(
        f"Submitted {local_time(submission.submitted_at).strftime('%d %b %Y, %H:%M')} · "
        f"Source: {submission.uploaded_filename or 'typed / pasted'}"
    )
with head_right:
    reviewed = sum(1 for r in results if r.is_reviewed)
    st.metric("Reviewed", f"{reviewed}/{len(results)}")

response_label = (
    "Full student response (answered question by question)"
    if submission.is_segmented
    else "Full student response (one block covering every question)"
)
with st.expander(response_label, expanded=False):
    st.text(submission.submission_text)

st.divider()

# ---------------------------------------------------------------------------
# Per-question review
# ---------------------------------------------------------------------------
for result in results:
    question = assessment.get_question(result.question_id)
    if question is None:
        st.warning(
            f"Question {result.question_id} is no longer part of this assessment; "
            "the saved result is shown below read-only.",
            icon=":material/warning:",
        )
        with st.container(border=True):
            st.markdown("### Removed question · read-only result")
            review_status_badge(result.review_status)
            st.metric(
                "Suggested score",
                f"{result.suggested_score:g} / {result.max_marks:g}",
            )
            st.markdown("**Saved student feedback**")
            st.text(result.teacher_approved_feedback or result.student_feedback)
            if result.teacher_approved_score is not None:
                st.caption(
                    f"Teacher-approved score: {result.teacher_approved_score:g} "
                    f"/ {result.max_marks:g}."
                )
        continue

    with st.container(border=True):
        title_col, badge_col = st.columns([3, 1])
        with title_col:
            question_number = attempt_service.question_number(assessment, question)
            st.markdown(f"### Question {question_number} · {question.max_marks:g} marks")
        with badge_col:
            review_status_badge(result.review_status)

        st.markdown(f"**Question:** {as_typed(question.question_text)}")

        if submission.is_segmented:
            st.markdown("**Their answer to this question**")
            answer = submission.answer_for(question.id)
            if answer.strip():
                st.text(answer)
            else:
                st.caption("Left blank.")

        ref_left, ref_right = st.columns(2)
        with ref_left:
            st.markdown("**Model answer**")
            st.info(as_typed(question.model_answer))
        with ref_right:
            st.markdown("**Marking criteria**")
            st.info(
                as_typed(question.marking_criteria)
                or "No marking criteria were provided."
            )

        # --- AI recommendation ---
        st.markdown("**AI recommendation** (not final)")
        rec_a, rec_b = st.columns([1, 2])
        with rec_a:
            st.metric(
                "Suggested score",
                f"{result.suggested_score:g} / {result.max_marks:g}",
            )
            st.caption("The student sees no score until you have decided every question.")
            confidence_badge(result.confidence)
        with rec_b:
            st.markdown("*What the response got right*")
            for item in result.correct_elements:
                st.markdown(f"- {as_typed(item)}")

            st.markdown("*Errors detected*")
            if not result.errors:
                st.markdown("- No errors were detected.")
            else:
                for error in result.errors:
                    st.markdown(
                        f"- **{error.error_type.label}** — {as_typed(error.explanation)}"
                    )

        st.markdown("**Suggested student feedback**")
        st.success(as_typed(result.student_feedback))
        st.caption(f":material/psychology: Note for you: {as_typed(result.teacher_note)}")

        st.markdown("---")

        # --- Teacher decision ---
        st.markdown("**Your decision**")
        default_score = (
            result.teacher_approved_score
            if result.teacher_approved_score is not None
            else result.suggested_score
        )
        default_feedback = result.teacher_approved_feedback or result.student_feedback

        score_col, feedback_col = st.columns([1, 3])
        with score_col:
            teacher_score = st.number_input(
                "Score to award",
                min_value=0.0,
                max_value=float(result.max_marks),
                value=float(default_score),
                step=0.5,
                key=_box_key("score", result),
                help=f"Must be between 0 and {result.max_marks:g}.",
            )
        with feedback_col:
            teacher_feedback = st.text_area(
                "Feedback the student will see",
                value=default_feedback,
                height=120,
                key=_box_key("feedback", result),
            )

        accept_col, save_col, flag_col = st.columns(3)
        key_suffix = f"{result.submission_id}_{result.question_id}"

        if accept_col.button(
            "Accept as-is",
            key=f"accept_{key_suffix}",
            width="stretch",
            help="Approve the AI score and feedback without changes.",
        ):
            if _save_decision(
                result,
                score=result.suggested_score,
                feedback=result.student_feedback,
                status=ReviewStatus.APPROVED,
            ):
                _forget_edits(result)
                st.rerun()

        if save_col.button(
            "Save my edits",
            key=f"edit_{key_suffix}",
            type="primary",
            width="stretch",
            help="Record the score and feedback exactly as you have written them above.",
        ):
            # The service decides whether this counts as APPROVED or EDITED.
            if _save_decision(
                result,
                score=teacher_score,
                feedback=teacher_feedback,
                status=ReviewStatus.EDITED,
            ):
                st.rerun()

        if flag_col.button(
            "Flag for review",
            key=f"flag_{key_suffix}",
            width="stretch",
            help="Park this result. It stays out of analytics until you approve it.",
        ):
            # The draft stays: a flagged result is parked to come back to, and
            # the teacher's half-finished edits are the context for that.
            if _save_decision(
                result, score=None, feedback=None, status=ReviewStatus.FLAGGED
            ):
                st.rerun()

        if result.is_reviewed:
            final = result.final_score
            st.caption(
                f":material/history: Currently recorded as "
                f"**{review_status_label(result.review_status)}**"
                + (f" at **{final:g} / {result.max_marks:g}**." if final is not None else ".")
            )

st.divider()
report_downloads(all_results, assessments, submissions, key_prefix="review")

privacy_notice()
