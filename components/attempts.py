"""Rendering for the attempt loop: progress, and comparing your attempts.

Drawing only. The history comes from `services/attempt_service.py` and every
piece of feedback still goes through `grading_service.student_safe_view`, so
the comparison cannot become a way of reading the model answer.
"""

from __future__ import annotations

from typing import Sequence

import streamlit as st

from components.layout import as_typed, badge_row, hint_note
from components.status_badges import error_chip, outcome_badge
from models import Question, Subject
from models.grading import rating_for
from services import hint_service
from services.grading_service import student_safe_view

# How many attempt tiles sit side by side before the next one wraps.
_ATTEMPTS_PER_ROW = 3


def attempt_comparison(
    question: Question,
    number: int,
    history: Sequence[dict],
    subject: Subject = Subject.MATHEMATICS,
) -> None:
    """Show every go at one question side by side, oldest first.

    Seeing attempt 1 next to attempt 2 is the point: what a student changed
    between them is the actual learning, and it is invisible if they only ever
    see the latest result.
    """
    if not history:
        return

    st.markdown(f"**Q{number}.** {as_typed(question.question_text)}")

    # Three across is the most that stays readable on a laptop, and the layout
    # CSS collapses each row to a single column on a phone. A fourth and fifth
    # go therefore start a new row instead of shrinking every earlier one.
    entries = list(history)
    for start in range(0, len(entries), _ATTEMPTS_PER_ROW):
        chunk = entries[start : start + _ATTEMPTS_PER_ROW]
        columns = st.columns(len(chunk))
        for column, entry in zip(columns, chunk):
            with column:
                with st.container(border=True):
                    _attempt_column(history, entry, question, subject)

    latest = history[-1]
    if not latest["is_settled"]:
        # More goes at the same question earns a more pointed hint - never more
        # of the answer. See `hint_service.escalating_pointers`.
        level = hint_service.hint_level_for(len(history))
        hint_note(f"What to change next time · hint level {level}")
        with st.spinner("Writing your next hint..."):
            view = student_safe_view(
                latest["result"], question, subject, hint_level=level,
                student_answer=latest["answer"] or "",
            )
        for pointer in view["pointers"]:
            st.markdown(f"- {as_typed(pointer)}")


def _attempt_column(
    history: Sequence[dict],
    entry: dict,
    question: Question,
    subject: Subject,
) -> None:
    """One attempt's tile: score, verdict, what was written, what was flagged."""
    if entry.get("is_flagged"):
        # A flagged result carries no score until the teacher decides (BUG-007).
        st.metric(f"Attempt {entry['attempt_number']}", "—")
        st.caption("Your teacher is taking a second look at this one, so it has no score yet.")
        outcome_badge(False)
        answer = (entry["answer"] or "").strip()
        st.caption("What you wrote")
        st.text(answer if answer else "(left blank)")
        return

    previous = _previous_score(history, entry)
    rating = entry["result"].rating
    delta = None
    if previous is not None:
        change = rating - rating_for(previous, entry["max_marks"])
        delta = f"{change:+d}" if change else "no change"

    st.metric(
        f"Attempt {entry['attempt_number']}",
        f"{rating}/5",
        delta=delta,
        delta_color="normal" if delta and delta != "no change" else "off",
    )
    st.caption(f"{entry['score']:g}/{entry['max_marks']:g} marks")
    outcome_badge(entry["is_settled"])

    answer = (entry["answer"] or "").strip()
    st.caption("What you wrote")
    st.text(answer if answer else "(left blank)")

    view = student_safe_view(entry["result"], question, subject)
    if view["error_labels"]:
        badge_row(error_chip(label, render=False) for label in view["error_labels"])
    else:
        st.caption("Nothing flagged.")


def _previous_score(history: Sequence[dict], entry: dict) -> float | None:
    """The score on the attempt before this one, or None for the first."""
    index = list(history).index(entry)
    # Compare against the last attempt that actually has a score: a flagged
    # attempt in between has none.
    for earlier in reversed(list(history)[:index]):
        if not earlier.get("is_flagged"):
            return earlier["score"]
    return None
