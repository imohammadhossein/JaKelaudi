"""Plan limits (5-hour and weekly) and each account's share of them.

Claude reports one meter for the whole plan. Each time the meter is read, what it moved by since
the last reading is split equally between the turns that ran in this app in between. With none
running, the use came from elsewhere (terminal, desktop app) and no account is charged.
"""
import asyncio
import json
import logging
import time
from datetime import datetime

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

from . import db, models
from .accounts import accounts
from .config import CLAUDE_BIN, DATA
from .hub import hub

log = logging.getLogger("jak.meter")
WINDOWS = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}
CAPS = {"five_hour": "cap_5h", "seven_day": "cap_7d"}
LABEL = {"five_hour": "5-hour", "seven_day": "weekly"}
TICK = 30          # seconds between readings while something runs
STALE = 600        # a reading older than this is not trusted for starting new work
SETTLE = 1.5       # the meter lags a little behind the end of a turn


def parse_usage(reply):
    """The CLI's get_usage reply as {window: {pct, resets}}, or None where there are no plan limits."""
    limits = reply.get("rate_limits")
    if not limits:
        return None
    out = {}
    for w in WINDOWS:
        row = limits.get(w) or {}
        pct = row.get("utilization_precise")
        if pct is None:
            pct = row.get("utilization")
        resets = row.get("resets_at")
        out[w] = {"pct": float(pct or 0),
                  "resets": datetime.fromisoformat(resets.replace("Z", "+00:00")).timestamp() if resets else None}
    return out


class Meter:
    def __init__(self):
        saved = db.setting("meter") or {}
        self.snap = saved.get("snap")
        self.at = saved.get("at", 0)
        self.account = {"signed_in": None, "plan": None, "error": None}
        self.active = {}  # turn id -> user id
        self.closing = set()
        self.lock = asyncio.Lock()
        self.client = None
        self.over = None  # callback(user_id, reason): stop that account's running turns

    # ---- reading -------------------------------------------------------------------------

    async def fetch(self):
        """Ask the CLI. Returns (windows or None, account info)."""
        client = ClaudeSDKClient(ClaudeAgentOptions(cli_path=CLAUDE_BIN, cwd=DATA, setting_sources=[], tools=[]))
        async with client:
            info = await client.get_server_info() or {}
            models.store(info.get("models"))
            account = info.get("account") or {}
            signed_in = account.get("tokenSource") != "none" or bool(account.get("apiKeySource"))
            # Not yet wrapped by the Python SDK; the TypeScript SDK marks it experimental.
            reply = await client._query._send_control_request({"subtype": "get_usage", "skip_behaviors": True})
            return parse_usage(reply), {"signed_in": signed_in, "plan": reply.get("subscription_type")}

    async def refresh(self, max_age=0):
        async with self.lock:
            if max_age and time.time() - self.at < max_age and self.account["signed_in"]:
                return
            try:
                snap, account = await asyncio.wait_for(self.fetch(), 45)
            except Exception as e:
                log.warning("could not read limits: %r", e)
                self.account["error"] = "Could not read the limits from Claude."
                self.broadcast()
                return
            self.account = {**account, "error": None}
            if snap:
                self.apply(snap, time.time())
            self.broadcast()

    def apply(self, snap, now):
        for w, new in snap.items():
            old = (self.snap or {}).get(w)
            if not old:
                moved = 0  # first reading ever: nothing to compare with
            elif self.same_window(old["resets"], new["resets"]):
                moved = new["pct"] - old["pct"]
            else:
                moved = new["pct"]  # a new window started from zero
            if moved > 0 and self.active:
                share = moved / len(self.active)
                for turn, user_id in self.active.items():
                    db.run("INSERT INTO charges(user_id,turn,win,pct,ts) VALUES(?,?,?,?,?)", user_id, turn, w, share, now)
        self.snap, self.at = snap, now
        db.set_setting("meter", {"snap": snap, "at": now})

    @staticmethod
    def same_window(a, b):
        if a is None or b is None:
            return a == b
        return abs(a - b) < 300

    # ---- accounts ------------------------------------------------------------------------

    def used(self, user_id, w):
        resets = self.snap[w]["resets"] if self.snap else None
        if not resets or resets <= time.time():
            return 0.0
        row = db.one("SELECT COALESCE(SUM(pct),0) AS s FROM charges WHERE user_id=? AND win=? AND ts>=?",
                     user_id, w, resets - WINDOWS[w])
        return row["s"]

    def since(self, w):
        resets = self.snap[w]["resets"] if self.snap else None
        return resets - WINDOWS[w] if resets and resets > time.time() else time.time() - WINDOWS[w]

    def view(self, user):
        """What one account sees."""
        out = {"account": self.account, "at": self.at, "windows": {},
               "accounts_error": accounts.error if user["role"] == "owner" else None,
               "catalog": models.catalog(),
               "models": models.usage(user["id"], self.since("five_hour"), self.since("seven_day"))}
        if not self.snap:
            return out
        for w in WINDOWS:
            cap, used = user[CAPS[w]], self.used(user["id"], w)
            resets = self.snap[w]["resets"]
            plan = self.snap[w]["pct"] if not resets or resets > time.time() else 0.0
            # The plan itself can run out before the account's share does.
            left = max(0.0, min(cap - used, 100 - plan))
            out["windows"][w] = {"cap": cap, "used": round(used, 2), "left": round(left, 2),
                                 "plan": plan, "resets": resets}
        return out

    def blocked(self, user):
        """Why this account may not use Claude now, or None."""
        if self.account["signed_in"] is False:
            return "Claude is not signed in on the server yet."
        if not self.snap or time.time() - self.at > STALE:
            return "The plan's limits can't be read right now, so nothing was sent. Try again in a minute."
        for w, v in self.view(user)["windows"].items():
            if v["left"] <= 0:
                who = "The whole plan's" if v["plan"] >= 100 else "Your"
                when = f" It resets {time.strftime('%a %H:%M', time.localtime(v['resets']))} (server time)." if v["resets"] else ""
                return f"{who} {LABEL[w]} limit is used up.{when}"
        return None

    async def check(self, user):
        await self.refresh(max_age=60)
        return self.blocked(user)

    # ---- turns ---------------------------------------------------------------------------

    async def begin(self, turn, user_id):
        # Read first, so what others used until now is not put on this turn.
        await self.refresh(max_age=5)
        self.active[turn] = user_id

    async def end(self, turn):
        """Take the closing reading; returns what the turn used per window."""
        try:
            await asyncio.sleep(SETTLE)
            await self.refresh()
        finally:
            self.active.pop(turn, None)
        return {r["win"]: round(r["s"], 2) for r in
                db.all("SELECT win, SUM(pct) AS s FROM charges WHERE turn=? GROUP BY win", turn)}

    def end_soon(self, turn):
        """For short work outside a session, whose caller shouldn't wait for the closing reading."""
        task = asyncio.create_task(self.end(turn))
        self.closing.add(task)
        task.add_done_callback(self.closing.discard)

    async def watch(self):
        """While turns run, keep reading and stop accounts that went over."""
        while True:
            await asyncio.sleep(TICK)
            if not self.active:
                continue
            await self.refresh(max_age=TICK / 2)
            for user_id in set(self.active.values()):
                user = db.one("SELECT * FROM users WHERE id=? AND active=1", user_id)
                reason = self.blocked(user) if user else "This account was removed."
                if reason and self.over:
                    await self.over(user_id, reason)

    def broadcast(self):
        for user_id in hub.users():
            user = db.one("SELECT * FROM users WHERE id=? AND active=1", user_id)
            if user:
                hub.send(user_id, {"t": "limits", "limits": self.view(user)})


meter = Meter()
