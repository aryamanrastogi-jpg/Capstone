"""The note shown when an account has used its AI calls for today."""

from __future__ import annotations

import streamlit as st

from services import ai_usage_service


def ai_limit_note() -> None:
    """Say so when the built-in version just stood in for the AI. Otherwise nothing."""
    if ai_usage_service.limit_reached():
        st.info(ai_usage_service.LIMIT_MESSAGE, icon=":material/hourglass_top:")


def topic_error(exc: Exception, topic: str) -> None:
    """Why no practice questions could be made for a topic."""
    ai_limit_note()
    limited = ai_usage_service.limit_reached()
    message = ai_usage_service.LIMIT_TOPIC_MESSAGE.format(topic=topic) if limited else str(exc)
    st.error(message, icon=":material/error:")
