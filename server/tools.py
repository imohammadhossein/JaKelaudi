"""What Claude can use in a session: its tools, in groups a person can switch off, and the slash commands that make
sense in this app.

Claude Code has more tools than these. The rest are left out on purpose: they schedule jobs, message other sessions,
work in other folders, or run commands that the safety rules can't read."""
import json

SEARCH = {"id": "search", "name": "Web search", "about": "Look things up on the web", "tools": ["WebSearch"]}
PAGES = {"id": "pages", "name": "Web pages", "about": "Open and read a page from its link", "tools": ["WebFetch"]}
# fixed: a session can't work without these, so they have no switch.
GROUPS = {
    "code": [
        {"id": "files", "name": "Files", "about": "Read, search, write and edit files in the project folder", "fixed": True,
         "tools": ["Read", "Glob", "Grep", "Write", "Edit", "NotebookEdit"]},
        {"id": "ask", "name": "Plans and questions", "about": "Plan before a big change, and ask you when something is unclear", "fixed": True,
         "tools": ["AskUserQuestion", "EnterPlanMode", "ExitPlanMode"]},
        {"id": "commands", "name": "Commands", "about": "Run programs, tests and Git", "tools": ["Bash", "TaskStop"]},
        SEARCH, PAGES,
        {"id": "agents", "name": "Subagents", "about": "Hand parts of a big task to other agents; uses your limits faster", "tools": ["Task"]},
        {"id": "skills", "name": "Skills", "about": "Ready-made know-how, such as reviewing code or making charts", "tools": ["Skill"]},
    ],
    "remote": [
        # The built-in Read opens only the attachments; the work is on the other server.
        {"id": "files", "name": "Files", "about": "Read, search, write and edit files on that server", "fixed": True,
         "tools": ["Read", *(f"mcp__remote__{t}" for t in ("Read", "Glob", "Grep", "Write", "Edit"))]},
        {"id": "ask", "name": "Questions", "about": "Ask you when something is unclear", "fixed": True, "tools": ["AskUserQuestion"]},
        {"id": "commands", "name": "Commands", "about": "Run commands on that server", "tools": ["mcp__remote__Bash"]},
        SEARCH, PAGES,
    ],
    "chat": [
        {"id": "files", "name": "Attached files", "about": "Read the files you attach", "fixed": True, "tools": ["Read"]},
        SEARCH, PAGES,
    ],
}
ALIASES = {"Agent": "Task", "BashOutput": "Bash", "KillShell": "Bash", "KillBash": "Bash", "TaskOutput": "Bash", "MultiEdit": "Edit", "LS": "Glob"}
INTERNAL = {"ToolSearch", "ListMcpResourcesTool", "ReadMcpResourceTool"}  # Claude Code's own, for a project's MCP servers

# Claude Code's other commands change its settings or the model, schedule things, or need a terminal.
COMMANDS = {
    "code-review": "Look for bugs in the current changes",
    "security-review": "Look for security problems in the current changes",
    "simplify": "Tidy the changed code without changing what it does",
    "verify": "Try the last change and report whether it works",
    "run": "Start the project’s app to see it working",
    "init": "Write a CLAUDE.md that explains the project to Claude",
    "compact": "Shorten a long conversation, so it uses less of your limits",
    "context": "Show how full the conversation is",
}
FOR = {"code": tuple(COMMANDS), "remote": ("compact", "context"), "chat": ()}


def kind_of(session):
    return "chat" if session["kind"] == "chat" else "remote" if session.get("remote") else "code"


def off_of(session):
    return json.loads(session.get("tools_off") or "[]")


def clean(kind, off):
    """The groups that are switched off, without any that can't be."""
    return [g["id"] for g in GROUPS[kind] if not g.get("fixed") and g["id"] in off]


def names(kind, off=()):
    return [t for g in GROUPS[kind] if g["id"] not in off for t in g["tools"]]


def refused(tool, kind, off=()):
    """Why this tool may not be used here, or None. Claude isn't offered such tools; this is a second lock."""
    name = ALIASES.get(tool, tool)
    group = next((g for g in GROUPS[kind] if name in g["tools"]), None)
    if group:
        return f"{group['name']} is switched off for this session." if group["id"] in off else None
    return None if tool.startswith("mcp__") or tool in INTERNAL else f"The tool {tool} isn't available in this app."


def commands(kind, listed=None):
    """The commands to show: the ones above, and the project's own. listed is what Claude Code reports, once it runs."""
    base = [{"name": n, "description": COMMANDS[n]} for n in FOR[kind]]
    if listed is None:
        return base
    there = {c.get("name") for c in listed}
    return [c for c in base if c["name"] in there] + [
        {"name": c.get("name"), "description": c.get("description", "")} for c in listed if not c.get("builtin") and kind == "code"]


def hidden(kind, listed):
    """Names of Claude Code's own commands that aren't for this app. They are refused when typed."""
    return {n for c in listed if c.get("builtin") and c.get("name") not in FOR[kind] for n in (c.get("name"), *(c.get("aliases") or []))}
