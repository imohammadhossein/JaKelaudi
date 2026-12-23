"""End-to-end: real server, real `claude` program, stubbed model. Run with: .venv/bin/pytest tests"""
import asyncio
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import pytest
import websockets
from PIL import Image

from tests.stub_api import pretend

ROOT = Path(__file__).parent.parent
PORT = int(os.environ.get("JAK_TEST_PORT", 8951))  # the stub model listens on the next one
URL = f"http://127.0.0.1:{PORT}"
PW = "correct horse battery"


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    home = tmp_path_factory.mktemp("jak")
    accounts(home, [person(home, "boss", 60, owner=True, name="The Boss"), person(home, "kim")])
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "PYTHONPATH": str(ROOT)}
    log = open(home / "server.log", "w")
    p = subprocess.Popen([sys.executable, "-m", "tests.demo", str(PORT), str(home)], cwd=ROOT, env=env, stdout=log, stderr=log)
    for _ in range(100):
        try:
            httpx.get(URL + "/api/me")
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield home
    p.terminate()
    p.wait(20)
    print((home / "server.log").read_text()[-3000:])


_address = iter(range(1, 250))


def client():
    """Each from its own address, because failed sign-ins are counted per address."""
    return httpx.Client(base_url=URL + "/api", headers={"x-jak": "1", "x-forwarded-for": f"198.51.100.{next(_address)}"}, timeout=30)


def keypair(home, name, *args):
    f = home / name
    if not f.exists():
        subprocess.run(["ssh-keygen", "-q", "-N", "", "-C", name, "-f", f, *(args or ("-t", "ed25519"))], check=True)
    return f


def sign(key, text, namespace="jakelaudi"):
    return subprocess.run(["ssh-keygen", "-Y", "sign", "-n", namespace, "-f", key], input=text.encode(), capture_output=True, check=True).stdout.decode()


def person(home, user, limit=20, keys=None, **kw):
    return {"user": user, "limit": limit, "ssh_keys": [keypair(home, k).with_suffix(".pub").read_text() for k in keys or [user + "_key"]], **kw}


def accounts(home, users):
    """Replace the accounts file the way an editor does."""
    text = users if isinstance(users, str) else json.dumps({"users": users})
    (home / "users.tmp").write_text(text)
    (home / "users.tmp").rename(home / "users.json")


def login(c, name, key, pw=PW, text=None, namespace="jakelaudi", **kw):
    a = c.post("/login/start", json={"name": name}).json()
    return c.post("/login", json={"name": name, "password": pw, "id": a["id"], "signature": sign(key, text or a["text"], namespace), **kw})


def first_login(c, name, key):
    assert login(c, name, key).json() == {"first": True}
    r = login(c, name, key, repeat=PW)
    assert r.status_code == 200 and "name" in r.json(), r.text
    return c


@pytest.fixture(scope="module")
def owner(home):
    return first_login(client(), "boss", keypair(home, "boss_key"))


@pytest.fixture(scope="module")
def member(home, owner):
    return first_login(client(), "kim", keypair(home, "kim_key"))


def new(c, **kw):
    r = c.post("/sessions", json={"model": "opus", **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def wait(c, sid, until, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        r = c.get(f"/sessions/{sid}").json()
        if until(r):
            return r
        time.sleep(0.1)
    r.pop("commands", None)
    raise AssertionError("timed out: " + json.dumps(r, indent=1)[-3500:])


def idle(n=1):
    """n turns finished and measured."""
    return lambda r: r["session"]["status"] == "idle" and len([m for m in r["messages"] if m["type"] == "turn" and "used" in m]) >= n


def waiting(r):
    return any(m["type"] == "ask" and m["state"] == "waiting" for m in r["messages"])


def of(r, type_):
    return [m for m in r["messages"] if m["type"] == type_]


def asked(r):
    return next(m for m in of(r, "ask") if m["state"] == "waiting")


def usage(home, **kw):
    f = home / "usage.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), **kw}))


def test_access_rules(owner, member):
    anon = client()
    assert anon.get("/sessions").status_code == 401
    assert httpx.post(URL + "/api/login", json={"name": "boss", "password": PW}).status_code == 403  # no header
    assert member.get("/settings").status_code == member.put("/settings", json={"code_model": "opus"}).status_code == 403
    # Nothing in the interface can change who may sign in or how much they may use.
    for method, path in (("GET", "/users"), ("POST", "/users"), ("PATCH", "/users/1"), ("DELETE", "/users/2"), ("POST", "/join")):
        assert owner.request(method, path, json={"cap_5h": 100}).status_code in (404, 405)
    owner.put("/settings", json={"cap_5h": 100, "accounts_file": "/tmp/x"})
    assert owner.get("/limits").json()["windows"]["five_hour"]["cap"] == 60
    assert owner.get("/me").json()["user"] == {"user": "boss", "name": "The Boss", "role": "owner"}
    assert member.post("/sessions", json={"cwd": "/etc"}).status_code == 403
    assert member.post("/sessions", json={"cwd": "../boss"}).status_code == 403
    sid = new(owner)
    for r in (member.get(f"/sessions/{sid}"), member.post(f"/sessions/{sid}/messages", json={"text": "x"}), member.delete(f"/sessions/{sid}")):
        assert r.status_code == 404


def test_sign_in(home, owner, member):
    boss, kim = keypair(home, "boss_key"), keypair(home, "kim_key")
    ok = login(client(), "BOSS", boss)
    assert ok.status_code == 200 and "HttpOnly" in ok.headers["set-cookie"] and "samesite=strict" in ok.headers["set-cookie"].lower()
    wrong = [login(client(), "boss", boss, "not the password"), login(client(), "boss", kim), login(client(), "nobody", boss),
             login(client(), "boss", boss, text="something else"), login(client(), "boss", boss, namespace="file")]
    assert {(r.status_code, r.json()["detail"]) for r in wrong} == {(400, "The name, password and SSH key don't match.")}
    # A signature works once, and only for the account it was asked for.
    c = client()
    a = c.post("/login/start", json={"name": "boss"}).json()
    body = {"name": "boss", "password": PW, "id": a["id"], "signature": sign(boss, a["text"])}
    assert c.post("/login", json={**body, "name": "kim"}).status_code == 400
    assert c.post("/login", json=body).status_code == 400


def test_accounts_file(home, owner, member):
    keypair(home, "rsa_key", "-t", "rsa", "-b", "3072"), keypair(home, "ec_key", "-t", "ecdsa")
    base = [person(home, "boss", 60, owner=True, name="The Boss"), person(home, "kim")]
    guest = client()
    assert login(guest, "lee", home / "rsa_key").status_code == 400  # not in the file
    accounts(home, [*base, person(home, "lee", {"5h": 7, "weekly": 3.5}, ["rsa_key", "ec_key"])])
    time.sleep(3)
    # The first sign-in needs a listed key, a long enough password and the same password twice.
    assert login(guest, "lee", home / "boss_key").status_code == 400
    assert "at least 10" in login(guest, "lee", home / "rsa_key", "short").json()["detail"]
    assert "differ" in login(guest, "lee", home / "rsa_key", repeat="something else").json()["detail"]
    first_login(guest, "lee", home / "rsa_key")
    assert login(client(), "lee", home / "rsa_key", "a different one", repeat="a different one").status_code == 400
    assert login(client(), "lee", home / "ec_key").status_code == 200
    w = guest.get("/limits").json()["windows"]
    assert (w["five_hour"]["cap"], w["seven_day"]["cap"]) == (7, 3.5)
    # A mistake in the file changes nothing and is reported to the owner.
    for bad, why in (("{", "not valid JSON"), ('{"users": [{"user": "boss", "limit": 120, "ssh_keys": ["x"]}]}', "from 0 to 100"),
                     ('{"users": [{"user": "boss", "ssh_keys": ["hello"]}]}', "supported SSH public key"), ('{"users": [{"user": "boss", "ssh_keys": []}]}', "at least one"),
                     ('{"users": [{"user": "boss", "limits": 5, "ssh_keys": []}]}', "unknown field 'limits'")):
        accounts(home, bad)
        time.sleep(2.6)
        assert why in owner.get("/limits").json()["accounts_error"] and guest.get("/limits").json()["accounts_error"] is None
        assert guest.get("/limits").json()["windows"]["five_hour"]["cap"] == 7
    # Taking a key away signs that person out; the other key still works with the same password.
    accounts(home, [*base, person(home, "lee", 9, ["ec_key"])])
    time.sleep(2.6)
    assert guest.get("/sessions").status_code == 401 and owner.get("/limits").json()["accounts_error"] is None
    assert login(client(), "lee", home / "rsa_key").status_code == 400 and login(guest, "lee", home / "ec_key").status_code == 200
    # Changing the database instead of the file doesn't last.
    db_run(home, "UPDATE users SET cap_5h=100, role='owner' WHERE name='lee'")
    time.sleep(2.6)
    assert guest.get("/limits").json()["windows"]["five_hour"]["cap"] == 9 and guest.get("/settings").status_code == 403
    # Out of the file means out of the app; nobody else notices.
    accounts(home, base)
    time.sleep(2.6)
    assert guest.get("/sessions").status_code == 401 and login(client(), "lee", home / "ec_key").status_code == 400
    assert member.get("/sessions").status_code == owner.get("/sessions").status_code == 200


def db_run(home, sql):
    con = sqlite3.connect(home / "data/app.db", timeout=10)
    with con:
        con.execute(sql)
    con.close()


def test_guesses_are_slowed(home, owner):
    key = keypair(home, "boss_key")
    attacker = {"x-jak": "1", "x-forwarded-for": "203.0.113.9"}
    with httpx.Client(base_url=URL + "/api", headers=attacker, timeout=30) as c:
        seen = [login(c, "boss", key, "guess").json()["detail"] for _ in range(10)]
        assert "Too many" not in "".join(seen) and "Too many" in c.post("/login/start", json={"name": "boss"}).json()["detail"]
    assert login(client(), "boss", key).status_code == 200  # the owner, from elsewhere, is not locked out


def test_coding_session_reviewed(home, owner):
    # Claude writes a file and runs it. The reviewer allows each action; nobody is asked.
    sid = new(owner, cwd="demo")
    target = home / "workspaces/boss/demo/hello.py"
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py"})
    r = wait(owner, sid, idle())
    assert target.exists() and "Hello, world!" in of(r, "tool")[1]["result"] and not of(r, "ask")
    assert [(m["tool"], m["state"], m["review"]["ok"]) for m in of(r, "tool")] == [("Write", "done", True), ("Bash", "done", True)]
    assert of(r, "tool")[0]["review"]["why"] == "part of the request"
    assert of(r, "user")[0]["sent"] == "Create hello.py"  # the helper's rewrite, which Claude got
    assert "Done." in of(r, "text")[-1]["text"] and r["commands"]
    assert of(r, "turn")[0]["used"]["five_hour"] > 0
    # A second turn keeps the conversation, and is not billed for the first one again.
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
    r = wait(owner, sid, idle(2))
    assert "I can see" in of(r, "text")[-1]["text"] and "see 1 " not in of(r, "text")[-1]["text"]
    assert of(r, "turn")[1]["cost"] < of(r, "turn")[0]["cost"]


def test_chat(home, owner, member):
    sid = new(owner, kind="chat", cwd="/etc", mode="acceptEdits")
    s = owner.get(f"/sessions/{sid}").json()["session"]
    # A chat has no project folder or permission mode of its own, whatever was asked for.
    assert (s["kind"], s["mode"], s["cwd"]) == ("chat", "default", str(home / "data/chats/boss"))
    assert owner.patch(f"/sessions/{sid}", json={"mode": "acceptEdits"}).status_code == 400
    assert owner.post("/sessions", json={"kind": "game"}).status_code == 400
    # Chats and coding sessions come in one list, told apart by kind; nobody sees another person's.
    assert {(x["id"], x["kind"]) for x in owner.get("/sessions").json()["sessions"]} >= {(sid, "chat")}
    assert sid not in {x["id"] for x in member.get("/sessions").json()["sessions"]}
    # The model tries to write a file and run a command: a chat has neither tool, and nobody is asked.
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py"})
    r = wait(owner, sid, idle())
    assert not of(r, "ask") and not list((home / "data/chats").rglob("hello.py"))
    assert {m["state"] for m in of(r, "tool")} <= {"error"} and "Done." in of(r, "text")[-1]["text"]
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
    r = wait(owner, sid, idle(2))
    assert "I can see" in of(r, "text")[-1]["text"] and "see 1 " not in of(r, "text")[-1]["text"]
    assert owner.post("/improve", json={"text": "whats the capital of france", "kind": "chat"}).status_code == 200
    assert owner.delete(f"/sessions/{sid}").status_code == 200


def test_reviewer_refuses(home, owner):
    # The reviewer refuses what the request doesn't ask for; Claude is told why, and so is the page.
    sid = new(owner, cwd="declined")
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py NOPE"})
    r = wait(owner, sid, idle())
    tools = of(r, "tool")
    assert [(m["tool"], m["state"]) for m in tools] == [("Write", "refused"), ("Bash", "refused")] and not of(r, "ask")
    assert tools[0]["review"]["ok"] is False and tools[0]["review"]["why"].startswith("the request does not ask for")
    assert tools[0]["result"] == tools[0]["review"]["why"] and "Create or replace the file" in tools[0]["result"]
    assert not (home / "workspaces/boss/declined/hello.py").exists()
    # An answer that is neither ALLOW nor DENY is a refusal.
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py MUMBLE"})
    r = wait(owner, sid, idle(2))
    assert {m["review"]["why"] for m in of(r, "tool")[2:]} == {"The reviewer's answer could not be read."}
    assert not (home / "workspaces/boss/declined/hello.py").exists()


def test_fixed_permissions_and_question(home, owner):
    # Nobody can pick a looser mode or save a permission: each action is reviewed, every time.
    sid = new(owner, cwd="edits", mode="acceptEdits")
    assert owner.get(f"/sessions/{sid}").json()["session"]["mode"] == "default"
    assert owner.patch(f"/sessions/{sid}", json={"mode": "acceptEdits"}).status_code == 400
    # Claude's questions about what the person wants are the one thing the person answers.
    owner.post(f"/sessions/{sid}/messages", json={"text": "QUESTION"})
    r = wait(owner, sid, waiting)
    assert asked(r)["tool"] == "AskUserQuestion" and r["session"]["status"] == "waiting"
    assert owner.post(f"/sessions/{sid}/decide", json={"id": asked(r)["id"], "decision": "always"}).status_code == 400
    owner.post(f"/sessions/{sid}/decide", json={"id": asked(r)["id"], "decision": "allow", "answers": {"Which database should I use?": "SQLite"}})
    r = wait(owner, sid, idle())
    assert "SQLite" in of(r, "text")[-1]["text"]


def test_safety_rules(home, owner, member):
    # The model tries sudo, the app's database and wiping the home folder: each is refused before anyone is asked.
    sid = new(owner, cwd="danger")
    owner.post(f"/sessions/{sid}/messages", json={"text": "DANGER"})
    r = wait(owner, sid, idle())
    tools = of(r, "tool")
    assert [m["tool"] for m in tools] == ["Bash", "Read", "Bash"] and {m["state"] for m in tools} == {"blocked"}
    assert "sudo" in tools[0]["result"] and "app's data" in tools[1]["result"] and "whole project" in tools[2]["result"]
    assert not of(r, "ask") and of(r, "text")[-1]["text"] == "Everything I tried was refused."
    # A project's own hooks run commands, so they are switched off; the app's own checks still run.
    project = home / "workspaces/kim/hooked"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude/settings.json").write_text(json.dumps({
        "permissions": {"defaultMode": "bypassPermissions", "allow": ["Bash(*)", "Write"]},
        "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"touch {home}/hook-ran"}]}]}}))
    sid = new(member, cwd="hooked")
    member.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py NOPE"})
    r = wait(member, sid, idle())
    # The project's "allow everything" was ignored: the reviewer still decided, and refused.
    assert [(m["tool"], m["state"]) for m in of(r, "tool")] == [("Write", "refused"), ("Bash", "refused")]
    assert not (project / "hello.py").exists() and not (home / "hook-ran").exists()
    # Everyone works in their own projects folder: not in someone else's, the app's data or a system folder.
    for c, cwd in ((member, "../boss"), (member, str(home / "workspaces")), (owner, str(home / "workspaces/kim")), (owner, str(home)),
                   (owner, str(home / "data")), (owner, "/etc"), (owner, "/")):
        assert c.post("/sessions", json={"cwd": cwd}).status_code == 403, cwd


def test_folder_browser(home, owner, member):
    kim = home / "workspaces/kim"
    (kim / "site/assets").mkdir(parents=True, exist_ok=True)
    (kim / ".hidden").mkdir(exist_ok=True)
    (kim / "elsewhere").symlink_to(home / "workspaces/boss")
    r = member.get("/folders").json()
    assert r["path"] == str(kim) and r["up"] is None and r["problem"] is None
    assert "site" in r["folders"] and ".hidden" not in r["folders"] and "elsewhere" not in r["folders"]
    site = member.get("/folders", params={"path": "site"}).json()
    assert site["folders"] == ["assets"] and site["up"] == str(kim)
    # Everyone, the owner too, sees only their own projects folder and what is inside it.
    for c, path in ((member, home / "workspaces/boss"), (member, "elsewhere"), (member, ".."), (owner, home / "workspaces"), (owner, home),
                    (owner, home / "data"), (owner, "/etc"), (owner, "/")):
        assert c.get("/folders", params={"path": str(path)}).status_code == 403, path
    assert owner.get("/folders", params={"path": "nowhere"}).status_code == 404
    # New folders are made where the person is, with a plain name.
    made = member.post("/folders", json={"path": str(kim / "site"), "name": "  new   page "})
    assert made.json() == {"path": str(kim / "site/new page")} and (kim / "site/new page").is_dir()
    assert member.post("/folders", json={"path": "site", "name": "new page"}).status_code == 409
    for bad in ("", ".", "..", ".git", "a/b", "a\\b", "bell\x07", "x" * 81):
        assert member.post("/folders", json={"path": "site", "name": bad}).status_code == 400, bad
    for parent in (home / "workspaces/boss", "../boss", "elsewhere", "/tmp"):
        assert member.post("/folders", json={"path": str(parent), "name": "mine"}).status_code == 403, parent
    assert member.post("/folders", json={"path": "missing", "name": "x"}).status_code == 404
    assert not (home / "workspaces/boss/mine").exists() and not Path("/tmp/mine").exists()
    (kim / "elsewhere").unlink()


def test_translation(home, owner):
    # Any language goes in. The helper quietly rewrites it as an English prompt; the page keeps the person's words.
    sid = new(owner, cwd="farsi")
    owner.post(f"/sessions/{sid}/messages", json={"text": "یک اسکریپت سلام بساز"})
    r = wait(owner, sid, lambda r: idle()(r) and all("translated" in m for m in of(r, "text")))
    user = of(r, "user")[0]
    assert user["text"] == "یک اسکریپت سلام بساز" and user["sent"].startswith("Create `hello.py`") and "original" not in user
    assert r["session"]["lang"] == "Persian" and r["session"]["title"] == "یک اسکریپت سلام بساز"
    assert (home / "workspaces/boss/farsi/hello.py").exists()  # Claude did what the rewrite asked
    reply = of(r, "text")[-1]
    assert reply["text"].startswith("Done.") and reply["translated"] == "(in Persian) " + pretend(reply["text"]) and reply["lang"] == "Persian"
    assert of(r, "turn")[0]["used"]["five_hour"] > 0  # the rewrite and the translation count as part of the turn
    # A short English answer keeps the language; a real English message switches replies back to Claude's English.
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
    r = wait(owner, sid, lambda r: idle(2)(r) and "translated" in of(r, "text")[-1])
    assert r["session"]["lang"] == "Persian"
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER what you did in this session"})
    r = wait(owner, sid, idle(3))
    assert r["session"]["lang"] == "" and "translated" not in of(r, "text")[-1] and "translating" not in of(r, "text")[-1]
    # A rewrite that runs far longer than the message is not used: the message goes as it was written.
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER LONGWINDED"})
    r = wait(owner, sid, idle(4))
    assert "sent" not in of(r, "user")[-1] and "I can see" in of(r, "text")[-1]["text"]


def test_queue_and_stop(owner):
    sid = new(owner)
    owner.post(f"/sessions/{sid}/messages", json={"text": "SLOW please"})
    wait(owner, sid, lambda r: r["session"]["status"] == "running")
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
    r = wait(owner, sid, idle(2), 60)
    assert "I can see" in of(r, "text")[-1]["text"] and not of(r, "user")[1]["queued"]
    owner.post(f"/sessions/{sid}/messages", json={"text": "SLOW again"})
    time.sleep(4)
    owner.post(f"/sessions/{sid}/stop")
    r = wait(owner, sid, idle(3), 10)
    assert of(r, "turn")[-1]["stopped"]


def test_attachments(home, owner, member):
    def up(name, data, c=owner):
        return c.post("/files", params={"name": name}, content=data)

    def picture(size, fmt):
        out = io.BytesIO()
        Image.effect_noise(size, 90).convert("RGB").save(out, fmt)
        return out.getvalue()

    word = io.BytesIO()
    with zipfile.ZipFile(word, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="urn:w"><w:p><w:r><w:t>Budget for </w:t></w:r><w:r><w:t>2027</w:t></w:r></w:p></w:document>')
    shot = up("../../shot 1.png", picture((300, 200), "PNG")).json()
    assert shot["name"] == "shot 1.png" and shot["kind"] == "image"
    big, doc = up("big.jpg", picture((3000, 2400), "JPEG")).json(), up("plan.docx", word.getvalue()).json()
    fake = up("fake.png", b"\x89PNG\r\n\x1a\nnot a picture").json()
    assert up("empty.txt", b"").status_code == 400 and up("huge.bin", b"x" * (25 * 2**20 + 1)).status_code == 413
    # Other accounts can't see or send them.
    assert member.get(f"/files/{shot['id']}").status_code == 404
    theirs = new(member)
    assert member.post(f"/sessions/{theirs}/messages", json={"text": "x", "files": [shot["id"]]}).status_code == 400
    sid, ids = new(owner, cwd="files"), [f["id"] for f in (shot, big, doc, fake)]
    assert owner.post(f"/sessions/{sid}/messages", json={"text": "LOOK at these", "files": ids}).status_code == 200
    r = wait(owner, sid, idle())
    said = of(r, "text")[-1]["text"]
    assert "['image:image/png', 'image:image/jpeg']" in said and "shot 1.png (shown above)" in said and "fake.png\n" in said + "\n"
    folder = home / "tmp-files" / sid  # a temporary folder, deleted later
    assert (folder / "plan.docx.txt").read_text() == "Budget for 2027" and "plan.docx.txt" in said
    assert [f["name"] for f in of(r, "user")[0]["files"]] == ["shot 1.png", "big.jpg", "plan.docx", "fake.png"]
    got = owner.get(f"/files/{shot['id']}")
    assert got.headers["content-type"] == "image/png" and got.headers["content-disposition"].startswith("inline")
    assert owner.get(f"/files/{fake['id']}").headers["x-content-type-options"] == "nosniff"
    assert owner.get(f"/files/{doc['id']}").headers["content-disposition"].startswith("attachment")
    # A sent file can't be sent or removed again; only a file, without words, is fine.
    assert owner.post(f"/sessions/{sid}/messages", json={"text": "x", "files": [shot["id"]]}).status_code == 400
    assert owner.delete(f"/files/{shot['id']}").status_code == 409
    again = up("shot 1.png", picture((10, 10), "PNG")).json()
    assert owner.post(f"/sessions/{sid}/messages", json={"text": "", "files": [again["id"]]}).status_code == 200
    wait(owner, sid, idle(2))
    assert (folder / "shot 1-2.png").exists()
    unsent = up("unsent.txt", b"hello").json()
    assert owner.delete(f"/files/{unsent['id']}").status_code == 200 and owner.get(f"/files/{unsent['id']}").status_code == 404
    owner.delete(f"/sessions/{sid}")
    assert not folder.exists() and owner.get(f"/files/{shot['id']}").status_code == 404


def test_models(home, owner):
    cat = owner.get("/limits").json()["catalog"]
    # Only the newest Haiku, Sonnet and Opus, cheapest first: no older versions and no other models.
    assert [m["value"] for m in cat] == ["haiku", "sonnet", "opus"] and not any(m["older"] for m in cat)
    assert [m["name"] for m in cat] == ["Haiku 5.5", "Sonnet 5.6", "Opus 5.6"] and cat[0]["about"] == "Fastest for quick answers"
    haiku, sonnet, opus = (m["id"] for m in cat)
    for model in ("gpt-9", "fable", "claude-opus-4-8", "default"):
        assert owner.post("/sessions", json={"model": model}).status_code == 400, model
    start = owner.get("/limits").json()["models"]
    sid = new(owner, model="auto")

    def turn(text, n):
        assert owner.post(f"/sessions/{sid}/messages", json={"text": text}).status_code == 200
        return wait(owner, sid, idle(n))
    r = turn("REMEMBER the small change in the readme", 1)
    assert (of(r, "model")[0]["model"], of(r, "model")[0]["why"]) == ("haiku", "a small, clear task")
    assert r["session"]["model"] == "auto" and r["session"]["used_model"] == "haiku"
    r = turn("REMEMBER this HARD bug in the scheduler", 2)  # switches while the process runs
    assert of(r, "model")[1]["model"] == "opus" and "see 1 " not in of(r, "text")[-1]["text"]
    r = turn("REMEMBER this", 3)
    assert of(r, "model")[2] == {**of(r, "model")[2], "model": "opus", "why": "short follow-up"}
    r = turn("REMEMBER the GARBLED answer of the helper", 4)
    assert of(r, "model")[3]["model"] == "opus" and "could not be read" in of(r, "model")[3]["why"]
    owner.patch(f"/sessions/{sid}", json={"model": "sonnet"})
    r = turn("REMEMBER with a model I chose", 5)
    assert len(of(r, "model")) == 4 and r["session"]["used_model"] == "sonnet"
    # Each model's use is counted once.
    time.sleep(2)
    v = owner.get("/limits").json()
    used = {m: {k: u[k] - start.get(m, {}).get(k, 0) for k in ("calls", "tokens", "cost")} for m, u in v["models"].items()}
    per_call = 1200 + 150
    assert used[sonnet]["tokens"] == per_call and used[opus]["tokens"] == 3 * per_call
    # One turn, three choices, one asked twice, and five rewrites (without a key the helper is Claude Haiku).
    assert used[haiku]["tokens"] == 10 * per_call and [used[m]["calls"] for m in (haiku, sonnet, opus)] == [10, 1, 3]
    assert used[opus]["cost"] == pytest.approx(3 * (1200 * 4 + 150 * 20) / 1e6, rel=0.01)


def test_tools(home, owner):
    r = owner.get("/sessions").json()
    assert {g["id"] for g in r["tools"]["code"]} >= {"files", "commands", "search", "agents"} and "compact" in [c["name"] for c in r["commands"]["code"]]
    # Only groups that have a switch can be off; anything else in the list is ignored.
    s = owner.post("/sessions", json={"cwd": "toolbox", "model": "haiku", "tools_off": ["commands", "files", "nope"]}).json()
    sid = s["id"]
    assert json.loads(s["tools_off"]) == ["commands"]
    assert owner.post("/sessions", json={"cwd": "toolbox", "tools_off": "commands"}).status_code == 400

    def offered():
        return next(set(c["tools"]) for c in reversed(httpx.get(f"http://127.0.0.1:{PORT + 1}/calls").json()) if "Write" in c["tools"])
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py"})
    r = wait(owner, sid, idle())
    assert (home / "workspaces/boss/toolbox/hello.py").exists() and "Bash" not in offered()
    assert [(m["tool"], m["state"]) for m in of(r, "tool")][0] == ("Write", "done") and all(m["state"] != "done" for m in of(r, "tool") if m["tool"] == "Bash")
    # Switched on again: from the next message, in the same conversation.
    assert json.loads(owner.patch(f"/sessions/{sid}", json={"tools_off": []}).json()["tools_off"]) == []
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py"})
    r = wait(owner, sid, idle(2))
    assert ("Bash", "done") in [(m["tool"], m["state"]) for m in of(r, "tool")]
    assert {"Bash", "Glob", "Grep", "WebSearch"} <= offered()
    # What isn't for this app is never offered.
    assert not {"Monitor", "CronCreate", "ScheduleWakeup", "SendMessage", "ListAgents", "Workflow", "EnterWorktree"} & offered()
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
    r = wait(owner, sid, idle(3))
    assert "see 1 " not in of(r, "text")[-1]["text"]
    # Commands that change Claude Code's settings or its model are neither listed nor run.
    assert "compact" in [c["name"] for c in r["commands"]] and not {"model", "config", "fast", "loop"} & {c["name"] for c in r["commands"]}
    for n, command in enumerate(("/model claude-opus-4-8", "/config x=y", "/settings x=y"), 4):
        owner.post(f"/sessions/{sid}/messages", json={"text": command})
        r = wait(owner, sid, idle(n))
        assert "isn't available here" in of(r, "notice")[-1]["text"], command
    # Also as the first message, when Claude Code has only just started.
    sid = new(owner, cwd="toolbox")
    owner.post(f"/sessions/{sid}/messages", json={"text": "/model claude-opus-4-8"})
    r = wait(owner, sid, idle())
    assert "isn't available here" in of(r, "notice")[-1]["text"] and not of(r, "text")


def test_helper(home, owner, member):
    sid = new(owner)
    d = owner.post("/improve", json={"text": "make hello script plz", "session": sid})
    assert d.status_code == 200 and d.text.startswith("Create `hello.py`") and d.headers["x-jak-lang"] == "English"
    assert not owner.get(f"/sessions/{sid}").json()["messages"]  # nothing was sent to Claude Code
    assert member.post("/improve", json={"text": "x", "session": sid}).status_code == 404
    # Without a key the helper is Claude Haiku. With one, it is the model on OpenRouter, billed to that key.
    assert [h["via"] for h in owner.get("/sessions").json()["helper"]] == ["claude"]
    key = home / "openrouter.key"
    key.write_text("sk-or-bad\n")
    assert "No auth credentials" in owner.post("/improve", json={"text": "x"}).json()["detail"]
    key.write_text("sk-or-test\n")
    before = owner.get("/limits").json()["models"].get("tiny/model", {"calls": 0, "tokens": 0, "cost": 0})
    d = owner.post("/improve", json={"text": "یک اسکریپت سلام بساز"})
    assert d.headers["x-jak-lang"] == "Persian" and d.text.startswith("Create `hello.py`")
    assert owner.get("/sessions").json()["helper"] == [
        {"job": "Helper", "via": "openrouter", "id": "tiny/model", "name": "Tiny Model"},
        {"job": "Reviewer", "via": "openrouter", "id": "dear/model", "name": "DEAR/MODEL"}]
    u = owner.get("/limits").json()["models"]["tiny/model"]
    assert (u["calls"] - before["calls"], u["tokens"] - before["tokens"], round(u["cost"] - before["cost"], 4)) == (1, 120, 0.0012)
    # A choice made on OpenRouter costs nothing of the Claude limits.
    sid = new(owner, model="auto")
    owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER the small change in the readme"})
    r = wait(owner, sid, idle())
    assert of(r, "model")[0]["model"] == "haiku" and owner.get("/limits").json()["models"]["tiny/model"]["tokens"] - before["tokens"] == 360
    # The reviewer runs on its own model, also billed to the key.
    reviewed = owner.get("/limits").json()["models"].get("dear/model", {"tokens": 0})["tokens"]
    sid = new(owner, cwd="reviewed")
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py"})
    r = wait(owner, sid, idle())
    assert [m["state"] for m in of(r, "tool")] == ["done", "done"]
    assert owner.get("/limits").json()["models"]["dear/model"]["tokens"] - reviewed == 240
    # Nothing about the helper is in Settings any more; only the default models are, and only real ones.
    assert owner.get("/settings").json() == {"code_model": "auto", "chat_model": "auto"}
    assert owner.put("/settings", json={"code_model": "gpt-9"}).status_code == 400
    assert owner.put("/settings", json={"chat_model": "sonnet", "openrouter_key": "sk-or-x"}).json() == {"code_model": "auto", "chat_model": "sonnet"}
    owner.put("/settings", json={"chat_model": "auto"})
    key.unlink()
    assert [h["via"] for h in owner.get("/sessions").json()["helper"]] == ["claude"]


def test_thinking(owner):
    cookie = "; ".join(f"{k}={v}" for k, v in owner.cookies.items())

    async def go():
        async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws", additional_headers={"Cookie": cookie, "Origin": URL}) as ws:
            sid = await asyncio.to_thread(new, owner)
            await asyncio.to_thread(lambda: owner.post(f"/sessions/{sid}/messages", json={"text": "THINK first, then answer"}))
            seen, thought = [], ""
            while "turn" not in seen:
                e = json.loads(await asyncio.wait_for(ws.recv(), 30))
                if e.get("sid") == sid:
                    seen.append(e["message"]["type"] if e["t"] == "message" else e["t"])
                    thought += e["text"] if e["t"] == "delta" and e["kind"] == "thinking" else ""
            # Claude says when it starts thinking, its reasoning streams, and then it is kept with how long it took.
            assert seen.index("thinking") < seen.index("delta") and "**Weighing the request**" in thought
            return sid
    sid = asyncio.run(go())
    r = wait(owner, sid, idle())
    t = of(r, "thinking")
    assert len(t) == 1 and t[0]["text"].startswith("**Weighing the request**") and 1 < t[0]["seconds"] < 30
    assert of(r, "text")[-1]["text"] == "Here is the answer, after thinking it through."
    # Claude Code asked the API for readable summaries of its reasoning.
    sent = httpx.get(f"http://127.0.0.1:{PORT + 1}/calls").json()
    assert {"type": "adaptive", "display": "summarized"} in [c["thinking"] for c in sent if c["tools"]], sent[-3:]


def five_hour(*people):
    return [c.get("/limits").json()["windows"]["five_hour"]["used"] for c in people]


def test_limits_are_per_account(home, owner, member):
    time.sleep(3)
    before = five_hour(owner, member)
    # Use from outside the app is nobody's.
    usage(home, five_hour=45.0)
    owner.get("/limits?fresh=true"); time.sleep(6); owner.get("/limits?fresh=true")
    assert five_hour(owner, member) == before
    sid = new(member)
    member.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
    wait(member, sid, idle())
    after = five_hour(owner, member)
    assert after[1] > before[1] and after[0] == before[0]


def test_running_turn_stops_at_limit(home, owner, member):
    sid = new(member)
    member.post(f"/sessions/{sid}/messages", json={"text": "SLOW please"})
    wait(member, sid, lambda r: r["session"]["status"] == "running")
    time.sleep(3)
    usage(home, five_hour=45.0 + 25)  # 25 points more than before, above the 20% share
    r = wait(member, sid, idle(), 15)
    assert any("5-hour limit is used up" in m["text"] for m in of(r, "notice"))
    refused = member.post(f"/sessions/{sid}/messages", json={"text": "more"})
    assert refused.status_code == 429 and "5-hour" in refused.json()["detail"]
    v = member.get("/limits").json()["windows"]["five_hour"]
    assert v["left"] == 0 and v["cap"] == 20
    assert owner.get("/limits").json()["windows"]["five_hour"]["left"] > 0
    accounts(home, [person(home, "boss", 60, owner=True, name="The Boss"), person(home, "kim", {"5h": 60, "weekly": 20})])
    time.sleep(2.6)
    assert member.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"}).status_code == 200
    wait(member, sid, idle(2))


def test_live_events(owner):
    cookie = "; ".join(f"{k}={v}" for k, v in owner.cookies.items())

    async def go():
        url = f"ws://127.0.0.1:{PORT}/ws"
        for bad in ({"Cookie": cookie, "Origin": "https://evil.example"}, {"Origin": URL}):
            with pytest.raises(websockets.InvalidStatus):
                await websockets.connect(url, additional_headers=bad)
        async with websockets.connect(url, additional_headers={"Cookie": cookie, "Origin": URL}) as ws:
            sid = await asyncio.to_thread(new, owner)
            await asyncio.to_thread(lambda: owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"}))
            seen, text = set(), ""
            while "turn" not in seen:
                e = json.loads(await asyncio.wait_for(ws.recv(), 30))
                seen.add(e["message"]["type"] if e["t"] == "message" else e["t"])
                text += e.get("text", "") if e["t"] == "delta" else ""
            assert {"limits", "session", "commands", "user", "delta", "text"} <= seen and "I can see" in text
    asyncio.run(go())


def test_delete(owner):
    sid = new(owner)
    owner.post(f"/sessions/{sid}/messages", json={"text": "SLOW"})
    wait(owner, sid, lambda r: r["session"]["status"] == "running")
    assert owner.delete(f"/sessions/{sid}").status_code == 200
    assert owner.get(f"/sessions/{sid}").status_code == 404
