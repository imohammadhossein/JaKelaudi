"""Attachments. Images go to Claude as pictures; every file is also saved where Claude's tools can read it.

Files are temporary: they are written to a private folder under /tmp and deleted a day after they were uploaded (sent
or not), when their session is deleted, and when the service restarts. Messages keep their names."""
import base64
import io
import re
import shutil
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image, ImageOps

from . import db
from .config import FILES, FILES_KEEP

ROOT = FILES
WAITING = ROOT / "new"         # uploaded, not sent yet
MAX_FILE = 25 * 1024 * 1024
MAX_INLINE = 3_500_000         # Claude takes 5 MB per picture after encoding
MAX_SIDE = 2000                # pixels; more is refused in longer conversations
Image.MAX_IMAGE_PIXELS = 60_000_000
MAX_PER_MESSAGE = 10
MAGIC = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg", b"GIF87a": "image/gif", b"GIF89a": "image/gif"}
OFFICE = {".docx": (r"word/document\.xml", "p", "t"), ".pptx": (r"ppt/slides/slide(\d+)\.xml", "p", "t")}


def image_type(data):
    """By content, never by the name or type the browser claims."""
    for start, mime in MAGIC.items():
        if data.startswith(start):
            return mime
    return "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


def safe_name(name):
    name = unicodedata.normalize("NFC", str(name)).replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*`$\'').strip(" .")
    stem, dot, ext = name.rpartition(".")
    return (f"{stem[:80]}.{ext[:10]}" if dot and stem else name[:80]) or "file"


def private(path):
    """Make a folder that only this service's user can open."""
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    ROOT.chmod(0o700)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def folder(session_id):
    return private(ROOT / session_id)


def public(row):
    return {"id": row["id"], "name": row["name"], "kind": row["kind"], "size": row["size"]}


class TooLarge(Exception):
    pass


async def receive(user_id, name, chunks):
    """Write an upload to its temporary file as it arrives, so a large file is never held in memory."""
    fid, name = uuid.uuid4().hex, safe_name(name)
    path = private(WAITING / fid) / name
    size = 0
    try:
        with path.open("wb") as out:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_FILE:
                    raise TooLarge
                out.write(chunk)
        if not size:
            raise ValueError("empty")
    except BaseException:
        shutil.rmtree(path.parent, ignore_errors=True)
        raise
    with path.open("rb") as f:
        mime = image_type(f.read(16))
    db.run("INSERT INTO files(id,user_id,name,kind,mime,size,path,created) VALUES(?,?,?,?,?,?,?,?)", fid, user_id, name,
           "image" if mime else "file", mime or "application/octet-stream", size, str(path), time.time())
    return public(db.one("SELECT * FROM files WHERE id=?", fid))


def get(user_id, fid):
    row = db.one("SELECT * FROM files WHERE id=? AND user_id=?", str(fid), user_id)
    return row if row and Path(row["path"]).is_file() else None


def discard(row):
    """Delete one file, the text copied out of it, and its row."""
    path = Path(row["path"])
    for p in (path, path.with_name(path.name + ".txt")):
        p.unlink(missing_ok=True)
    if row["session_id"] is None:
        shutil.rmtree(path.parent, ignore_errors=True)
    db.run("DELETE FROM files WHERE id=?", row["id"])


def attach(session_id, rows):
    """Move files that are being sent into the session's own folder."""
    home = folder(session_id)
    for row in rows:
        old, target = Path(row["path"]), home / row["name"]
        n = 2
        while target.exists():
            target = home / f"{Path(row['name']).stem}-{n}{Path(row['name']).suffix}"
            n += 1
        old.rename(target)
        old.parent.rmdir()
        db.run("UPDATE files SET session_id=?, path=? WHERE id=?", session_id, str(target), row["id"])


def office_text(path):
    """The plain text of a Word or PowerPoint file, which Claude's file reader can't open itself."""
    pattern, para, run = OFFICE[path.suffix.lower()]
    with zipfile.ZipFile(path) as z:
        parts = [(int((m.groups() or ("0",))[0]), i) for i in z.infolist() if (m := re.fullmatch(pattern, i.filename))]
        if sum(i.file_size for _, i in parts) > 50 * 1024 * 1024:
            raise ValueError("too large")
        out = []
        for number, info in sorted(parts, key=lambda p: p[0]):
            if number:
                out.append(f"--- Slide {number} ---")
            for p in ElementTree.fromstring(z.read(info)).iter():
                if p.tag.endswith("}" + para):
                    out.append("".join("\t" if t.tag.endswith("}tab") else t.text or "" for t in p.iter() if t.tag.endswith(("}" + run, "}tab"))))
        return "\n".join(out)


def picture(path, mime):
    """(type, bytes) ready for Claude, shrunk if needed, or None if it isn't a readable picture."""
    try:
        with Image.open(path) as img:
            img.load()
            if max(img.size) <= MAX_SIDE and path.stat().st_size <= MAX_INLINE:
                return mime, path.read_bytes()
            img = ImageOps.exif_transpose(img)
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            if img.mode in ("RGBA", "LA", "P"):
                img.convert("RGBA").save(out, "PNG")
                if out.tell() <= MAX_INLINE:
                    return "image/png", out.getvalue()
                out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=88)
            return "image/jpeg", out.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def rows_of(ids):
    return [r for r in (db.one("SELECT * FROM files WHERE id=?", i) for i in ids) if r and Path(r["path"]).is_file()]


def content(text, rows):
    """What Claude receives for a message with attachments: pictures first, then the text and where the files are."""
    blocks, lines = [], []
    for r in rows:
        path, note = Path(r["path"]), ""
        if r["kind"] == "image":
            if shown := picture(path, r["mime"]):
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": shown[0],
                                                            "data": base64.b64encode(shown[1]).decode()}})
                note = " (shown above)"
        elif path.suffix.lower() in OFFICE:
            copy = path.with_name(path.name + ".txt")
            try:
                copy.write_text(office_text(path), encoding="utf-8")
                note = f" (its text: {copy})"
            except (zipfile.BadZipFile, ElementTree.ParseError, ValueError, OSError, KeyError, RuntimeError):
                pass
        lines.append(f"- {path}{note}")
    if not lines:
        return text
    blocks.append({"type": "text", "text": f"{text}\n\nAttached files:\n".lstrip() + "\n".join(lines)})
    return blocks


def forget_session(session_id):
    shutil.rmtree(ROOT / session_id, ignore_errors=True)
    db.run("DELETE FROM files WHERE session_id=?", session_id)


def sweep():
    """Delete files that were kept long enough, and forget files that are gone (the service's /tmp is emptied when it
    restarts). Returns how many were removed."""
    gone = 0
    for row in db.all("SELECT * FROM files"):
        if row["created"] < time.time() - FILES_KEEP or not Path(row["path"]).is_file():
            try:
                discard(row)
            except OSError:
                db.run("DELETE FROM files WHERE id=?", row["id"])
            gone += 1
    if ROOT.is_dir():  # folders left by sessions that are gone
        live = {r["id"] for r in db.all("SELECT id FROM sessions")}
        for d in ROOT.iterdir():
            if d.is_dir() and d.name != WAITING.name and d.name not in live:
                shutil.rmtree(d, ignore_errors=True)
    return gone
