"""A .txt saved as 'Unicode' (UTF-16) or with a UTF-8 BOM is read correctly,
and text with NUL characters is refused with a plain message (BUG-Aryaman-05,
bug hunt 10 Dec 2026). Before, UTF-16 came out as 'Q\\x00u\\x00e...' and was
reported as extracted."""

from __future__ import annotations

import codecs

from services import document_service

TEXT = "Question 1: solve 2x + 3 = 7, so x = 2."


def test_utf16_with_bom_is_decoded() -> None:
    for payload in (TEXT.encode("utf-16"), codecs.BOM_UTF16_BE + TEXT.encode("utf-16-be")):
        result = document_service.extract_text("answer.txt", payload)
        assert result.success
        assert result.text == TEXT


def test_utf8_bom_is_dropped() -> None:
    result = document_service.extract_text("answer.txt", codecs.BOM_UTF8 + TEXT.encode("utf-8"))
    assert result.success
    assert result.text == TEXT


def test_text_with_nul_characters_is_refused() -> None:
    result = document_service.extract_text("answer.txt", TEXT.encode("utf-16-le"))
    assert not result.success
    assert "UTF-8" in result.message
    assert "\x00" not in (result.text or "")


def test_plain_utf8_and_latin1_still_work() -> None:
    assert document_service.extract_text("a.txt", TEXT.encode("utf-8")).text == TEXT
    assert document_service.extract_text("a.txt", ("Caf\xe9 " + TEXT).encode("latin-1")).text == "Caf\xe9 " + TEXT
