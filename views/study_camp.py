"""Study Camp - a short, targeted revision programme.

WHAT THIS FILE DOES
  Turns the weakness analysis into a day-by-day plan, then tracks whether the
  student actually improved against the baseline captured when the camp began.

WHERE THE LOGIC LIVES
  `study_camp_service.build_camp` picks the topics, difficulty and questions.
  This file only collects the choices and draws the result.

TRY CHANGING THIS
  `QUESTIONS_PER_SESSION` in services/study_camp_service.py changes how much
  work each day is.
"""

from __future__ import annotations

from datetime import datetime

import plotly.graph_objects as go
import streamlit as st

from components import charts
from components.ai_limit import ai_limit_note, topic_error
from components.layout import (
    as_typed,
    empty_state,
    how_it_works,
    local_time,
    metric_row,
    page_header,
    plain_error,
    privacy_notice,
)
from components.navigation import goto
from services import analytics_service as analytics
from services import assessment_service as service
from services import state as store
from services import study_camp_service as camps
from utils import palette

TEAL = palette.PRIMARY
NAVY = palette.PRIMARY_DARK
SAVE_FAILED = "Your camp could not be saved just now. Please try again in a minute."

student = store.get_current_user()
if student is None or not student.is_student:
    st.error("Sign in as a student to use this page.", icon=":material/error:")
    st.stop()

page_header(
    "Study Camp",
    "A short, focused programme built from your own weak spots.",
)

how_it_works(
    "Pick the topics you want to drill, work through one session a day, and record "
    "how you did. The camp shows whether you actually improved.",
    "When you are signed in, practice questions are written by Gemini from the "
    "topic and the kind of mistake - never your own answers. In the demo they come "
    "from built-in templates.",
)

assessments = service.list_assessments_for_student(student.id)
my_submissions = service.list_submissions(student_id=student.id)
my_results = service.list_grading_results(student_id=student.id)
frame = analytics.student_dataframe(student.id, my_results, assessments, my_submissions)

camp = service.active_camp_for(student.id)

# ---------------------------------------------------------------------------
# No camp yet: build one
# ---------------------------------------------------------------------------
if camp is None:
    if frame.empty:
        empty_state(
            "There is not enough work yet to know what you should revise.",
            "Add a few pieces of past work first, then come back.",
            icon=":material/inventory_2:",
        )
        if st.button("Go to My Work", type="primary"):
            goto("My Work")
        privacy_notice()
        st.stop()

    suggested = camps.suggest_topics(frame, limit=3)
    strength = analytics.topic_strength(frame)

    st.header("Build your camp")

    weak_without_practice = [
        topic
        for topic in analytics.weakest_topics(frame, limit=3, ceiling=camps.WEAKNESS_CEILING)
        if not camps.can_practise(topic)
    ]
    if not suggested and weak_without_practice:
        # Weak spots exist; there is just no practice for them here yet. Saying
        # "you are in good shape" here would contradict My Progress.
        st.info(
            "Your weakest "
            + ("topic is" if len(weak_without_practice) == 1 else "topics are")
            + " **" + "**, **".join(weak_without_practice) + "**, but there are no "
            "practice questions for "
            + ("it" if len(weak_without_practice) == 1 else "them")
            + " here yet. You can still build a camp from the topics below.",
            icon=":material/info:",
        )
    elif not suggested:
        st.success(
            "Nothing is currently below the revision threshold - you are in good "
            "shape across every topic with practice available.",
            icon=":material/task_alt:",
        )
        st.dataframe(
            strength.rename(
                columns={
                    "topic": "Topic",
                    "avg_percentage": "Average (%)",
                    "responses": "Questions",
                    "band": "Standing",
                }
            ),
            hide_index=True,
            width="stretch",
        )
        privacy_notice()
        st.stop()

    if suggested:
        st.info(
            "Suggested from your results: **" + "**, **".join(suggested) + "**.",
            icon=":material/target:",
        )

    options = camps.available_topics_for(frame)
    chosen = st.multiselect(
        "Topics to drill",
        options=options,
        default=suggested,
        # Without a key, a mark saved at that moment put the suggestions back.
        key="study_camp_topics",
        help="Weakest topics are pre-selected. You can override them.",
    )
    duration = st.slider(
        "How many days?",
        min_value=camps.MIN_DURATION_DAYS,
        max_value=camps.MAX_DURATION_DAYS,
        value=camps.DEFAULT_DURATION_DAYS,
        help="One session per day, rotating through your chosen topics.",
    )

    if chosen:
        baseline = camps.baseline_for(frame, chosen)
        missing = camps.topics_without_baseline(frame, chosen)
        if baseline is None:
            st.caption(
                "You have no marked work on those topics yet, so there is no "
                "baseline yet - the camp will start you at "
                f"**{camps.difficulty_for(baseline)}** difficulty."
            )
        else:
            st.caption(
                f"Your current average across those topics is **{baseline}%**. "
                f"That becomes the baseline the camp measures against, and it will "
                f"start you at **{camps.difficulty_for(baseline)}** difficulty."
                + (
                    f" No baseline yet for {', '.join(missing)}, so "
                    f"{'it is' if len(missing) == 1 else 'they are'} not counted in it."
                    if missing
                    else ""
                )
            )

    if st.button("Start my study camp", type="primary", disabled=not chosen):
        try:
            with st.spinner("Writing your practice questions..."):
                new_camp = camps.build_camp(
                    student_id=student.id,
                    frame=frame,
                    topics=chosen,
                    duration_days=duration,
                    # The student's own date: the server's can be a day behind.
                    started_on=local_time(datetime.now().astimezone()).date(),
                )
        except ValueError as exc:
            topic_error(exc, getattr(exc, "topic", "this topic"))
        else:
            with plain_error(SAVE_FAILED):
                service.save_study_camp(new_camp)
                st.rerun()

    privacy_notice()
    st.stop()

# ---------------------------------------------------------------------------
# Active camp
# ---------------------------------------------------------------------------
summary = camps.progress_summary(camp)
ai_limit_note()

head_a, head_b = st.columns([3, 1])
with head_a:
    st.header("Your current camp")
    st.caption(
        f"{camp.duration_days} days · {', '.join(camp.topics)} · "
        f"started {camp.started_on.strftime('%d %b %Y')}"
    )
with head_b:
    if st.button("Start over", width="stretch", help="Delete this camp and build a new one."):
        with plain_error(SAVE_FAILED):
            service.delete_study_camp(camp.id)
            st.rerun()
    if st.button("Take a mock exam", width="stretch", help="A timed paper on your camp topics."):
        goto("Mock Exam")

latest = summary["latest"]
improvement = summary["improvement"]
has_baseline = summary["baseline"] is not None
baseline_label = f"{summary['baseline']}%" if has_baseline else "No baseline yet"

metric_row(
    [
        ("Starting point", baseline_label, "Your average when the camp began."),
        (
            "Where you are now",
            f"{latest}%" if latest is not None else "—",
            "Average across the sessions you have completed.",
        ),
        (
            "Change",
            f"{improvement:+g} pts" if improvement is not None else "—",
            "Percentage points gained since starting."
            if has_baseline
            else "Shown once there is a baseline to compare against.",
        ),
        (
            "Sessions done",
            f"{summary['completed']}/{summary['total']}",
            "Work through one a day.",
        ),
    ]
)

st.progress(summary["progress"], text=f"{summary['progress']:.0%} complete")

if summary["is_complete"]:
    if improvement is not None and improvement > 0:
        st.success(
            f"Camp complete - you went from {summary['baseline']}% to {latest}%, "
            f"a gain of {improvement:+g} points.",
            icon=":material/celebration:",
        )
    elif not has_baseline:
        st.info(
            f"Camp complete - you averaged {latest}% across the sessions. "
            "This becomes your starting point for the next camp.",
            icon=":material/flag:",
        )
    else:
        st.info(
            "Camp complete. The scores have not moved much yet - it may be worth "
            "running another camp on the same topics.",
            icon=":material/replay:",
        )

# --- Before / after ---------------------------------------------------------
if latest is not None and has_baseline:
    figure = go.Figure()
    figure.add_bar(
        x=["Starting point", "Now"],
        y=[summary["baseline"], latest],
        marker_color=[palette.PRIMARY, palette.ORANGE],
        text=[f"{summary['baseline']}%", f"{latest}%"],
        textposition="outside",
    )
    figure.update_layout(yaxis=dict(range=[0, 105], title="Average score (%)"))
    charts.render(figure, height=280, legend=False)

st.divider()

# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
st.header("Your sessions")

for session in camp.sessions:
    status = "✓" if session.completed else "○"
    label = f"{status}  Day {session.day} · {session.topic}"
    if session.completed and session.percentage is not None:
        label += f" · {session.score}/{session.question_count} ({session.percentage:g}%)"

    with st.expander(label, expanded=not session.completed and not summary["is_complete"]):
        st.caption(session.skill_focus)

        for number, question in enumerate(session.questions, start=1):
            st.markdown(f"**{number}.** {as_typed(question)}")

        with st.expander("Stuck? Show the method hints"):
            st.caption(
                "These are method reminders, not worked answers - try the question first."
            )
            for number, hint in enumerate(session.method_hints, start=1):
                st.markdown(f"**{number}.** {as_typed(hint)}")

        st.markdown("---")
        if session.completed:
            st.success(
                f"Recorded: {session.score} out of {session.question_count} correct.",
                icon=":material/check_circle:",
            )
            if st.button("Change my answer", key=f"reopen_{camp.id}_{session.day}"):
                with plain_error(SAVE_FAILED):
                    camps.reopen_session(camp, session.day)
                    service.save_study_camp(camp)
                    st.rerun()
        else:
            score = st.number_input(
                "How many did you get right?",
                min_value=0,
                max_value=session.question_count,
                value=0,
                step=1,
                key=f"score_{camp.id}_{session.day}",
            )
            if st.button(
                "Mark this session done",
                type="primary",
                key=f"done_{camp.id}_{session.day}",
            ):
                try:
                    camps.record_session_result(camp, session.day, int(score))
                except ValueError as exc:
                    st.error(str(exc), icon=":material/error:")
                else:
                    with plain_error(SAVE_FAILED):
                        service.save_study_camp(camp)
                        st.rerun()

privacy_notice()
