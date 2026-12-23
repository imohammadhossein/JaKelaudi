"""Answers the light helper model really gave, or could give."""
import asyncio
import os
import tempfile
import time
from pathlib import Path

import pytest

from server import helper, tools
from server.helper import read_choice, read_verdict, untranslated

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


def test_read_verdict():
    # The last ALLOW or DENY line decides; anything else is a refusal.
    assert read_verdict("ALLOW: runs the project's tests") == {"ok": True, "why": "runs the project's tests"}
    assert read_verdict("Reading only.\n\n**DENY** - deletes the build folder, which was not asked for") == {
        "ok": False, "why": "deletes the build folder, which was not asked for"}
    assert read_verdict("ALLOW: looks fine\nOn second thought:\nDENY: pushes to the remote")["ok"] is False
    assert read_verdict("allow")["ok"] is True
    for said in ("", "I think this is fine.", "ALLOWED to read", "It is not clear. ALLOW or DENY?"):
        assert read_verdict(said) == {"ok": False, "why": "The reviewer's answer could not be read."}, said
    assert len(read_verdict("DENY: " + "very long reason " * 30)["why"]) <= 160


def test_attachments_are_temporary(monkeypatch):
    # Files are deleted once kept long enough, sent or not; files already gone (a restart empties /tmp) are forgotten.
    from server import db, files

    async def chunks(*parts):
        for p in parts:
            yield p

    db.run("INSERT OR IGNORE INTO users(id,name,role,created) VALUES(1,'kim','member',0)")

    async def upload(name):
        return await files.receive(1, name, chunks(b"hel", b"lo"))
    fresh, old, lost = (asyncio.run(upload(n)) for n in ("fresh.txt", "old.txt", "lost.txt"))
    rows = {f["name"]: db.one("SELECT * FROM files WHERE id=?", f["id"]) for f in (fresh, old, lost)}
    assert Path(rows["fresh.txt"]["path"]).read_bytes() == b"hello" and Path(rows["fresh.txt"]["path"]).is_relative_to(files.ROOT)
    assert oct(files.ROOT.stat().st_mode & 0o777) == "0o700"
    db.run("UPDATE files SET created=? WHERE id=?", time.time() - files.FILES_KEEP - 1, old["id"])
    Path(rows["lost.txt"]["path"]).unlink()
    stray = files.ROOT / "deleted-session"
    stray.mkdir()
    assert files.sweep() == 2
    assert files.get(1, fresh["id"]) and not files.get(1, old["id"]) and not db.one("SELECT 1 FROM files WHERE id=?", lost["id"])
    assert not Path(rows["old.txt"]["path"]).parent.exists() and not stray.exists()
    # Too large: nothing is kept.
    monkeypatch.setattr(files, "MAX_FILE", 4)
    with pytest.raises(files.TooLarge):
        asyncio.run(upload("big.txt"))
    assert {p.name for p in files.WAITING.iterdir()} == {Path(rows["fresh.txt"]["path"]).parent.name}


def test_tools_offered_and_refused():
    assert "Bash" in tools.names("code") and "Bash" not in tools.names("code", ["commands"]) and "Bash" not in tools.names("chat")
    assert tools.refused("Bash", "code") is None and "switched off" in tools.refused("Bash", "code", ["commands"])
    assert "switched off" in tools.refused("Agent", "code", ["agents"])  # another name for the same tool
    for name in ("Monitor", "CronCreate", "SendMessage", "Workflow", "EnterWorktree", ""):
        assert "isn't available" in tools.refused(name, "code"), name
    assert tools.refused("Write", "chat") and tools.refused("mcp__docs__search", "code") is None
    assert tools.clean("code", ["files", "search", "nope"]) == ["search"]


def test_commands_shown_and_hidden():
    listed = [{"name": "compact", "builtin": True}, {"name": "config", "builtin": True, "aliases": ["settings"]},
              {"name": "ship", "description": "Our own"}, {"name": "deploy:web"}]
    assert [c["name"] for c in tools.commands("code", listed)] == ["compact", "ship", "deploy:web"]
    assert tools.hidden("code", listed) == {"config", "settings"} and "compact" in tools.hidden("chat", listed)
    assert [c["name"] for c in tools.commands("remote")] == ["compact", "context"] and tools.commands("chat") == []
