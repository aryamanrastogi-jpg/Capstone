"""Upload Responses - paste or upload an anonymised student response."""

from __future__ import annotations

import streamlit as st
from pydantic import ValidationError as PydanticValidationError

from components.answer_split import split_answer_editor
from components.layout import (
    as_typed,
    distinct_labels,
    empty_state,
    gone_choice,
    local_time,
    page_header,
    privacy_notice,
    steady_selectbox,
    student_labels,
)
from components.navigation import goto
from services import assessment_service as service
from services import document_service
from services import state as store
from services.ai_grading_service import AI_LIMIT, ai_problem
from services.ai_usage_service import LIMIT_MESSAGE
from services.attempt_service import attempts_for
from services.grading_service import grade_submission_outcomes
from utils.config import ALLOWED_UPLOAD_EXTENSIONS, MAX_UPLOAD_BYTES

EXTRACTED_KEY = "upload_extracted"
JUST_SAVED_KEY = "upload_just_saved"

# Teacher-only page. Navigation already keeps students out; this is the second
# line of defence if the page is reached directly.
_viewer = store.get_current_user()
if _viewer is None or not _viewer.is_teacher:
    st.error("Sign in as a teacher to use this page.", icon=":material/error:")
    st.stop()

page_header(
    "Upload Responses",
    "Add a student response by pasting the text or uploading a file.",
    "Digital PDFs and plain text files are supported. Handwritten or scanned pages "
    "are not readable in this version.",
)

st.warning(
    "Use an anonymous student code such as S-8201. Do not enter real student names.",
    icon=":material/privacy_tip:",
)

assessments = service.list_assessments_for_teacher()
if not assessments:
    empty_state(
        "You need an assessment before you can add responses.",
        "Create one first, then come back to this page.",
        icon=":material/assignment_late:",
    )
    if st.button("Create an assessment", type="primary"):
        goto("Create Assessment")
    st.stop()

# ---------------------------------------------------------------------------
# Choose the assessment
# ---------------------------------------------------------------------------
labels = distinct_labels(
    {a.id: f"{a.title} · Grade {a.grade_level} · {a.max_marks:g} marks" for a in assessments},
    {a.id: f"set {local_time(a.created_at):%d %b}" for a in assessments},
)
set_is_gone = gone_choice(labels, "upload_set")
selected_id = steady_selectbox("Assessment *", labels, key="upload_set")
assessment = service.get_assessment(selected_id)

if assessment is None:
    st.error("That assessment could not be found. Please pick another.", icon=":material/error:")
    st.stop()

with st.expander("View the questions in this assessment"):
    for index, question in enumerate(assessment.questions, start=1):
        st.markdown(
            f"**Q{index}. ({question.max_marks:g} marks)** {as_typed(question.question_text)}"
        )

st.divider()

# ---------------------------------------------------------------------------
# Student identifier and response
# ---------------------------------------------------------------------------
teacher = store.get_current_user()
roster = service.list_students_for_teacher(teacher.id) if teacher else []

if not roster and not store.is_demo_mode():
    # The database keeps a response only on the record of one of this teacher's
    # students. Asked for an anonymous code instead, it refused every upload.
    empty_state(
        "No students have joined your classes yet.",
        "A response is saved on a student's record. Give your class code to your "
        "students on My Class, and you can pick them here once they have joined.",
        icon=":material/group_add:",
    )
    if st.button("Open My Class", type="primary"):
        goto("My Class")
    st.stop()

id_col, mode_col = st.columns([1, 1])
with id_col:
    if roster:
        # Picking from the roster links the submission to a student account, so
        # it shows up in their own progress view as well as yours.
        # Keyed by id, not display name: two students can share a name.
        by_id = {u.id: u for u in roster}
        names = student_labels(teacher.id, roster)
        # Starts empty. With the first student already chosen, a student joining
        # the class mid-upload put the work on that first student's record.
        selected_student_id = st.selectbox(
            "Student *",
            options=list(names),
            index=None,
            format_func=names.__getitem__,
            placeholder="Choose a student",
            key="upload_student",
            help="Anonymous codes only. Picking a student links this to their progress.",
        )
        student_identifier = (
            service.student_label(by_id[selected_student_id].display_name)
            if selected_student_id
            else ""
        )
    else:
        student_identifier = st.text_input(
            "Anonymous student identifier *",
            placeholder="e.g. S-8201",
            max_chars=40,
            help="A code you can map back to a student privately. Never a real name.",
        )
        selected_student_id = None
with mode_col:
    input_mode = st.radio(
        "How is the response being provided?",
        ["Paste typed answer", "Upload a file"],
        horizontal=True,
    )

response_text = ""
uploaded_name = None
# question_id -> answer when an uploaded file was split per question. None means
# every question is graded against the whole text.
answers = None

if input_mode == "Paste typed answer":
    st.session_state.pop(EXTRACTED_KEY, None)
    response_text = st.text_area(
        "Student response *",
        height=240,
        placeholder="Paste the full typed response here, covering every question.",
    )
else:
    allowed = ", ".join(sorted(ext.lstrip(".") for ext in ALLOWED_UPLOAD_EXTENSIONS))
    st.caption(
        f"Allowed file types: {allowed}. Maximum size: "
        f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
    )
    uploaded = st.file_uploader(
        "Response file",
        type=[ext.lstrip(".") for ext in sorted(ALLOWED_UPLOAD_EXTENSIONS)],
        accept_multiple_files=False,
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
        st.markdown("**Preview of the extracted text** — edit it if the layout came out oddly.")
        response_text = st.text_area(
            "Extracted text *",
            value=stored["text"],
            height=240,
        )
        if response_text.strip():
            st.markdown("**Which answer goes to which question**")
            answers = split_answer_editor(
                response_text, assessment.questions, key_prefix=f"upload_split_{assessment.id}"
            )

st.divider()

# ---------------------------------------------------------------------------
# Confirm
# ---------------------------------------------------------------------------
grade_now = st.checkbox(
    "Grade it straight away",
    value=True,
    help="Produces AI recommendations for each question. Nothing is finalised until you "
    "review them on the Review Grading page.",
)

if st.button("Confirm submission", type="primary"):
    problems = []
    if set_is_gone:
        problems.append(
            "The assessment you had chosen has been removed. Check the one above, "
            "then confirm again."
        )
    if not student_identifier.strip():
        problems.append(
            "Choose the student this response is from."
            if roster
            else "An anonymous student identifier is required."
        )
    if not (response_text or "").strip():
        problems.append("The response text is empty - paste an answer or upload a readable file.")

    if problems:
        st.error("Please fix the following:", icon=":material/error:")
        for problem in problems:
            st.markdown(f"- {problem}")
    else:
        # A teacher upload is an attempt at the set like any other, so it takes
        # the next attempt number rather than defaulting to 1 every time.
        attempt_number = 1
        if selected_student_id:
            attempt_number = (
                len(
                    attempts_for(
                        selected_student_id,
                        assessment.id,
                        service.list_submissions(
                            assessment_id=assessment.id, student_id=selected_student_id
                        ),
                    )
                )
                + 1
            )
        already_marked = False
        try:
            submission = service.build_submission(
                assessment_id=assessment.id,
                student_identifier=student_identifier,
                submission_text=response_text,
                uploaded_filename=uploaded_name,
                student_id=selected_student_id,
                answers=answers,
                questions=assessment.questions,
                attempt_number=attempt_number,
            )
            # Confirm pressed again, while the AI is marking or later, is the same
            # response. A second copy would stay: a teacher cannot delete it. One
            # that has no marks yet is saved over, so a corrected split counts.
            whose = submission.student_id or submission.student_identifier
            for earlier in service.list_submissions(assessment_id=assessment.id):
                if (
                    earlier.submission_text != submission.submission_text
                    or (earlier.student_id or earlier.student_identifier) != whose
                    or earlier.is_self_study
                ):
                    continue
                if not service.list_grading_results(submission_id=earlier.id):
                    submission.id = earlier.id
                    submission.attempt_number = earlier.attempt_number
                    submission.submitted_at = earlier.submitted_at
                elif earlier.answers == submission.answers:
                    already_marked = True
            if not already_marked:
                service.save_new_submission(submission)
        except PydanticValidationError as exc:
            st.error("This submission could not be saved:", icon=":material/error:")
            for issue in exc.errors():
                st.markdown(f"- {issue['msg']}")
        except Exception:  # noqa: BLE001 - shown plainly, never a traceback
            st.error(
                "This submission could not be saved just now. Please try again in a "
                "minute.",
                icon=":material/error:",
            )
        else:
            graded = False
            if grade_now and not already_marked:
                try:
                    with st.spinner("Marking the response. This can take a minute..."):
                        outcomes = grade_submission_outcomes(
                            assessment.questions,
                            submission.submission_text,
                            submission.id,
                            answers=submission.answers or None,
                        )
                        service.save_grading_results([o.result for o in outcomes])
                    graded = True
                    problem = ai_problem(outcomes)
                    if problem == AI_LIMIT:
                        st.warning(
                            f"{LIMIT_MESSAGE} Check these suggestions with extra care.",
                            icon=":material/hourglass_top:",
                        )
                    elif problem:
                        st.warning(
                            "The AI marker was unavailable (busy, or over its free "
                            "daily limit), so the built-in checker made these "
                            "suggestions. Check them with extra care.",
                            icon=":material/hourglass_top:",
                        )
                except Exception:  # noqa: BLE001 - shown plainly, never a traceback
                    st.warning(
                        "The response is saved, but it could not be graded just now. "
                        "Open it in Review Grading and choose Grade this submission.",
                        icon=":material/warning:",
                    )
            if already_marked:
                st.info(
                    f"This response from **{submission.student_identifier}** is already "
                    "saved and marked, so it was not added again.",
                    icon=":material/info:",
                )
            elif graded:
                st.success(
                    f"Submission from **{submission.student_identifier}** saved and graded. "
                    "The suggestions are waiting for your review.",
                    icon=":material/check_circle:",
                )
            else:
                st.success(
                    f"Submission from **{submission.student_identifier}** saved.",
                    icon=":material/check_circle:",
                )

            st.session_state.pop(EXTRACTED_KEY, None)
            st.session_state[JUST_SAVED_KEY] = True

# Outside the confirm branch - clicking this is a new run in which the confirm
# button is no longer pressed, so it must still be drawn then.
if st.session_state.get(JUST_SAVED_KEY):
    if st.button("Go to Review Grading"):
        st.session_state.pop(JUST_SAVED_KEY, None)
        goto("Review Grading")

# ---------------------------------------------------------------------------
# Existing submissions for this assessment
# ---------------------------------------------------------------------------
st.divider()
st.header(f"Responses recorded for '{assessment.title}'")

existing = service.list_submissions(assessment.id)
if not existing:
    empty_state("No responses recorded for this assessment yet.")
else:
    from components.status_badges import submission_status_label

    st.dataframe(
        [
            {
                "Student": s.student_identifier,
                "Source": s.uploaded_filename or "Typed / pasted",
                "Status": submission_status_label(s.status),
                "Submitted": local_time(s.submitted_at).strftime("%d %b %Y, %H:%M"),
            }
            for s in sorted(existing, key=lambda s: s.submitted_at, reverse=True)
        ],
        hide_index=True,
        width="stretch",
    )

privacy_notice()
