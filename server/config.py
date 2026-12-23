"""Paths and process environment."""
import os
import shutil
from pathlib import Path

import claude_agent_sdk

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("JAK_DATA", ROOT / "data"))
WORKSPACES = Path(os.environ.get("JAK_WORKSPACES", ROOT / "workspaces"))
USERS_FILE = Path(os.environ.get("JAK_USERS", ROOT / "users.json"))  # accounts, keys and limits; the app only reads it
# Attachments are kept in a temporary folder (the service's own /tmp, emptied when it restarts), and deleted after
# FILES_KEEP seconds, sent or not.
FILES = Path(os.environ.get("JAK_FILES", "/tmp/jakelaudi-files"))
FILES_KEEP = int(os.environ.get("JAK_FILES_KEEP", 24 * 3600))
# The helper, the light models that rewrite each message, pick models, translate replies and review Claude's actions,
# runs on OpenRouter with the key in this file (next to the accounts file, owned by root). Without a key it runs on
# Claude Haiku, which counts toward the limits.
HELPER_KEY_FILE = Path(os.environ.get("JAK_HELPER_KEY", USERS_FILE.parent / "openrouter.key"))
HELPER_URL = os.environ.get("JAK_HELPER_URL", "https://openrouter.ai/api/v1").rstrip("/")
# Chosen by testing the helper's jobs on real requests: both were right in all of them, and cost less than Haiku.
HELPER_MODEL = os.environ.get("JAK_HELPER_MODEL", "google/gemma-4-26b-a4b-it")  # rewrites, translations, Auto
REVIEW_MODEL = os.environ.get("JAK_REVIEW_MODEL", "mistralai/mistral-5-nano")  # allows or refuses Claude's actions
WEB = ROOT / "web"
# Coding sessions on other servers, over SSH. The app never connects to this machine itself, nor to private networks,
# unless this says so: "private" allows private network addresses (10.x, 192.168.x and the like). "local", which also
# allows this machine, is for tests only.
SSH_ALLOW = {w.strip() for w in os.environ.get("JAK_SSH_ALLOW", "").split(",") if w.strip()}
SSH_IDLE = int(os.environ.get("JAK_SSH_IDLE", 15 * 60))  # an unused connection closes after this many seconds

# The Claude Code that ships with the SDK, so the two always fit together.
_bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
CLAUDE_BIN = os.environ.get("JAK_CLAUDE_BIN") or (_bundled if _bundled.exists() else shutil.which("claude"))

# Started from inside another Claude session, this process inherits that session's private
# variables. The app must not act as that session or use its sign-in.
if os.environ.get("CLAUDECODE"):
    os.environ.pop("ANTHROPIC_BASE_URL", None)
    for _k in [k for k in os.environ if k.startswith("CLAUDE") or k == "AI_AGENT"]:
        os.environ.pop(_k)

DATA.mkdir(parents=True, exist_ok=True)
os.chmod(DATA, 0o700)
WORKSPACES.mkdir(parents=True, exist_ok=True)
