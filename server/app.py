"""HTTP and WebSocket routes."""
import asyncio
import contextlib
import logging
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import auth, db, files, guard, helper, models
from .accounts import accounts
from .config import DATA, USERS_FILE, WEB, WORKSPACES
from .hub import hub
from .meter import meter
from .runner import runner

log = logging.getLogger("jak")
COOKIE = "jak_login"


@contextlib.asynccontextmanager
async def lifespan(_):
    runner.recover()
    files.sweep()
    accounts.changed = accounts_changed
    await accounts.sync()
    if not db.one("SELECT 1 FROM users WHERE active=1"):
        log.error("No accounts yet. Define them in %s; users.example.json shows how.", USERS_FILE)
    tasks = [asyncio.create_task(c) for c in (meter.refresh(), meter.watch(), runner.sweep(), accounts.watch())]
    yield
    for t in tasks:
        t.cancel()
    await runner.shutdown()


async def accounts_changed(removed, signed_out):
    for uid in removed:
        for s in db.all("SELECT id FROM sessions WHERE user_id=?", uid):
            await runner.drop(s["id"])
    for uid in {*removed, *signed_out}:
        hub.send(uid, {"t": "signed_out"})
    meter.broadcast()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def header_guard(request: Request, call_next):
    # A page on another site cannot set this header, so it cannot act with the person's cookie.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-jak") != "1":
        return Response("Missing header", 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


# ---- accounts ----------------------------------------------------------------------------


@app.exception_handler(auth.AuthError)
async def auth_error(_, e):
    return JSONResponse({"detail": str(e)}, 400)


def me(request: Request):
    user = auth.user_of(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


def owner(user=Depends(me)):
    if user["role"] != "owner":
        raise HTTPException(403, "Only the owner can do this.")
    return user


def public(user):
    return {"user": user["name"], "name": user["display"] or user["name"], "role": user["role"]}


def signed_in(user, request, response):
    response.set_cookie(COOKIE, auth.new_login(user["id"]), max_age=auth.LOGIN_DAYS * 86400, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https")
    return public(user)


def text_field(body, key, limit=200_000):
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(400, f"{key.capitalize()} is empty.")
    if len(value) > limit:
        raise HTTPException(400, f"{key.capitalize()} is too long.")
    return value.strip()


def address(request):
    return request.client.host if request.client else ""


def person(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", name):
        raise HTTPException(400, "Enter your account name.")
    return name


@app.get("/api/me")
def get_me(request: Request):
    user = auth.user_of(request.cookies.get(COOKIE))
    return {"user": public(user) if user else None}


@app.post("/api/login/start")
def login_start(request: Request, body: dict = Body()):
    # The same answer whether or not the account exists.
    auth.throttle(address(request))
    return auth.challenge(person(text_field(body, "name", 40)), request.url.hostname)


@app.post("/api/login")
async def login(request: Request, response: Response, body: dict = Body()):
    repeat = body.get("repeat")
    try:
        user = await auth.sign_in(text_field(body, "name", 40), str(body.get("password", ""))[:1000], body.get("id"),
                                  body.get("signature"), address(request), repeat if isinstance(repeat, str) else None)
    except auth.FirstSignIn:
        return {"first": True}
    return signed_in(user, request, response)


@app.post("/api/logout")
def logout(request: Request, response: Response):
    db.run("DELETE FROM logins WHERE token=?", auth.digest(request.cookies.get(COOKIE, "")))
    response.delete_cookie(COOKIE)
    return {}


# ---- settings and limits -----------------------------------------------------------------

EDITABLE = ("helper_provider", "helper_claude_model", "openrouter_endpoint", "openrouter_key", "openrouter_model", "code_model", "chat_model")


@app.get("/api/settings")
def get_settings(_=Depends(owner)):
    out = {k: db.setting(k) for k in EDITABLE}
    key = out.pop("openrouter_key")
    out["openrouter_key_hint"] = f"…{key[-4:]}" if key else ""
    out["accounts_file"], out["accounts_error"] = str(USERS_FILE), accounts.error
    return out


@app.put("/api/settings")
def put_settings(body: dict = Body(), user=Depends(owner)):
    values = {k: str(v).strip() for k, v in body.items() if k in EDITABLE}
    if values.get("helper_provider", "claude") not in ("claude", "openrouter"):
        raise HTTPException(400, "Unknown helper.")
    if "openrouter_endpoint" in values:
        url = urlsplit(values["openrouter_endpoint"])
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if not url.hostname or not (url.scheme == "https" or (url.scheme == "http" and local)):
            raise HTTPException(400, "The endpoint must be an https:// address.")
        # A saved key belongs to the endpoint it was entered for.
        if values["openrouter_endpoint"] != db.setting("openrouter_endpoint") and not values.get("openrouter_key"):
            db.set_setting("openrouter_key", "")
    for k, v in values.items():
        db.set_setting(k, v)
    return get_settings(user)


@app.post("/api/settings/test")
async def test_settings(user=Depends(owner)):
    text = ""
    try:
        async for part in helper.standalone("Reply with one short sentence.", "Say hello.", user):
            text += part
    except helper.HelperError as e:
        raise HTTPException(502, str(e)) from e
    return {"reply": text.strip()}


@app.get("/api/settings/helper-models")
async def helper_models(_=Depends(owner)):
    """What the OpenRouter endpoint offers, cheapest first."""
    try:
        return await helper.router_models()
    except helper.HelperError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/api/limits")
async def limits(fresh: bool = False, user=Depends(me)):
    if fresh:
        await meter.refresh(max_age=5)
    return meter.view(user)


# ---- sessions ----------------------------------------------------------------------------


def mine(sid: str, user=Depends(me)):
    s = db.one("SELECT * FROM sessions WHERE id=? AND user_id=?", sid, user["id"])
    if not s:
        raise HTTPException(404, "That session no longer exists.")
    return s


def home_of(user):
    return guard.resolve(WORKSPACES / user["name"])


def folder(user, value):
    """Where a coding session works. Members stay in their own workspace folder; nobody works in the app's data,
    a sign-in or a system folder."""
    path = guard.resolve(str(value or "").strip() or "main", home_of(user))
    if path.exists() and not path.is_dir():
        raise HTTPException(400, "That path is a file, not a folder.")
    if why := guard.folder_problem(path, user["role"] == "owner", home_of(user)):
        raise HTTPException(403, why)
    return str(path)


@app.get("/api/folders")
def browse(path: str = "", user=Depends(me)):
    """The folders in one folder, for picking a coding session's folder."""
    home, boss = home_of(user), user["role"] == "owner"
    home.mkdir(parents=True, exist_ok=True)
    here = guard.resolve(path or home, home)
    if not boss and not guard.inside(here, home):
        here = home
    if guard.is_secret(here):
        raise HTTPException(403, "This folder holds the app's data or a sign-in.")
    if not here.is_dir():
        raise HTTPException(404, "That folder doesn't exist.")
    try:
        entries = sorted((e for e in os.scandir(here) if not e.name.startswith(".") and e.is_dir()), key=lambda e: e.name.lower())
    except OSError as e:
        raise HTTPException(403, "The app can't open this folder.") from e
    shown = [e.name for e in entries[:500] if not guard.is_secret(guard.resolve(e.path)) and (boss or guard.inside(guard.resolve(e.path), home))]
    up = here.parent if here != here.parent and (boss or here != home) else None
    return {"path": str(here), "home": str(home), "up": str(up) if up else None, "folders": shown,
            "more": len(entries) > 500, "problem": guard.folder_problem(here, boss, home)}


def title_from(text):
    line = " ".join(text.replace("`", "").split())
    return line if len(line) <= 60 else line[:57].rsplit(" ", 1)[0] + "…"


def known_model(value):
    if value != "auto" and not models.find(value):
        raise HTTPException(400, "That model isn't available.")
    return value


@app.get("/api/sessions")
def list_sessions(user=Depends(me)):
    rows = db.all("SELECT * FROM sessions WHERE user_id=? ORDER BY updated DESC", user["id"])
    return {"sessions": rows, "home": str(WORKSPACES / user["name"]), "code_model": db.setting("code_model"),
            "chat_model": db.setting("chat_model")}


@app.post("/api/sessions")
def create_session(body: dict = Body(), user=Depends(me)):
    kind = body.get("kind", "code")
    if kind not in ("code", "chat"):
        raise HTTPException(400, "Unknown kind of session.")
    mode = "default"  # fixed for everyone: Claude asks before it acts, and the safety rules refuse what is dangerous
    sid, now = str(uuid.uuid4()), time.time()
    # A chat has no project: it runs in a folder of its own that holds nothing but Claude's notes.
    cwd = folder(user, body.get("cwd")) if kind == "code" else str(DATA / "chats" / user["name"])
    db.run("INSERT INTO sessions(id,user_id,kind,title,cwd,model,mode,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
           sid, user["id"], kind, str(body.get("title") or "")[:120], cwd,
           known_model(body.get("model") or db.setting(kind + "_model")), mode, now, now)
    return db.one("SELECT * FROM sessions WHERE id=?", sid)


@app.get("/api/sessions/{sid}")
def get_session(s=Depends(mine)):
    live = runner.live.get(s["id"])
    return {"session": s, "messages": db.messages(s["id"]), "commands": live.commands if live else []}


@app.patch("/api/sessions/{sid}")
async def edit_session(body: dict = Body(), s=Depends(mine)):
    live = runner.live.get(s["id"])
    client = live and live.client
    try:
        if "mode" in body:
            raise HTTPException(400, "Permissions are fixed: Claude asks before it acts, and dangerous actions are always refused.")
        if "model" in body:
            # Takes effect with the next message; a running turn keeps its model.
            db.run("UPDATE sessions SET model=? WHERE id=?", known_model(body["model"]), s["id"])
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Claude did not accept the change: {e}") from e
    if "title" in body:
        db.run("UPDATE sessions SET title=? WHERE id=?", text_field(body, "title", 120), s["id"])
    if "lang" in body:
        db.run("UPDATE sessions SET lang=? WHERE id=?", reply_language(body["lang"]), s["id"])
    s = db.one("SELECT * FROM sessions WHERE id=?", s["id"])
    hub.send(s["user_id"], {"t": "session", "sid": s["id"], "session": s})
    return s


@app.delete("/api/sessions/{sid}")
async def delete_session(s=Depends(mine)):
    await runner.drop(s["id"])
    files.forget_session(s["id"])
    db.run("DELETE FROM sessions WHERE id=?", s["id"])
    hub.send(s["user_id"], {"t": "deleted", "sid": s["id"]})
    return {}


def reply_language(value):
    """Replies are shown in this language; English, or nothing, means as Claude wrote them."""
    name = helper.language_name(value if isinstance(value, str) else "")
    return "" if name.lower() in ("", "english") else name


@app.post("/api/sessions/{sid}/messages")
async def post_message(body: dict = Body(), s=Depends(mine), user=Depends(me)):
    ids = body.get("files") or []
    if not isinstance(ids, list) or len(ids) > files.MAX_PER_MESSAGE:
        raise HTTPException(400, f"Attach at most {files.MAX_PER_MESSAGE} files to one message.")
    attached = [files.get(user["id"], i) for i in dict.fromkeys(map(str, ids))]
    if not all(f and f["session_id"] is None for f in attached):
        raise HTTPException(400, "An attachment is no longer there. Remove it and add it again.")
    text = text_field(body, "text") if not attached or str(body.get("text") or "").strip() else ""
    if s["kind"] == "code" and (why := guard.folder_problem(s["cwd"], user["role"] == "owner", home_of(user))):
        raise HTTPException(403, f"This session's folder can't be used any more: {why}")
    if reason := await meter.check(user):
        raise HTTPException(429, reason)
    if not all(files.get(user["id"], f["id"]) for f in attached):
        raise HTTPException(409, "This message was already sent.")
    original = body.get("original") if isinstance(body.get("original"), str) else None
    changed = {}
    if not s["title"]:
        changed["title"] = title_from(original or text or attached[0]["name"])
    if isinstance(body.get("lang"), str):  # the message was rewritten in English: replies come back in its language
        changed["lang"] = reply_language(body["lang"])
    if changed:
        db.run(f"UPDATE sessions SET {', '.join(k + '=?' for k in changed)} WHERE id=?", *changed.values(), s["id"])
        s = db.one("SELECT * FROM sessions WHERE id=?", s["id"])
        hub.send(s["user_id"], {"t": "session", "sid": s["id"], "session": s})
    # Starting Claude takes a moment; progress arrives over the WebSocket.
    keep(asyncio.create_task(runner.get(s).send(text, attached, original[:200_000] if original else None)))
    return {}


_background = set()


def keep(task):
    _background.add(task)
    task.add_done_callback(_background.discard)


@app.post("/api/sessions/{sid}/stop")
async def stop(s=Depends(mine)):
    if s["id"] in runner.live:
        await runner.live[s["id"]].interrupt()
    return {}


@app.post("/api/sessions/{sid}/decide")
def decide(body: dict = Body(), s=Depends(mine)):
    live = runner.live.get(s["id"])
    if body.get("decision") not in ("allow", "deny"):
        raise HTTPException(400, "Unknown decision. Each action is allowed once; no permission can be saved.")
    answers = body.get("answers")
    if answers is not None and not isinstance(answers, dict):
        raise HTTPException(400, "Answers must be an object.")
    if not live or not live.decide(body.get("id"), body["decision"], answers, str(body.get("note") or "")[:5000]):
        raise HTTPException(409, "Claude is no longer waiting for this.")
    return {}


@app.post("/api/improve")
async def improve(body: dict = Body(), user=Depends(me)):
    """Stream a clearer version of what is in the message box. Nothing is sent to Claude Code."""
    sid, kind = body.get("session"), body.get("kind", "code")
    if sid is not None:
        s = db.one("SELECT kind FROM sessions WHERE id=? AND user_id=?", str(sid), user["id"])
        if not s:
            raise HTTPException(404, "That session no longer exists.")
        kind = s["kind"]
    try:
        language, parts = await helper.improve(text_field(body, "text", 50_000), user, sid, "chat" if kind == "chat" else "code")
        first = await anext(parts, "")
    except helper.HelperError as e:
        raise HTTPException(502, str(e)) from e

    async def rest():
        yield first
        async for p in parts:  # an error here cuts the connection, so the page keeps the original text
            yield p

    # The rewrite is always English; the language the person wrote in comes along, so replies can be shown in it.
    return StreamingResponse(rest(), media_type="text/plain; charset=utf-8", headers={"X-Jak-Lang": language or ""})


# ---- attachments -------------------------------------------------------------------------


@app.post("/api/files")
async def upload(request: Request, name: str, user=Depends(me)):
    """The body is the file itself."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > files.MAX_FILE:
            raise HTTPException(413, f"A file can be at most {files.MAX_FILE // 2**20} MB.")
    if not data:
        raise HTTPException(400, "That file is empty.")
    return files.save(user["id"], name, bytes(data))


def my_file(fid: str, user=Depends(me)):
    row = files.get(user["id"], fid)
    if not row:
        raise HTTPException(404, "That file is no longer there.")
    return row


@app.get("/api/files/{fid}")
def download(row=Depends(my_file)):
    return FileResponse(row["path"], media_type=row["mime"], filename=row["name"], headers={"Cache-Control": "private, max-age=86400"},
                        content_disposition_type="inline" if row["kind"] == "image" else "attachment")


@app.delete("/api/files/{fid}")
def remove_file(row=Depends(my_file)):
    if row["session_id"] is not None:
        raise HTTPException(409, "That file was already sent.")
    files.discard(row)
    return {}


# ---- live events -------------------------------------------------------------------------


@app.websocket("/ws")
async def ws(socket: WebSocket):
    user = auth.user_of(socket.cookies.get(COOKIE))
    origin = urlsplit(socket.headers.get("origin", "")).netloc
    if not user or origin != socket.headers.get("host"):
        await socket.close(4401)
        return
    await socket.accept()
    queue = hub.join(user["id"])
    queue.put_nowait({"t": "limits", "limits": meter.view(user)})

    async def push():
        while (event := await queue.get()) is not None:
            await socket.send_json(event)

    async def pull():
        while True:
            await socket.receive_text()

    tasks = [asyncio.create_task(push()), asyncio.create_task(pull())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception() and not isinstance(t.exception(), (WebSocketDisconnect, RuntimeError)):
                log.warning("websocket: %r", t.exception())
    finally:
        hub.leave(user["id"], queue)
        for t in tasks:
            t.cancel()
        with contextlib.suppress(Exception):
            await socket.close()


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB), name="web")
