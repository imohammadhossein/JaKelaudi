"""Which models the connected Claude account can use, and how much each account used of each."""
import re
import time

from . import db

# Only these are offered, each in its newest version: Claude Code's aliases always point at the newest one.
FAMILIES = ("haiku", "sonnet", "opus")
# US dollars per million tokens (input, output), from Anthropic's price list, December 2026. Only Auto reads them, to
# weigh how fast each model uses the plan up; the page doesn't show them.
PRICES = {"haiku": (0.10, 0.50), "sonnet": (2, 10), "opus": (4, 20)}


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
    return [{**newest[f], "price": PRICES[f]} for f in FAMILIES if f in newest]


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


def usage(user_id, since):
    """Per model since then: how often it was used, the tokens, and what they would cost."""
    rows = db.all("SELECT model, COUNT(*) AS calls, SUM(input+output+cache_read+cache_write) AS tokens, SUM(cost) AS cost "
                  "FROM usage WHERE user_id=? AND ts>=? GROUP BY model", user_id, since)
    return {r["model"]: {"calls": r["calls"], "tokens": r["tokens"], "cost": round(r["cost"], 4)} for r in rows}
