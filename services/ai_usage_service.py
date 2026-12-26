"""A daily limit on AI calls per account, counted in the database.

`ai_grading_service.get_grading_model` is the only place the app gets a model
from, and it returns the model wrapped in `MeteredModel`. So grading, hints,
practice questions and question import are all counted, and so is anything
added later.

  * **Booked first.** `book_ai_call()` (db/migrations/016_ai_daily_limits.sql)
    counts the call for the signed-in account, then the call is made. If the
    count cannot be reached, the call is not made.
  * **The numbers** live in the table `ai_daily_limits`, not here.
  * **Once per request.** Streamlit can run one click twice. The same request
    from the same account is answered from memory for ten minutes, and a second
    run waits for the first, so one grading is one call and counts once.
  * **A busy AI does not eat the day.** A failed call stays counted (it may
    have cost something), so the same request is not sent again for a minute
    (five minutes after a second failure), and after ten failures in a row the
    account's calls rest for a minute.

Callers fall back to their built-in version on any exception, so work is saved
and marked whatever happens here.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple

REPLY_SECONDS = 600
RETRY_SECONDS = 60  # before a failed or unusable request is sent again
RETRY_AGAIN_SECONDS = 300  # ...when it had already failed before
MAX_FAILURES = 10  # in a row; a few slow answers must not stop a whole paper
_REPLY_LIMIT = 512
# After a refusal the database is not asked again for a while: a page can ask
# for many hints or marks in one go, on every click.
LIMIT_PAUSE_SECONDS = 300
UNAVAILABLE_PAUSE_SECONDS = 30

LIMIT_MESSAGE = (
    "You have used all of today's AI help. Your work is still saved, and the "
    "built-in marker, hints and questions take over until the AI is back tomorrow."
)
# For a topic nothing but the AI can write questions for.
LIMIT_TOPIC_MESSAGE = (
    "There are no built-in questions for {topic}. Pick a different topic, or "
    "come back tomorrow."
)


class AILimitReached(RuntimeError):
    """This account has used its AI calls for today."""


class AICountUnavailable(RuntimeError):
    """The call could not be counted, so it must not be made."""


class AIResting(RuntimeError):
    """The AI has just failed; it is not asked again for a minute."""


class _Reply:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.text: Optional[str] = None
        self.retry_at = 0.0  # when this may be sent (again)
        self.failed = False


_LOCK = threading.Lock()
_REPLIES: "OrderedDict[str, _Reply]" = OrderedDict()
_PAUSED: Dict[str, Tuple[float, type]] = {}  # account -> (until, reason)
_FAILURES: Dict[str, int] = {}  # account -> failed calls in a row


def _account() -> Tuple[Any, str]:
    """This session's database client and the id of who is signed in."""
    from services.auth_service import authenticated_client

    try:
        client = authenticated_client()
        user_id = str(client.auth.get_session().user.id or "")
    except Exception:
        user_id = ""
    if not user_id:
        raise AICountUnavailable("Nobody is signed in.")
    return client, user_id


def _pause_reason(account: str) -> Optional[type]:
    with _LOCK:
        until, reason = _PAUSED.get(account, (0.0, None))
        if time.monotonic() < until:
            return reason
        _PAUSED.pop(account, None)
        return None


def _refuse(account: str, reason: type, seconds: float) -> None:
    with _LOCK:
        _PAUSED[account] = (time.monotonic() + seconds, reason)
    raise reason()


def _note_result(account: str, failed: bool) -> None:
    with _LOCK:
        _FAILURES[account] = _FAILURES.get(account, 0) + 1 if failed else 0
        if _FAILURES[account] >= MAX_FAILURES:
            _FAILURES[account] = 0
            _PAUSED[account] = (time.monotonic() + RETRY_SECONDS, AIResting)


def _book(client: Any, account: str) -> None:
    """Count one call, or raise. Only a clear yes from the database is a yes."""
    paused = _pause_reason(account)
    if paused is not None:
        raise paused()
    try:
        answer = client.rpc("book_ai_call", {}).execute().data
        allowed = answer["allowed"]
    except Exception:  # offline, or migration 016 has not been run
        allowed = None
    if allowed is True:
        return
    if allowed is False:
        _refuse(account, AILimitReached, LIMIT_PAUSE_SECONDS)
    _refuse(account, AICountUnavailable, UNAVAILABLE_PAUSE_SECONDS)


def _reply_slot(*parts: str) -> _Reply:
    key = hashlib.sha256("\0".join(parts).encode()).hexdigest()
    with _LOCK:
        slot = _REPLIES.setdefault(key, _Reply())
        _REPLIES.move_to_end(key)
        while len(_REPLIES) > _REPLY_LIMIT:
            _REPLIES.popitem(last=False)
        return slot


class MeteredModel:
    """A `GradingModel` whose every call is booked first."""

    def __init__(self, wrapped: Any) -> None:
        self.wrapped = wrapped
        self.name = getattr(wrapped, "name", type(wrapped).__name__)

    def complete(self, system: str, user: str) -> str:
        client, account = _account()
        slot = _reply_slot(account, self.name, system, user)
        with slot.lock:
            if time.monotonic() < slot.retry_at:
                if slot.text is None:
                    raise AIResting()
                return slot.text
            _book(client, account)
            try:
                slot.text = self.wrapped.complete(system, user)
            except Exception:
                wait = RETRY_AGAIN_SECONDS if slot.failed else RETRY_SECONDS
                slot.text, slot.failed, slot.retry_at = None, True, time.monotonic() + wait
                _note_result(account, failed=True)
                raise
            slot.failed, slot.retry_at = False, time.monotonic() + REPLY_SECONDS
            _note_result(account, failed=False)
            return slot.text

    def unusable(self, system: str, user: str) -> None:
        """The reply made no sense: allow another try in a minute, not in ten."""
        _, account = _account()
        slot = _reply_slot(account, self.name, system, user)
        slot.retry_at = min(slot.retry_at, time.monotonic() + RETRY_SECONDS)


def reply_was_unusable(model: Any, system: str, user: str) -> None:
    if isinstance(model, MeteredModel):
        try:
            model.unusable(system, user)
        except AICountUnavailable:  # signed out meanwhile: nothing to allow
            pass


def limit_reached() -> bool:
    """Was this account just refused because its calls for today are used up?"""
    try:
        _, account = _account()
    except AICountUnavailable:
        return False
    return _pause_reason(account) is AILimitReached


def clear_memory() -> None:
    """Test hook: forget kept replies and refusals."""
    with _LOCK:
        _REPLIES.clear()
        _PAUSED.clear()
        _FAILURES.clear()


__all__ = [
    "AICountUnavailable",
    "AILimitReached",
    "AIResting",
    "LIMIT_MESSAGE",
    "LIMIT_TOPIC_MESSAGE",
    "MeteredModel",
    "clear_memory",
    "limit_reached",
    "reply_was_unusable",
]
