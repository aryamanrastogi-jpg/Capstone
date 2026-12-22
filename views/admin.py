"""Admin - teacher accounts, teacher invite codes and teachers.

Opened with the ADMIN_PASSKEY secret, not with an account: nobody has to be
signed in, and the page is reached at /admin or from the link on the sign-in
form. See services/admin_service.py for how the passkey and the service-role
key are handled, and db/migrations/011_admin_passkey.sql for the functions it
calls, which only the service role can run.

ADDING A TEACHER
  The admin types the teacher's name, email, a temporary password and,
  optionally, their school; the account is created through Supabase Auth's
  admin API and made a teacher in the same step
  (db/migrations/012_admin_create_teacher.sql). The school goes in the same
  metadata as the name, lands on the profile (migration 013) and puts the
  school on the public Schools page. The teacher then signs
  in on the normal Sign In page and is asked to choose their own password
  before anything else (services/auth_service.must_change_password), so the
  admin's password stops working. The email is sent to Supabase and never shown
  back on this page.

WHAT IS SHOWN
  Teachers appear by display name and profile id, never by email: the Profile
  page promises your own email is the only one anywhere in the app. A new invite
  code is shown once, straight after it is made, because only its hash is kept.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import pandas as pd
import streamlit as st

from components.layout import distinct_labels, page_header
from services import admin_service

page_header(
    "Admin",
    "Add teacher accounts, create teacher invite codes, see who is a teacher, "
    "and remove teacher access.",
)

FLASH = "_admin_flash"
NEW_CODE = "_admin_new_code"

problem = admin_service.setup_problem()
if problem:
    # Whoever deploys the app needs to know what is missing; every visitor does
    # not (BUG-016). The detail names a secret, so it goes to the server log and
    # the page says only that admin is not available.
    logging.getLogger(__name__).warning("Admin page is off: %s", problem)
    st.error("Admin is not available.", icon=":material/lock:")
    st.stop()

if not admin_service.is_unlocked():
    wait = admin_service.locked_for()
    if wait:
        st.warning(
            f"Too many wrong passkeys. Try again in {wait} seconds.",
            icon=":material/lock_clock:",
        )
    with st.form("admin_unlock"):
        passkey = st.text_input(
            "Admin passkey",
            type="password",
            autocomplete="off",
            help="The ADMIN_PASSKEY secret set for this app.",
        )
        if st.form_submit_button("Unlock", type="primary"):
            outcome = admin_service.unlock(passkey)
            if outcome.ok:
                st.rerun()
            st.error(outcome.message, icon=":material/error:")
    st.stop()

flash = st.session_state.pop(FLASH, None)
if flash:
    ok, message = flash
    if ok:
        st.success(message, icon=":material/check_circle:")
    else:
        st.error(message, icon=":material/error:")

if st.button("Lock admin", icon=":material/lock:"):
    admin_service.lock()
    st.rerun()


def _done(outcome: admin_service.AdminOutcome) -> None:
    st.session_state[FLASH] = (outcome.ok, outcome.message)
    st.rerun()


TEACHER_KEYS = (
    "admin_teacher_name",
    "admin_teacher_email",
    "admin_teacher_password",
    "admin_teacher_school",
)


def _create_teacher() -> None:
    """Form callback: runs before the page redraws, so it can clear the boxes.

    A mistake (a short password, a taken email) must not cost the admin the name
    and email they typed, so the boxes are emptied only once the account exists
    (BUG-011). The message waits in FLASH, which the top of the page shows.
    """
    name, email, password, school = (st.session_state.get(key, "") for key in TEACHER_KEYS)
    outcome = admin_service.create_teacher(name, email, password, school)
    st.session_state[FLASH] = (outcome.ok, outcome.message)
    if outcome.ok:
        for key in TEACHER_KEYS:
            st.session_state[key] = ""
        # The new teacher's school belongs on the Schools page straight away.
        from services import school_service

        school_service.clear_cache()


def _when(value: Optional[datetime]) -> str:
    if value is None:
        return ""
    return value.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")


# --------------------------------------------------------------------------
# Add a teacher
# --------------------------------------------------------------------------
st.markdown("## Add a teacher")
st.caption(
    "Creates a teacher account straight away. Send the teacher their email and "
    "a temporary password privately; they sign in on the Sign In page and "
    "choose their own password."
)
with st.form("admin_create_teacher"):
    st.text_input(
        "Teacher's name",
        key=TEACHER_KEYS[0],
        placeholder="e.g. Ms Rao",
        max_chars=admin_service.MAX_NAME_CHARS,
    )
    st.text_input(
        "Teacher's email", key=TEACHER_KEYS[1], placeholder="name@school.org"
    )
    st.text_input(
        "School",
        key=TEACHER_KEYS[3],
        placeholder="e.g. Greenfield School",
        max_chars=admin_service.SCHOOL_MAX_CHARS,
        help="Optional. Shown on the public Schools page, and to their students.",
    )
    st.text_input(
        "Temporary password",
        key=TEACHER_KEYS[2],
        type="password",
        autocomplete="new-password",
        help="At least 8 characters, with a letter and a number.",
    )
    st.form_submit_button(
        "Create teacher account", type="primary", on_click=_create_teacher
    )

st.divider()

# --------------------------------------------------------------------------
# Create an invite code
# --------------------------------------------------------------------------
st.markdown("## Or create a teacher invite code")
st.caption("For someone who already has an account: they enter the code on their Profile page.")

new_code = st.session_state.pop(NEW_CODE, None)
if new_code:
    st.success(
        "Send this code to the teacher privately. It is shown only now: once you "
        "leave or refresh this page it cannot be shown again. They sign up, then "
        "enter it on their Profile page.",
        icon=":material/key:",
    )
    st.code(new_code, language=None)

with st.form("admin_create_invite", clear_on_submit=True):
    note = st.text_input(
        "Who is it for?",
        placeholder="e.g. Ms Rao, maths",
        max_chars=admin_service.MAX_NOTE_CHARS,
        help="Only admins see this note. It helps you tell codes apart.",
    )
    uses_col, days_col = st.columns(2)
    with uses_col:
        max_uses = st.number_input(
            "Number of uses",
            min_value=1,
            max_value=admin_service.MAX_USES,
            value=1,
            step=1,
            help="1 for one teacher. More for a whole department.",
        )
    with days_col:
        valid_days = st.number_input(
            "Days valid",
            min_value=1,
            max_value=admin_service.MAX_VALID_DAYS,
            value=7,
            step=1,
        )
    if st.form_submit_button("Create code", type="primary"):
        outcome = admin_service.create_teacher_invite(note, int(max_uses), int(valid_days))
        if outcome.ok and outcome.code:
            st.session_state[NEW_CODE] = outcome.code
            st.rerun()
        _done(outcome)

# --------------------------------------------------------------------------
# Existing codes
# --------------------------------------------------------------------------
st.divider()
st.markdown("## Invite codes")

invites, invite_error = admin_service.list_teacher_invites()
if invite_error:
    st.error(invite_error, icon=":material/error:")
elif not invites:
    st.info("No invite codes yet. Create one above.", icon=":material/info:")
else:
    now = datetime.now(timezone.utc)
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "For": invite.note or "(no note)",
                    "Status": invite.status(now),
                    "Used": f"{invite.use_count} of {invite.max_uses}",
                    "Expires": _when(invite.expires_at),
                    "Last used by": invite.last_used_by or "",
                    "Created": _when(invite.created_at),
                }
                for invite in invites
            ]
        ),
        hide_index=True,
        width="stretch",
    )

    active = [invite for invite in invites if invite.status(now) == "Active"]
    # Both pickers on this page start empty. With the first entry already chosen,
    # a change to the list meanwhile (a code used, a teacher joining) made the
    # button act on that first entry instead of the one picked.
    if active:
        codes = distinct_labels(
            {
                i.id: f"{i.note or '(no note)'}, expires {_when(i.expires_at)}"
                for i in active
            },
            {i.id: f"created {_when(i.created_at)}" for i in active},
        )
        with st.form("admin_cancel_invite"):
            chosen = st.selectbox(
                "Cancel an active code",
                list(codes),
                index=None,
                format_func=codes.__getitem__,
                placeholder="Choose a code",
                key="admin_cancel_code",
            )
            if st.form_submit_button("Cancel code"):
                if chosen is None:
                    st.error("Choose a code first.", icon=":material/error:")
                else:
                    _done(admin_service.cancel_teacher_invite(chosen))

# --------------------------------------------------------------------------
# Teachers
# --------------------------------------------------------------------------
st.divider()
st.markdown("## Teachers")

teachers, teacher_error = admin_service.list_teachers()
if teacher_error:
    st.error(teacher_error, icon=":material/error:")
elif not teachers:
    st.info("No teachers yet. Add one above, or they appear here once they redeem a code.", icon=":material/info:")
else:
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Name": teacher.display_name,
                    "School": teacher.school or "",
                    "Profile id": teacher.profile_id,
                    "Students": teacher.student_count,
                }
                for teacher in teachers
            ]
        ),
        hide_index=True,
        width="stretch",
    )

    with st.expander("Remove teacher access", icon=":material/person_remove:"):
        st.caption(
            "The account becomes a student account. Their assessments and the "
            "work handed in against them stay."
        )
        with st.form("admin_demote_teacher"):
            target = st.selectbox(
                "Teacher",
                teachers,
                index=None,
                format_func=lambda t: f"{t.display_name} ({t.profile_id})",
                placeholder="Choose a teacher",
                key="admin_demote_who",
            )
            release = st.checkbox(
                "Also take their students off their class",
                value=True,
                help="Otherwise their students stay linked to an account "
                "that is no longer a teacher.",
            )
            confirm = st.text_input('Type "REMOVE" to confirm')
            if st.form_submit_button("Remove teacher access"):
                if target is None:
                    st.error("Choose a teacher first.", icon=":material/error:")
                elif confirm.strip() != "REMOVE":
                    st.error('Type "REMOVE" to confirm.', icon=":material/error:")
                else:
                    _done(admin_service.demote_teacher(target.profile_id, release))
