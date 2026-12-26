"""My Work - the student's landing page.

WHAT THIS FILE DOES
  Lets a student upload a past piece of work (homework, exercise, mock exam),
  runs the mock grader over it, and shows an AI *estimate* plus pointers.

WHAT IT DELIBERATELY DOES NOT DO
  It never shows the model answer or the marking scheme. Everything the student
  sees goes through `grading_service.student_safe_view`, which strips anything
  that would turn the app into a way of getting homework answers.

TRY CHANGING THIS
  Swap the `st.metric` for `st.progress` and see how the estimate reads.
"""

from __future__ import annotations

from contextlib import suppress

import streamlit as st
from pydantic import ValidationError as PydanticValidationError

from components.ai_limit import ai_limit_note
from components.answer_split import split_answer_editor
from components.attempts import attempt_comparison
from components.guidance import guidance_list
from components.layout import (
    as_typed,
    badge_row,
    distinct_labels,
    empty_state,
    gone_choice,
    local_time,
    metric_row,
    page_header,
    privacy_notice,
    steady_selectbox,
)
from components.navigation import goto
from components.status_badges import confidence_badge, error_chip
from models import Assessment, Submission
from services import analytics_service as analytics
from services import assessment_service as service
from services import attempt_service
from services import document_service
from services import hint_service
from services import state as store
from services import study_camp_service as camps
from services.ai_grading_service import AI_LIMIT, ai_problem
from services.ai_usage_service import LIMIT_MESSAGE
from services.grading_service import grade_submission_outcomes, student_safe_view
from utils.config import ALLOWED_UPLOAD_EXTENSIONS, MAX_UPLOAD_BYTES

EXTRACTED_KEY = "student_upload_extracted"
# A success message set just before st.rerun(), shown once on the next run.
FLASH_KEY = "student_home_flash"
# Shown with the flash when the AI could not mark and the rule-based grader
# stood in, so a rougher estimate is never passed off as the usual one.
AI_BUSY_KEY = "student_home_ai_busy"
# Work that was not saved whole: the connection dropped, or another click stopped
# the page. It doesn't count, so what was typed stays in its boxes, and it is
# deleted when the work is sent again. A teacher can read its text until then.
UNFINISHED_KEY = "unfinished_work"
# Work this page has already tried to mark again (see `_mark`).
MARKED_AGAIN_KEY = "student_home_marked_again"
# How many pieces of work "Your recent work" shows before "Show older work".
RECENT_LIMIT = 5

student = store.get_current_user()
if student is None or not student.is_student:
    st.error("Sign in as a student to use this page.", icon=":material/error:")
    st.stop()
# Upload text is per user, so it never shows up for the next person here.
EXTRACTED_KEY = f"{EXTRACTED_KEY}:{student.id}"
# Only the student can delete their work, so this waits for them to sign in again.
unfinished = st.session_state.setdefault(f"{UNFINISHED_KEY}:{student.id}", {})


def _save_whole(work: Submission) -> None:
    """Save new work, after deleting what an earlier try at it left behind."""
    for left in [w for w in unfinished.values() if w.assessment_id == work.assessment_id]:
        service.delete_submission(left.id)
        del unfinished[left.id]
    unfinished[work.id] = work
    service.save_new_submission(work)
    del unfinished[work.id]


page_header(
    "My Work",
    store.identity_line(student),
    "Add work you have already done and get an instant estimate of how it would "
    "score, plus what to work on. Your teacher's mark is always the real one.",
)

_flash = st.session_state.pop(FLASH_KEY, None)
if _flash:
    st.success(_flash, icon=":material/check_circle:")
_ai_problem = st.session_state.pop(AI_BUSY_KEY, "")
if _ai_problem == AI_LIMIT:
    st.warning(LIMIT_MESSAGE, icon=":material/hourglass_top:")
elif _ai_problem:
    st.warning(
        "The AI marker was busy (it has a free daily limit), so the simpler "
        "built-in marker made this estimate - it is rougher than usual. Add your "
        "next piece later for an AI estimate.",
        icon=":material/hourglass_top:",
    )

st.info(
    "Camp Prep AI gives you **pointers, not answers**. It will tell you where you went "
    "wrong and what to practise - it will not do your homework for you.",
    icon=":material/lightbulb:",
)

# ---------------------------------------------------------------------------
# Where the student currently stands
# ---------------------------------------------------------------------------
assessments = service.list_assessments_for_student(student.id)
my_results = service.list_grading_results(student_id=student.id)
_with_marks = {r.submission_id for r in my_results}
my_submissions = [
    s
    for s in service.list_submissions(student_id=student.id)
    if s.id not in unfinished or s.id in _with_marks
]
assessments_by_id = {a.id: a for a in assessments}


def _mark(work: Submission, work_set: Assessment) -> None:
    """Mark self-study work and save its marks. The next run shows them."""
    state = attempt_service.build_state(work_set, student.id, my_submissions, my_results)
    with st.spinner("Marking your answers. This can take a minute..."):
        outcomes = grade_submission_outcomes(
            work_set.questions,
            work.submission_text,
            work.id,
            answers=work.answers or None,
            # Only the outstanding questions are marked. A question already
            # settled keeps the result that settled it.
            only_question_ids=[
                q.id for q in attempt_service.outstanding_questions(work_set, state)
            ],
        )
        service.save_grading_results([o.result for o in outcomes])
    st.session_state.pop(EXTRACTED_KEY, None)
    st.session_state[FLASH_KEY] = "Added. Your estimate is below."
    st.session_state[AI_BUSY_KEY] = ai_problem(outcomes)


# The latest self-study has no marks when its marking was cut short: another click
# stops the page, and so does leaving it. That used up an attempt and showed
# nowhere, so it is marked here instead.
_latest = max(
    (s for s in my_submissions if s.is_self_study and not s.is_mock_exam),
    key=lambda s: s.submitted_at,
    default=None,
)
_tried = st.session_state.setdefault(MARKED_AGAIN_KEY, set())
if _latest and _latest.id not in _with_marks and _latest.id not in _tried:
    _its_set = assessments_by_id.get(_latest.assessment_id)
    if _its_set and _its_set.is_gradable and not _its_set.is_archived:
        try:
            _mark(_latest, _its_set)
        except Exception:  # noqa: BLE001 - shown plainly, never a traceback
            _tried.add(_latest.id)
            st.error(
                f"Your answers for **{_its_set.title}** are saved, but could not be "
                "marked just now. Sign in again later and they will be marked.",
                icon=":material/error:",
            )
        else:
            _tried.add(_latest.id)
            st.rerun()

newest_first = sorted(
    (s for s in my_submissions if s.assessment_id in assessments_by_id),
    key=lambda s: s.submitted_at,
    reverse=True,
)
frame = analytics.student_dataframe(student.id, my_results, assessments, my_submissions)

average = round(float(frame["percentage"].mean()), 1) if not frame.empty else None
# A mock exam is saved once per set its questions came from; it is one sitting.
pieces_of_work = len([s for s in my_submissions if not s.is_mock_exam]) + len(
    {s.submitted_at for s in my_submissions if s.is_mock_exam}
)
weakest = analytics.weakest_topics(frame, limit=1)
# The prompt to build a camp only below the camp's own threshold: Study
# Camp would otherwise answer "you are in good shape" for a topic at 96%.
needs_camp = analytics.weakest_topics(frame, limit=1, ceiling=camps.WEAKNESS_CEILING)

metric_row(
    [
        ("Pieces of work", pieces_of_work, "Everything you have added so far; a mock exam counts once."),
        (
            "Average score",
            f"{average}%" if average is not None else "No marks yet",
            "Across every question you have uploaded.",
        ),
        (
            "Topics covered",
            frame["topic"].nunique() if not frame.empty else 0,
            "More topics means a more reliable picture.",
        ),
        (
            "Weakest topic",
            weakest[0] if weakest else "Pending first test",
            "Where a study camp would help most.",
        ),
    ]
)

if needs_camp:
    action_a, action_b = st.columns([3, 1])
    with action_a:
        st.warning(
            f"**{needs_camp[0]}** is your weakest topic right now.",
            icon=":material/priority_high:",
        )
    with action_b:
        if st.button("Build a study camp", type="primary", width="stretch"):
            goto("Study Camp")

st.divider()

# ---------------------------------------------------------------------------
# Recent work and its estimates
# ---------------------------------------------------------------------------
def recent_work() -> None:
    """Pieces of work, newest first: estimates, and the teacher's real marks."""
    st.header("Your recent work")

    if not my_submissions:
        empty_state(
            "You have not added any work yet.",
            "Add a piece above and you will get an estimate straight away.",
            icon=":material/inbox:",
        )
        return

    recent = newest_first[:RECENT_LIMIT]
    # A teacher may mark a piece after five newer ones have been added, and this
    # is the only place its mark shows.
    if len(newest_first) > RECENT_LIMIT and st.toggle(
        f"Show older work ({len(newest_first) - RECENT_LIMIT} more)",
        key="student_home_show_older",
    ):
        recent = newest_first

    for submission in recent:
        parent = assessments_by_id[submission.assessment_id]
        results = attempt_service.in_question_order(
            parent, [r for r in my_results if r.submission_id == submission.id]
        )
        # Work handed in to the teacher shows no score until the teacher has
        # decided every question: an AI suggestion they have not checked yet is
        # not a mark, and this is work the teacher marks.
        if not submission.is_self_study and not attempt_service.is_marked(results):
            with st.container(border=True):
                st.markdown(
                    f"**{parent.title}** · handed in "
                    f"{local_time(submission.submitted_at).strftime('%d %b %Y')}"
                )
                st.caption(
                    ":material/hourglass_top: Waiting for your teacher to mark it."
                )
            continue
        if not results:
            continue

        # Flagged results are unscored, so they stay out of the total.
        scored = [r for r in results if not attempt_service.is_flagged(r)]
        awarded = sum(r.effective_score for r in scored)
        available = sum(r.max_marks for r in scored)
        official = all(r.is_finalised for r in results)

        header = (
            f"{'Mock exam: ' if submission.is_mock_exam else ''}{parent.title} · "
            f"{local_time(submission.submitted_at).strftime('%d %b %Y')} · "
            + (f"{awarded:g}/{available:g}" if scored else "no score yet")
        )
        with st.expander(header, expanded=submission is recent[0]):
            if official:
                st.success(
                    "Your teacher has reviewed this, so these are real marks.",
                    icon=":material/verified:",
                )
            else:
                st.info(
                    "This is an **AI estimate**, not a real mark. Your teacher decides "
                    "your actual grade.",
                    icon=":material/smart_toy:",
                )

            for index, result in enumerate(results, start=1):
                question = parent.get_question(result.question_id)
                if question is None:
                    continue
                view = student_safe_view(result, question)

                number = attempt_service.question_number(parent, question)
                st.markdown(f"**Q{number}.** {as_typed(view['question_text'])}")
                score_col, detail_col = st.columns([1, 3])
                with score_col:
                    if view["is_flagged"]:
                        st.metric("Rating", "—")
                        st.caption(
                            "Your teacher flagged this for a second look, so it has "
                            "no score yet."
                        )
                    else:
                        st.metric(
                            "Rating (estimate)" if view["is_estimate"] else "Rating",
                            f"{view['rating']} / 5",
                            help="How good this answer is, from 1 (not there yet) to 5 (spot on).",
                        )
                        st.caption(
                            f"{view['rating_label']} · {view['score']:g}/{view['max_marks']:g} marks"
                        )
                        confidence_badge(view["confidence"])
                with detail_col:
                    if view["teacher_feedback"]:
                        st.markdown("*Your teacher's feedback*")
                        st.markdown(as_typed(view["teacher_feedback"]))
                    elif view["feedback"]:
                        st.markdown("*Feedback*")
                        st.markdown(as_typed(view["feedback"]))
                    if view["strengths"]:
                        st.markdown("*What went well*")
                        for item in view["strengths"]:
                            st.markdown(f"- {as_typed(item)}")
                    if view["error_labels"]:
                        st.markdown("*What to look at*")
                        badge_row(
                            error_chip(label, render=False)
                            for label in view["error_labels"]
                        )
                    st.markdown("*Next steps*")
                    for pointer in view["pointers"]:
                        st.markdown(f"- {as_typed(pointer)}")
                if index < len(results):
                    st.markdown("---")


# ---------------------------------------------------------------------------
# Add a piece of work
# ---------------------------------------------------------------------------
st.header("Add a piece of work")

if not assessments:
    empty_state(
        "There are no question sets to work from yet.",
        "Type up the questions you have been set on My Questions, then come back "
        "here to work through them.",
        icon=":material/assignment_late:",
    )
    if st.button("Add my questions", type="primary"):
        goto("My Questions")
    privacy_notice()
    st.stop()

labels = distinct_labels(
    {
        a.id: (
            f"{a.title} · {a.assessment_type.label} · {a.topic}"
            + (" · mine" if a.student_created else "")
        )
        for a in assessments
    },
    {a.id: f"from {local_time(a.created_at):%d %b}" for a in assessments},
)
gone = gone_choice(labels, "student_home_set")
if gone:
    st.warning(
        "The work you had open here has been removed or archived, so answers for "
        "it can no longer be added. Pick another piece below.",
        icon=":material/assignment_late:",
    )
    written = [
        str(text)
        for box, text in st.session_state.items()
        if str(box).startswith(f"hand_in_{gone}_") and str(text).strip()
    ]
    if written:
        st.caption("This is what you wrote. Copy it now if you want to keep it.")
        st.code("\n\n".join(written), language=None, wrap_lines=True)
selected_id = steady_selectbox(
    "Which piece of work is this?", labels, key="student_home_set"
)
assessment = service.get_assessment(selected_id)
if assessment is None:
    st.error("That assessment could not be found.", icon=":material/error:")
    st.stop()

if assessment.is_archived:
    st.info(
        "This assessment is archived. Your past submissions and marks are "
        "kept, but you cannot add another attempt.",
        icon=":material/archive:",
    )
    st.divider()
    recent_work()
    privacy_notice()
    st.stop()

if not assessment.is_gradable:
    # No model answers, so there is nothing to mark against and a score would be
    # invented. Guidance is the useful, honest thing to give instead: how to go
    # at each question, built from the question text alone.
    missing = len(assessment.questions_missing_model_answers)
    if service.can_edit(assessment, student):
        st.info(
            f"**{assessment.title}** has no answers saved against it, so Camp Prep AI "
            "cannot score it. Here is how to approach each question instead.",
            icon=":material/lightbulb:",
        )
        with st.spinner("Writing hints for each question..."):
            guidance = hint_service.guidance_for_questions(assessment.questions, assessment.subject)
        guidance_list(guidance)
        st.caption(
            f"{missing} question{'s have' if missing != 1 else ' has'} no answer stored. Add the answers on My "
            "Questions when you have the mark scheme, and this set becomes scorable."
        )
        guide_col, _ = st.columns([1, 3])
        with guide_col:
            if st.button("Add the answers", width="stretch"):
                goto("My Questions")
        privacy_notice()
        st.stop()

    # A teacher's set. Its answers never reach a student's session (BUG-001), so
    # it cannot be scored here: the student hands their answers in, and the
    # teacher marks them on Review Grading with their own answers (migration 014).
    handed_in = service.handed_in_work(student.id, assessment.id, my_submissions)
    if handed_in is not None:
        marked = attempt_service.is_marked(
            [r for r in my_results if r.submission_id == handed_in.id]
        )
        st.success(
            f"You handed in **{assessment.title}** on "
            f"{local_time(handed_in.submitted_at).strftime('%d %b %Y')}. "
            + (
                "Your teacher has marked it: see Your recent work below."
                + (
                    ""
                    if handed_in.id in {s.id for s in newest_first[:RECENT_LIMIT]}
                    else " Switch on Show older work there to find it."
                )
                if marked
                else "Your teacher marks it, and the mark shows under Your recent "
                "work once they have."
            ),
            icon=":material/task_alt:",
        )
    else:
        st.info(
            f"**{assessment.title}** is marked by your teacher. Write your answers "
            "below and hand them in; your teacher marks them, so there is no "
            "instant estimate for this one.",
            icon=":material/assignment_turned_in:",
        )
        if st.toggle("Show me how to approach these", key=f"hints_{assessment.id}"):
            st.caption(
                "Method only. This never contains the answer - it is built from the "
                "question text and nothing else."
            )
            with st.spinner("Writing hints..."):
                guidance = hint_service.guidance_for_questions(
                    assessment.questions, assessment.subject
                )
            guidance_list(guidance)

        # A form, so every answer is committed together when Hand in is pressed
        # rather than each box on blur.
        with st.form(f"hand_in_{assessment.id}"):
            st.caption(
                "Leave a question blank if you did not attempt it. Once handed in, "
                "your answers go to your teacher and can no longer be changed."
            )
            hand_in_answers = {
                question.id: st.text_area(
                    f"Q{number}. ({question.max_marks:g} marks) "
                    f"{as_typed(question.question_text)}",
                    height=120,
                    key=f"hand_in_{assessment.id}_{question.id}",
                    placeholder="Your answer, including your working.",
                )
                for number, question in enumerate(assessment.questions, start=1)
            }
            hand_in_pressed = st.form_submit_button("Hand in", type="primary")

        if hand_in_pressed:
            if not any(answer.strip() for answer in hand_in_answers.values()):
                st.error(
                    "Add at least one answer before handing in.", icon=":material/error:"
                )
            else:
                work = service.build_submission(
                    assessment_id=assessment.id,
                    student_identifier=service.student_label(student.display_name),
                    answers=hand_in_answers,
                    questions=assessment.questions,
                    student_id=student.id,
                    # Not self-study: it goes to the teacher's Review queue.
                    is_self_study=False,
                )
                try:
                    _save_whole(work)
                except Exception:  # noqa: BLE001 - shown plainly, never a traceback
                    st.error(
                        "Your work could not be handed in just now. Please try again "
                        "in a minute.",
                        icon=":material/error:",
                    )
                else:
                    st.session_state[FLASH_KEY] = (
                        f"Handed in. Your teacher will mark {assessment.title}."
                    )
                    st.rerun()

    st.divider()
    recent_work()
    privacy_notice()
    st.stop()

# ---------------------------------------------------------------------------
# Where this set has got to
#
# The attempt loop: settled questions drop out, and the next attempt covers
# only what is still outstanding.
# ---------------------------------------------------------------------------
state = attempt_service.build_state(
    assessment, student.id, my_submissions, my_results
)
outstanding = attempt_service.outstanding_questions(assessment, state)
settled = attempt_service.settled_questions(assessment, state)
outstanding_numbers = [attempt_service.question_number(assessment, q) for q in outstanding]

if state.has_started:
    st.progress(
        state.progress_fraction,
        text=f"{state.settled_count} of {len(state.standings)} questions settled "
        f"· attempt {state.attempts_used} of {state.max_attempts}",
    )

if settled:
    with st.expander(f"Settled — {len(settled)} question{'s' if len(settled) != 1 else ''} you got right"):
        st.caption(
            "These are done. They are left out of your next attempt so you can "
            "put your time into what is left."
        )
        for question in settled:
            standing = attempt_service.standing_for(state, question.id)
            number = assessment.questions.index(question) + 1
            st.markdown(f"**Q{number}.** {as_typed(question.question_text)}")
            st.caption(
                f":material/check_circle: {standing.best_score:g}/"
                f"{standing.max_marks:g} on attempt {standing.best_on_attempt}"
            )

if state.is_complete:
    st.success(
        f"**{assessment.title}** is finished — every question settled in "
        f"{state.attempts_used} attempt{'s' if state.attempts_used != 1 else ''}. Pick another set, or build a study "
        "camp to keep it there.",
        icon=":material/military_tech:",
    )

if state.is_exhausted:
    st.warning(
        f"You have used all {state.max_attempts} attempts on **{assessment.title}** "
        f"and {len(outstanding)} question{'s are' if len(outstanding) != 1 else ' is'} still not right. That usually "
        "means another go at the same question is not what will help. Take a "
        "break, then bring these to your teacher — or use the guidance below to "
        "work out where the method is going wrong.",
        icon=":material/pause_circle:",
    )
    with st.expander("How to approach the ones you have left", expanded=True):
        with st.spinner("Writing hints..."):
            guidance = hint_service.guidance_for_questions(outstanding, assessment.subject)
        guidance_list(guidance, numbers=outstanding_numbers)

# The input form only exists while there is something left to attempt. A
# finished or exhausted set still shows its history below.
if state.can_attempt:
    with st.expander("See the questions"):
        for index, question in enumerate(assessment.questions, start=1):
            st.markdown(
                f"**Q{index}. ({question.max_marks:g} marks)** "
                f"{as_typed(question.question_text)}"
            )

    # Available before an attempt as well as after one - a student who is stuck at
    # the start should not have to submit something wrong to get a pointer. A
    # toggle rather than an expander: expander bodies run even when closed, and
    # the hints may cost an AI call, so they are only made when asked for.
    if st.toggle("Show me how to approach these", key=f"hints_{assessment.id}"):
        st.caption(
            "Method only. This never contains the answer - it is built from the "
            "question text and nothing else."
        )
        with st.spinner("Writing hints..."):
            guidance = hint_service.guidance_for_questions(outstanding, assessment.subject)
        guidance_list(guidance, numbers=outstanding_numbers)

    mode = st.radio(
        "How do you want to add your answers?",
        ["Question by question", "One block of text", "Upload a file"],
        horizontal=True,
        help="Answering question by question is better: it lets Camp Prep AI tell you "
        "exactly which questions to try again.",
    )

    response_text = ""
    uploaded_name = None
    # question_id -> answer. Stays None unless the student answers per question,
    # which is what tells the grader to mark each question on its own.
    answers: dict[str, str] | None = None

    if mode == "Question by question":
        st.session_state.pop(EXTRACTED_KEY, None)
        st.caption(
            "Leave a question blank if you did not attempt it — that is useful "
            "information, not a problem."
        )
        answers = {}
        for question in outstanding:
            # Numbered by position in the whole set, not in this attempt, so Q4
            # stays Q4 once the earlier questions have dropped out.
            number = assessment.questions.index(question) + 1
            standing = attempt_service.standing_for(state, question.id)
            label = (
                f"Q{number}. ({question.max_marks:g} marks) "
                f"{as_typed(question.question_text)}"
            )
            if standing and standing.has_been_attempted:
                label += f"  ·  best so far {standing.best_score:g}/{standing.max_marks:g}"
            answers[question.id] = st.text_area(
                label,
                height=120,
                # Keyed by attempt so a new attempt starts with empty boxes rather
                # than the previous answer still sitting there.
                key=f"answer_{assessment.id}_{question.id}_{state.next_attempt_number}",
                placeholder="Your answer, including your working.",
            )
        response_text = "\n".join(a for a in answers.values() if a.strip())
    elif mode == "One block of text":
        st.session_state.pop(EXTRACTED_KEY, None)
        response_text = st.text_area(
            "Your answers",
            height=200,
            placeholder="Write out what you answered, including your working.",
        )
    else:
        allowed = ", ".join(sorted(ext.lstrip(".") for ext in ALLOWED_UPLOAD_EXTENSIONS))
        st.caption(
            f"Allowed: {allowed}. Max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB. "
            "Photos of handwriting are not readable yet."
        )
        uploaded = st.file_uploader(
            "Your work", type=[ext.lstrip(".") for ext in sorted(ALLOWED_UPLOAD_EXTENSIONS)]
        )
        if uploaded is not None:
            extraction = document_service.read_uploaded_file(uploaded)
            if extraction.success:
                st.session_state[EXTRACTED_KEY] = {
                    "text": extraction.text,
                    "filename": extraction.filename,
                }
                st.success(extraction.message, icon=":material/check_circle:")
            else:
                st.session_state.pop(EXTRACTED_KEY, None)
                st.error(extraction.message, icon=":material/error:")

        stored = st.session_state.get(EXTRACTED_KEY)
        if stored:
            uploaded_name = stored["filename"]
            st.markdown("**What we read from your file** — fix anything that came out wrong.")
            response_text = st.text_area("Your answers", value=stored["text"], height=200)
            if response_text.strip():
                st.markdown("**Which answer goes to which question**")
                # Split against the whole set, since the file is numbered that
                # way, but only the questions still outstanding are graded.
                answers = split_answer_editor(
                    response_text,
                    assessment.questions,
                    key_prefix=f"student_split_{assessment.id}_{state.next_attempt_number}",
                    only_question_ids=[q.id for q in outstanding],
                )

    known_mark = st.checkbox(
        "My teacher already marked this",
        help="Adding the mark you were given lets Camp Prep AI flag if it reads the work "
        "very differently - worth asking your teacher about.",
    )
    teacher_mark = None
    if known_mark and state.has_started:
        # A re-attempt only re-grades the outstanding questions, so a mark for
        # the whole paper cannot be compared with it. Record it on attempt 1.
        st.caption(
            "Add your teacher's mark on your first attempt only - a re-attempt "
            "covers just the questions still outstanding."
        )
    elif known_mark:
        teacher_mark = st.number_input(
            f"Mark your teacher gave (out of {assessment.max_marks:g})",
            min_value=0.0,
            max_value=float(assessment.max_marks),
            value=0.0,
            step=0.5,
        )

    submit_label = (
        "Get my estimate"
        if not state.has_started
        else f"Submit attempt {state.next_attempt_number}"
    )

    # The key ties a press to this set and attempt. Should the set go away, or the
    # attempt be saved already, the press is dropped and not used on the next one.
    if st.button(
        submit_label,
        type="primary",
        key=f"answer_send_{assessment.id}_{state.next_attempt_number}",
    ):
        if not (response_text or "").strip():
            st.error(
                "Add your answers first - type them in or upload a readable file.",
                icon=":material/error:",
            )
        else:
            try:
                submission = service.build_submission(
                    assessment_id=assessment.id,
                    student_identifier=service.student_label(student.display_name),
                    # Left empty for a typed per-question submission so the
                    # service composes a properly numbered transcript. A split
                    # upload keeps the file's own text as its transcript.
                    submission_text=(
                        "" if mode == "Question by question" else response_text
                    ),
                    answers=answers,
                    questions=outstanding,
                    uploaded_filename=uploaded_name,
                    student_id=student.id,
                    is_self_study=True,
                    teacher_awarded_score=teacher_mark,
                    attempt_number=state.next_attempt_number,
                )
                _save_whole(submission)
            except PydanticValidationError as exc:
                st.error("That could not be saved:", icon=":material/error:")
                for issue in exc.errors():
                    st.markdown(f"- {issue['msg']}")
            except Exception:  # noqa: BLE001 - shown plainly, never a traceback
                st.error(
                    "Your work could not be added just now. Please try again in a "
                    "minute.",
                    icon=":material/error:",
                )
            else:
                try:
                    _mark(submission, assessment)
                except Exception:  # noqa: BLE001 - shown plainly, never a traceback
                    # Taken back out, so that trying again starts clean. If that
                    # fails too, the next run marks it.
                    with suppress(Exception):
                        service.delete_submission(submission.id)
                    st.error(
                        "Your work could not be marked just now, so it has not been "
                        "added. Please try again in a minute.",
                        icon=":material/error:",
                    )
                else:
                    st.rerun()

st.divider()

# ---------------------------------------------------------------------------
# How your attempts compare
#
# Only useful once there is more than one go at something. What a student
# changed between two attempts is the learning; seeing only the latest result
# hides it.
# ---------------------------------------------------------------------------
attempts = attempt_service.attempts_for(student.id, assessment.id, my_submissions)

if len(attempts) > 1:
    st.header("How your attempts compare")
    st.caption(
        f"Your goes at **{assessment.title}**, oldest first. Only questions you "
        "have tried more than once are shown."
    )

    shown = 0
    for number, question in enumerate(assessment.questions, start=1):
        history = attempt_service.attempt_history(
            assessment, question.id, attempts, my_results
        )
        if len(history) < 2:
            continue
        with st.container(border=True):
            attempt_comparison(question, number, history, assessment.subject)
        shown += 1

    if not shown:
        st.caption("Nothing to compare yet — every question so far has one attempt.")
    # The hints above may just have used the last AI call of the day.
    if _ai_problem != AI_LIMIT:  # already said at the top
        ai_limit_note()

    st.divider()

recent_work()
privacy_notice()
