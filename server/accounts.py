"""Accounts come from a JSON file that only the server's administrator can edit.

The file says who exists, their SSH keys and their limits. The app watches it and applies changes within seconds.
The interface has no way to change any of it. Passwords are not in the file: each person sets theirs at first sign-in.
"""
import asyncio
import json
import logging
import re
import time

from . import auth, db
from .config import USERS_FILE

log = logging.getLogger("jak.accounts")
FIELDS = {"user", "name", "owner", "limit", "ssh_keys"}


class Problem(Exception):
    pass


def percent(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise Problem(f"{where} must be a number from 0 to 100")
    return float(value)


async def parse(text):
    """Check the whole file and return its accounts, or raise Problem saying what to fix."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Problem(f"not valid JSON: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("users"), list):
        raise Problem('the file must look like {"users": [ ... ]}')
    out, seen = [], set()
    for i, u in enumerate(data["users"], 1):
        where = f"user {i}"
        if not isinstance(u, dict):
            raise Problem(f"{where} must be an object")
        login = u.get("user")
        if not isinstance(login, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", login):
            raise Problem(f'{where}: "user" must use letters, numbers, dots, dashes and underscores')
        where = f'user "{login}"'
        if login.lower() in seen:
            raise Problem(f"{where} is listed twice")
        seen.add(login.lower())
        if unknown := set(u) - FIELDS:
            raise Problem(f"{where}: unknown field {', '.join(sorted(map(repr, unknown)))}")
        name = u.get("name", login)
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 60:
            raise Problem(f'{where}: "name" must be a short text')
        if not isinstance(u.get("owner", False), bool):
            raise Problem(f'{where}: "owner" must be true or false')
        limit = u.get("limit", 20)
        if isinstance(limit, dict):
            if set(limit) != {"5h", "weekly"}:
                raise Problem(f'{where}: "limit" needs exactly "5h" and "weekly"')
            caps = percent(limit["5h"], f'{where}: "5h"'), percent(limit["weekly"], f'{where}: "weekly"')
        else:
            caps = (percent(limit, f'{where}: "limit"'),) * 2
        keys = u.get("ssh_keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise Problem(f'{where}: "ssh_keys" must list at least one public key')
        read = []
        for k in keys:
            try:
                read.append(await auth.read_public_key(k))
            except auth.AuthError as e:
                raise Problem(f"{where}: {e}") from e
        out.append({"user": login, "name": name.strip(), "role": "owner" if u.get("owner") else "member", "caps": caps, "keys": read})
    return out


class Accounts:
    def __init__(self):
        self.stamp = None
        self.error = None
        self.people = []
        self.changed = None  # callback(ids of removed accounts, ids signed out)

    async def sync(self):
        """Apply the file if it changed. A broken file changes nothing: the last good version stays in force."""
        try:
            s = USERS_FILE.stat()
            stamp = (s.st_mtime_ns, s.st_size, s.st_ino)
            if stamp == self.stamp:
                # Coding sessions run as the same Linux user as the app, so put back anything that was
                # changed in the database behind the file's back.
                if self.error or self.matches():
                    if self.error and self.changed:
                        self.error = None
                        await self.changed(set(), set())
                    self.error = None
                    return
                log.warning("accounts in the database differ from the file; applying the file again")
                people = self.people
            else:
                people = await parse(USERS_FILE.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, Problem) as e:
            error = f"{USERS_FILE}: {e.strerror if isinstance(e, OSError) else e}"
            if error != self.error:
                log.error("accounts file not applied: %s", error)
                self.error = error
                if self.changed:
                    await self.changed(set(), set())  # the owner sees what is wrong
            return
        self.stamp, self.error, self.people = stamp, None, people
        removed, signed_out = self.apply(people)
        log.warning("accounts file applied: %d accounts", len(people))
        if self.changed:
            await self.changed(removed, signed_out)

    def matches(self):
        want = {p["user"].lower(): (p["name"], p["role"], *p["caps"], {k[0] for k in p["keys"]}) for p in self.people}
        have = {u["name"].lower(): (u["display"], u["role"], u["cap_5h"], u["cap_7d"], set(auth.keys_of(u["id"])))
                for u in db.all("SELECT * FROM users WHERE active=1")}
        return want == have

    @staticmethod
    def apply(people):
        signed_out = []
        db.run("BEGIN")
        try:
            before = {u["name"].lower(): u for u in db.all("SELECT * FROM users WHERE active=1")}
            for p in people:
                db.run("INSERT INTO users(name,display,role,cap_5h,cap_7d,active,created) VALUES(?,?,?,?,?,1,?) "
                       "ON CONFLICT(name) DO UPDATE SET display=excluded.display, role=excluded.role, "
                       "cap_5h=excluded.cap_5h, cap_7d=excluded.cap_7d, active=1",
                       p["user"], p["name"], p["role"], *p["caps"], time.time())
                uid = db.one("SELECT id FROM users WHERE name=?", p["user"])["id"]
                new = {k[0] for k in p["keys"]}
                if set(auth.keys_of(uid)) - new:  # a key was taken away: sign that person out everywhere
                    db.run("DELETE FROM logins WHERE user_id=?", uid)
                    signed_out.append(uid)
                db.run("DELETE FROM keys WHERE user_id=?", uid)
                for pub, comment, fingerprint in p["keys"]:
                    db.run("INSERT INTO keys(user_id,pub,comment,fingerprint,created) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
                           uid, pub, comment, fingerprint, time.time())
                before.pop(p["user"].lower(), None)
            for gone in before.values():  # sessions are kept, in case the account comes back
                db.run("UPDATE users SET active=0 WHERE id=?", gone["id"])
                db.run("DELETE FROM logins WHERE user_id=?", gone["id"])
                db.run("DELETE FROM keys WHERE user_id=?", gone["id"])
            db.run("COMMIT")
        except BaseException:
            db.run("ROLLBACK")
            raise
        return [u["id"] for u in before.values()], signed_out

    async def watch(self):
        while True:
            await asyncio.sleep(2)
            try:
                await self.sync()
            except Exception:
                log.exception("could not apply the accounts file")


accounts = Accounts()
