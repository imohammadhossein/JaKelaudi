"""Runs the app against the stub API with made-up limits. For tests and demos only.

Usage: python -m tests.demo PORT DIRECTORY      (DIRECTORY/users.json defines the accounts)
With DIRECTORY/openrouter.key holding "sk-or-test", the helper runs on the stand-in's OpenRouter side.
Real: the app, the `claude` program, its tools and the safety rules. Made up: the model's answers, the helper's
rewrites and the reviewer's verdicts (words in the message decide them), and the limits.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

port, home = int(sys.argv[1]), Path(sys.argv[2])
os.environ.update(
    JAK_DATA=str(home / "data"), JAK_WORKSPACES=str(home / "workspaces"), JAK_USERS=str(home / "users.json"), CLAUDE_CONFIG_DIR=str(home / "claude"),
    JAK_FILES=str(home / "tmp-files"),
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port + 1}", ANTHROPIC_API_KEY="stub-key", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
    # The helper uses the stand-in's OpenAI-compatible side once DIRECTORY/openrouter.key holds "sk-or-test".
    JAK_HELPER_URL=f"http://127.0.0.1:{port + 1}/router", JAK_HELPER_MODEL="tiny/model", JAK_REVIEW_MODEL="dear/model")

import uvicorn  # noqa: E402

from server import app as web  # noqa: E402
from server import meter as m  # noqa: E402
from tests import stub_api  # noqa: E402

usage_file = home / "usage.json"
usage_file.write_text(json.dumps({"five_hour": 41.0, "seven_day": 23.0, "per_call": 0.1}))  # each call to the Anthropic side
five, seven = time.time() + 2.4 * 3600, time.time() + 4.2 * 86400


real_fetch = m.meter.fetch


async def fetch():
    from server import db
    if not db.setting("models"):
        await real_fetch()  # for the real list of models
    u = json.loads(usage_file.read_text())
    n = len(stub_api.calls)
    return ({"five_hour": {"pct": round(u["five_hour"] + n * u["per_call"], 1), "resets": five},
             "seven_day": {"pct": round(u["seven_day"] + n * u["per_call"] / 8, 1), "resets": seven}},
            {"signed_in": True, "plan": "max"})


m.meter.fetch = fetch
m.TICK = 2
stub = uvicorn.Server(uvicorn.Config(stub_api.app, port=port + 1, log_level="warning"))
threading.Thread(target=stub.run, daemon=True).start()
uvicorn.run(web.app, host="127.0.0.1", port=port, log_level="info", access_log=False)
