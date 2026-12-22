"""The "Download results" block shared by Review Grading and Class Analytics.

One renderer so both pages state the same exclusion rule in the same words;
what goes into the files is decided in services/report_service.py.
"""

from __future__ import annotations

from typing import Dict, Sequence

import streamlit as st

from components.layout import distinct_labels, local_time, student_labels
from models import Assessment, GradingResult, Submission
from services import assessment_service as service
from services import report_service as reports
from services import state as store


def _names(
    assessments: Sequence[Assessment], submissions: Sequence[Submission]
) -> Dict[str, str]:
    """What the files call each set and student, all different, by id."""
    names = distinct_labels(
        {a.id: a.title for a in assessments},
        {a.id: f"set {local_time(a.created_at):%d %b}" for a in assessments},
    )
    students = {s.student_id: s.student_identifier for s in submissions if s.student_id}
    viewer = store.get_current_user()
    if viewer and len(set(students.values())) < len(students):
        roster = service.list_students_for_teacher(viewer.id)
        names |= {**distinct_labels(students), **student_labels(viewer.id, roster)}
    return names


def report_downloads(
    results: Sequence[GradingResult],
    assessments: Sequence[Assessment],
    submissions: Sequence[Submission],
    key_prefix: str,
) -> None:
    """CSV and PDF buttons for the teacher-settled results the caller can see."""
    st.header("Download results")
    report = reports.build_report(
        results, assessments, submissions, _names(assessments, submissions)
    )
    st.caption(
        f"{reports.OFFICIAL_NOTE} Currently excluded: {report.awaiting_excluded} "
        f"awaiting review, {report.flagged_excluded} flagged."
    )
    if report.is_empty:
        st.info(
            "No approved or edited results yet, so there is nothing to download.",
            icon=":material/info:",
        )
        return

    csv_col, pdf_col = st.columns(2)
    csv_col.download_button(
        "Download CSV",
        data=reports.to_csv(report),
        file_name="camp_prep_ai_results.csv",
        mime="text/csv",
        icon=":material/table_view:",
        width="stretch",
        key=f"{key_prefix}_report_csv",
    )
    pdf = reports.to_pdf(report)
    if pdf is None:
        pdf_col.caption("PDF export needs PyMuPDF installed.")
        return
    pdf_col.download_button(
        "Download PDF",
        data=pdf,
        file_name="camp_prep_ai_results.pdf",
        mime="application/pdf",
        icon=":material/picture_as_pdf:",
        width="stretch",
        key=f"{key_prefix}_report_pdf",
    )
