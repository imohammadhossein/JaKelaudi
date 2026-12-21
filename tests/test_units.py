"""Answers the light helper model really gave, or could give."""
import asyncio
import os
import tempfile

import pytest

os.environ.setdefault("JAK_DATA", tempfile.mkdtemp())
os.environ.setdefault("JAK_WORKSPACES", tempfile.mkdtemp())
from server import helper  # noqa: E402
from server.helper import read_choice, untranslated  # noqa: E402

KNOWN = dict.fromkeys(("haiku", "sonnet", "opus", "fable"))


def test_read_choice():
    for said, model, why in (
        ("ordinary feature in a few files | sonnet", "sonnet", "ordinary feature in a few files"),
        ("That needs the strong model, not fable.\n\nReason: large migration | **Opus**", "opus", "large migration"),
        ("Question about the code, read-only: haiku", "haiku", "Question about the code, read-only"),
        ("It is hard.\n\nopus", "opus", ""),
        ("Trivial new file: haiku is enough.", "haiku", "Trivial new file: haiku is enough."),
        ("unclear bug | opus (strong)", "opus", "unclear bug"),
    ):
        assert read_choice(said, KNOWN) == {"model": model, "why": why}
    for said in ("", "I would say the big one", "Either sonnet or opus would do."):
        assert read_choice(said, KNOWN) is None


REPLY = "Done. I added a **Log out** button to the header in `src/Header.tsx`. Run `npm test` to check it."


def test_untranslated():
    # Haiku on OpenRouter really did this: the reply came back as it was, once with a lowercase first word.
    assert untranslated(REPLY, REPLY) and untranslated(REPLY, "done." + REPLY[5:])
    for out in ("من یک دکمه **خروج** به هدر در `src/Header.tsx` اضافه کردم. برای بررسی، `npm test` را اجرا کنید.",
                "Fertig. Ich habe einen **Log out**-Button zum Header in `src/Header.tsx` hinzugefügt. Starte `npm test`, um es zu prüfen.",
                "`src/Header.tsx`", "Done."):
        assert not untranslated(REPLY, out), out


def test_translate_asks_again(monkeypatch):
    answers = []

    async def helper_said(*_):
        yield answers.pop(0)
    monkeypatch.setattr(helper, "ask", helper_said)
    answers[:] = [REPLY, "من یک دکمه **خروج** به هدر اضافه کردم."]
    assert asyncio.run(helper.translate(REPLY, "Persian", 1, None, "t")).startswith("من") and not answers
    answers[:] = [REPLY, REPLY]
    with pytest.raises(helper.HelperError, match="in English instead of Persian"):
        asyncio.run(helper.translate(REPLY, "Persian", 1, None, "t"))
