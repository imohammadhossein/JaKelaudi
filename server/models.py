"""Which models the connected Claude account can use, what they cost, and how much each account used of each."""
import re
import time
from collections import defaultdict

from . import db

# Only these are offered, each in its newest version: Claude Code's aliases always point at the newest one.
FAMILIES = ("haiku", "sonnet", "opus")
# US dollars per million tokens (input, output), from Anthropic's price list, December 2026. A Claude plan is not
# billed by these, but they show how fast each model uses the plan up.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2, 10), "claude-opus-5-5": (4, 20)}


def base_id(model):
    """claude-haiku-4-5-20251001 and claude-opus-4-6[1m] without the date and context marks."""
    return re.sub(r"(-\d{8})?(\[\w+\])?$", "", model or "")


def store(listed):
    """Keep what Claude Code says this sign-in may use."""
    rows = []
    for m in listed or []:
        if not m.get("value") or m["value"] == "default":
            continue
        name = m.get("displayName") or m["value"]
        # With an API key the description also holds the full name and the price.
        about = [p for p in (m.get("description") or "").split(" · ") if "$" not in p]
        if len(about) > 1 and about[0].startswith(name):
            name = about.pop(0)
        rows.append({"value": m["value"], "id": base_id(m.get("resolvedModel") or m["value"]), "name": name,
                     "about": " · ".join(about), "older": bool(m.get("overflow"))})
    if rows and rows != db.setting("models"):
        db.set_setting("models", rows)


def family(m):
    return next((f for f in FAMILIES if m["value"] == f or f"-{f}-" in f"-{m['id']}-"), None)


def catalog():
    """The newest Haiku, Sonnet and Opus this sign-in may use, cheapest first. Older versions and other models are left out."""
    newest = {}
    for m in db.setting("models") or []:
        f = family(m)
        # The bare alias ("opus") is the newest version; with an API key the list may name full ids instead.
        if f and not m["older"] and (f not in newest or m["value"] == f):
            newest[f] = m
    rows = [{**m, "price": PRICES.get(m["id"])} for m in newest.values()]
    rows.sort(key=lambda m: sum(m["price"]) if m["price"] else FAMILIES.index(family(m)) + 1e6)
    return rows


def find(value):
    return next((m for m in catalog() if m["value"] == value or m["id"] == base_id(value)), None)


def name_of(model):
    m = find(model)
    return m["name"] if m else model


# ---- use per account ---------------------------------------------------------------------

COUNTS = {"inputTokens": "input", "outputTokens": "output", "cacheReadInputTokens": "cache_read", "cacheCreationInputTokens": "cache_write", "costUSD": "cost"}


def record(user_id, session_id, turn, model_usage, before=None):
    """Add what Claude Code reported. `before` is the session's earlier running total, which is taken off."""
    for model, now in (model_usage or {}).items():
        old = (before or {}).get(model) or {}
        if (now.get("costUSD") or 0) < (old.get("costUSD") or 0):
            old = {}  # the session's count started over
        row = {col: max(0, (now.get(k) or 0) - (old.get(k) or 0)) for k, col in COUNTS.items()}
        if any(row.values()):
            add(user_id, session_id, turn, base_id(now.get("canonicalModel") or model), "claude", **row)


def record_stopped(user_id, session_id, turn, model):
    """Claude reports no tokens for a call that was cut off, but it did use the plan: note which model it was."""
    model = (find(model) or {}).get("id") or base_id(model)
    if model and not db.one("SELECT 1 FROM usage WHERE turn=? AND model=?", turn, model):
        add(user_id, session_id, turn, model, "claude")


def add(user_id, session_id, turn, model, source, input=0, output=0, cache_read=0, cache_write=0, cost=0.0):
    db.run("INSERT INTO usage(user_id,session_id,turn,model,source,input,output,cache_read,cache_write,cost,ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           user_id, session_id, turn, model, source, input, output, cache_read, cache_write, cost or 0, time.time())


def usage(user_id, since_5h, since_7d):
    """Per model: share of each limit, tokens and price this week.

    Claude reports one meter for all models, so a turn's share is split between its models by what they cost.
    """
    rows = db.all("SELECT * FROM usage WHERE user_id=? AND ts>=? ORDER BY id", user_id, min(since_5h, since_7d))
    cost = defaultdict(float)
    for r in rows:
        # A cut-off call has no tokens. It is the coding model's, next to which the helper's use is tiny.
        r["weight"] = 0 if r["source"] != "claude" else r["cost"] if r["input"] + r["output"] else 1000
        cost[r["turn"]] += r["weight"]
    charged = {(c["turn"], c["win"]): c["s"] for c in db.all(
        "SELECT turn, win, SUM(pct) AS s FROM charges WHERE user_id=? AND ts>=? GROUP BY turn, win", user_id, min(since_5h, since_7d))}
    out = {}
    for r in rows:
        u = out.setdefault(r["model"], {"source": r["source"], "five_hour": 0.0, "seven_day": 0.0, "tokens": 0, "cost": 0.0})
        part = r["weight"] / cost[r["turn"]] if cost[r["turn"]] else 0
        for win, since in (("five_hour", since_5h), ("seven_day", since_7d)):
            if r["ts"] >= since:
                u[win] += charged.get((r["turn"], win), 0) * part
        if r["ts"] >= since_7d:
            u["tokens"] += r["input"] + r["output"] + r["cache_read"] + r["cache_write"]
            u["cost"] += r["cost"]
    for u in out.values():
        u.update(five_hour=round(u["five_hour"], 2), seven_day=round(u["seven_day"], 2), cost=round(u["cost"], 4))
    return out
