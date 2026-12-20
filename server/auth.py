"""Accounts: sign-in takes a password and a signature made with the person's SSH key.

The server hands out a one-time text, the person's own device signs it, and `ssh-keygen -Y verify` checks the
signature. Private keys and their passphrases never reach the server.
"""
import asyncio
import hashlib
import hmac
import re
import secrets
import shutil
import tempfile
import time
from collections import defaultdict, deque
from pathlib import Path

from . import db

# By its full path: the service's PATH may hold folders that Claude's tools can write to.
SSH_KEYGEN = shutil.which("ssh-keygen", path="/usr/bin:/bin") or "/usr/bin/ssh-keygen"

NAMESPACE = "jakelaudi"
CHALLENGE_TTL = 300
LOGIN_DAYS = 30
MIN_PASSWORD = 10
KEY_TYPES = re.compile(r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com)")


class AuthError(Exception):
    pass


# ---- passwords and tokens ----------------------------------------------------------------


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return f"{salt}${hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=2**26).hex()}"


def check_pw(pw, stored):
    return hmac.compare_digest(hash_pw(pw, stored.split("$")[0]), stored)


NO_USER = hash_pw(secrets.token_hex(8))


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_login(user_id):
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM logins WHERE expires<?", time.time())
    db.run("INSERT INTO logins VALUES(?,?,?)", digest(token), user_id, time.time() + LOGIN_DAYS * 86400)
    return token


def user_of(token):
    return token and db.one("SELECT u.* FROM logins l JOIN users u ON u.id=l.user_id WHERE l.token=? AND l.expires>? AND u.active=1",
                            digest(token), time.time())


# ---- slowing down guesses ----------------------------------------------------------------

_fails = defaultdict(deque)


def throttle(ip):
    """Per address, so a stranger can't lock somebody else out by guessing with their name."""
    q = _fails[ip]
    while q and time.time() - q[0] > 300:
        q.popleft()
    if not q:
        del _fails[ip]
    elif len(q) >= 10:
        raise AuthError("Too many attempts. Wait five minutes and try again.")


def failed(ip):
    if len(_fails) > 10_000:
        _fails.clear()
    _fails[ip].append(time.time())


# ---- challenges and signatures -----------------------------------------------------------

_challenges = {}


def challenge(name, host):
    now = time.time()
    for k in [k for k, (_, _, t) in _challenges.items() if t < now]:
        del _challenges[k]
    if len(_challenges) > 5000:
        raise AuthError("The server is busy. Try again in a few minutes.")
    cid = secrets.token_urlsafe(18)
    # One line of plain characters, so it can be pasted into a shell command safely.
    text = f"Sign in to {re.sub(r'[^A-Za-z0-9.:-]', '', host)} as {name}, code {secrets.token_hex(16)}"
    _challenges[cid] = (name.lower(), text, now + CHALLENGE_TTL)
    return {"id": cid, "text": text, "namespace": NAMESPACE}


def take(cid, name):
    """A challenge works once."""
    found = _challenges.pop(cid, None) if isinstance(cid, str) else None
    if not found or found[0] != name.lower() or found[2] < time.time():
        raise AuthError("This sign-in took too long. Please try again.")
    return found[1]


async def _keygen(*args, stdin=b""):
    p = await asyncio.create_subprocess_exec(SSH_KEYGEN, *args, stdin=asyncio.subprocess.PIPE,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(p.communicate(stdin), 10)
    except TimeoutError:
        p.kill()
        return False, ""
    return p.returncode == 0, out.decode(errors="replace")


async def verify(signature, text, keys):
    """True when one of `keys` made `signature` over `text`."""
    if not keys or not isinstance(signature, str) or len(signature) > 20_000:
        return False
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "allowed").write_text("".join(f"person {k}\n" for k in keys))
        (Path(d) / "sig").write_text(signature)
        ok, _ = await _keygen("-Y", "verify", "-f", f"{d}/allowed", "-I", "person", "-n", NAMESPACE, "-s", f"{d}/sig",
                              stdin=text.encode())
    return ok


async def read_public_key(line):
    """Check one public key; returns (type and base64, comment, fingerprint)."""
    parts = line.strip().split(None, 2)
    if len(parts) < 2 or not KEY_TYPES.fullmatch(parts[0]) or not re.fullmatch(r"[A-Za-z0-9+/=]+", parts[1]):
        raise AuthError("That is not a supported SSH public key. Use Ed25519, RSA or ECDSA.")
    pub = f"{parts[0]} {parts[1]}"
    ok, out = await _keygen("-l", "-f", "-", stdin=pub.encode() + b"\n")
    if not ok:
        raise AuthError("That SSH public key can't be read.")
    bits, fingerprint = out.split()[:2]
    if parts[0] == "ssh-rsa" and int(bits) < 2048:
        raise AuthError("That RSA key is too short. Use at least 2048 bits, or an Ed25519 key.")
    return pub, (parts[2] if len(parts) > 2 else "")[:100], fingerprint


def keys_of(user_id):
    return [r["pub"] for r in db.all("SELECT pub FROM keys WHERE user_id=?", user_id)]


class FirstSignIn(Exception):
    """The key is right and no password exists yet: the person chooses one now."""


async def sign_in(name, pw, cid, signature, ip, repeat=None):
    throttle(ip)
    text = take(cid, name)
    user = db.one("SELECT * FROM users WHERE name=? AND active=1", name)
    signed = await verify(signature, text, keys_of(user["id"]) if user else [])
    known = await asyncio.to_thread(check_pw, pw, user["pw"] if user and user["pw"] else NO_USER)
    if user and signed and not user["pw"]:
        # Only someone who holds a key from the accounts file gets here.
        if len(pw) < MIN_PASSWORD:
            raise AuthError(f"This is your first sign-in. Choose a password of at least {MIN_PASSWORD} characters.")
        if repeat is None:
            raise FirstSignIn
        if repeat != pw:
            raise AuthError("The two passwords differ.")
        hashed = await asyncio.to_thread(hash_pw, pw)
        if db.run("UPDATE users SET pw=? WHERE id=? AND pw='' AND active=1", hashed, user["id"]).rowcount:
            return user
        raise AuthError("A password was set in the meantime. Sign in with it.")
    if not (user and signed and known):
        failed(ip)
        # One message for every cause, so it can't be used to find out which part was right.
        raise AuthError("The name, password and SSH key don't match.")
    return user
