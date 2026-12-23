"""Sessions: one Claude Code process per open session, driven through the Agent SDK.

A coding session works in a project folder with Claude Code's tools (tools.py). A session on another server works there
over SSH, with tools that act on that server instead (remote.py). A chat session is a conversation: it can read its
attachments and search the web, and nothing else."""
import asyncio
import json
import logging
import re
import time
import uuid
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, PermissionResultAllow, PermissionResultDeny,
    RateLimitEvent, ResultMessage, StreamEvent, SystemMessage, TextBlock, ThinkingBlock, ToolResultBlock,
    ToolUseBlock, UserMessage,
)

from . import db, files, guard, helper, models, tools
from . import remote as ssh
from .config import CLAUDE_BIN, SSH_IDLE, WORKSPACES
from .hub import hub
from .meter import meter

log = logging.getLogger("jak.runner")
IDLE_CLOSE = 15 * 60
MODES = ("default", "plan")  # fixed: every action is reviewed; Claude may plan on its own, which changes nothing
# Repositories' own hooks run commands, and nobody may turn the permission checks off.
SAFE_SETTINGS = json.dumps({"disableAllHooks": True, "permissions": {"disableBypassPermissionsMode": "disable"}})
REFUSED = ("Refused by this server's safety rules: {why} These rules are fixed: nobody can lift them, the person included. "
           "Don't try another way to do it; tell the person what was refused and why.")
REVIEWED = ("Refused by the reviewer, who approves actions in the person's place: {why} Nobody else can allow it, so don't "
            "try the same thing another way. Go on with what is allowed, or tell the person what you could not do and why.")
REWRITE_LIMIT = 8000  # longer messages go to Claude as they were written
RESULT_LIMIT = 20_000
REMOTE_PROMPT = """# Working on another server
In this session you work on {target}, a server of {name}'s, reached over SSH. The project folder there is {folder}. \
Your file and command tools act on that server: mcp__remote__Bash, mcp__remote__Read, mcp__remote__Write, \
mcp__remote__Edit, mcp__remote__Glob and mcp__remote__Grep. Use them as you would use Bash, Read, Write, Edit, Glob \
and Grep. The built-in Read tool only opens files attached to messages; nothing else on the machine you run on is part \
of the work. Commands run as {user} without a terminal, so use ones that don't wait for input: no password prompts, \
editors or pagers (use flags like -y and --no-pager). Each command starts in the project folder. A reviewer checks \
every action before it runs, and fixed safety rules refuse dangerous ones; when something is refused, don't try \
another way to do it."""
CHAT_PROMPT = """You are Claude, made by Anthropic, chatting with {name} through a web app called JaKelaudi. \
This is an ordinary conversation, not a coding project: answer directly and conversationally, in the language the \
person writes in, and use Markdown where it helps. You can search the web and fetch pages when a question needs \
current or specific information, and read files the person attaches. You cannot run commands or change files."""


def clip(text, n=RESULT_LIMIT):
    return text if len(text) <= n else text[:n] + f"\n… {len(text) - n:,} more characters not shown"


def result_text(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return clip(content)
    return clip("\n".join(p.get("text") or f"[{p.get('type', 'content')}]" for p in content if isinstance(p, dict)))


class Live:
    """The running side of one coding session."""

    def __init__(self, session):
        self.sid, self.uid, self.kind = session["id"], session["user_id"], session.get("kind") or "code"
        self.client = None
        self.task = None
        self.ready = None
        self.stop = asyncio.Event()
        self.turn = None          # id of the running turn
        self.started = 0
        self.spoke = False        # this turn produced visible text
        self.thinking_since = None  # when Claude started the thinking block that is streaming now
        self.stopped = False      # the person (or the limit) stopped this turn
        self.asked = False        # this turn reached Claude
        self.queue = []           # message rows waiting for the running turn
        self.pending = {}         # message id -> (future, context, input)
        self.tools = {}           # tool_use id -> message id
        self.blocked = {}         # tool_use id -> why the safety rules refused it
        self.refused = {}         # tool_use id -> why the reviewer refused it
        self.request = ""         # this turn's message, as Claude got it: what the reviewer checks actions against
        self.said = ""            # what Claude last said in this turn, which explains its next action
        self.translations = {}    # turn -> translations still running
        self.translating = asyncio.Semaphore(2)
        self.tool_kind = tools.kind_of(session)
        self.off = tools.off_of(session)  # tool groups switched off, as the running process has them
        self.commands = tools.commands(self.tool_kind)
        self.hidden = set()       # Claude Code's commands that aren't for this app
        self.stderr = []
        self.last_used = time.time()
        self.lock = asyncio.Lock()
        self.prompts = {}         # message id -> (future, kind): the person's answer to a card about the SSH connection
        target = json.loads(session.get("remote") or "null")
        self.remote = ssh.Remote(self, target) if target and self.kind == "code" else None

    # ---- events --------------------------------------------------------------------------

    def emit(self, event):
        hub.send(self.uid, {"sid": self.sid, **event})

    def add(self, type_, **data):
        msg = db.add_message(self.sid, type_, data)
        self.emit({"t": "message", "message": msg})
        return msg

    def patch(self, message_id, **changes):
        msg = db.patch_message(message_id, **changes)
        if msg:
            self.emit({"t": "message", "message": msg})

    def set(self, **fields):
        for k, v in fields.items():
            db.run(f"UPDATE sessions SET {k}=? WHERE id=?", v, self.sid)
        self.emit({"t": "session", "session": db.one("SELECT * FROM sessions WHERE id=?", self.sid)})

    # ---- sending -------------------------------------------------------------------------

    async def send(self, text, attached=()):
        self.last_used = time.time()
        files.attach(self.sid, attached)
        data = {"text": text, "files": [files.public(r) for r in attached]}
        if self.turn:
            self.queue.append(self.add("user", **data, queued=True))
            return
        await self.start(self.add("user", **data))

    async def start(self, msg):
        text, attached = msg["text"], files.rows_of(f["id"] for f in msg.get("files") or [])
        # Claim the turn before the first await, so a second message queues behind it.
        self.turn, self.started, self.spoke, self.stopped, self.asked = uuid.uuid4().hex, time.time(), False, False, False
        self.request, self.said = text, ""
        self.set(status="running")
        try:
            async with self.lock:
                s = db.one("SELECT * FROM sessions WHERE id=?", self.sid)
                model = s["model"]
                if self.client and self.off != tools.off_of(s):
                    self.off = tools.off_of(s)
                    await self.close()  # Claude gets its tools when it starts; it goes on with the same conversation
                if model != "auto" and models.catalog() and not models.find(model):
                    model = "auto"  # picked when older models were still offered: only the newest are used now
                    self.set(model=model)
                if model != "auto":
                    await self.use(model)
                # The rewrite needs no Claude process, so it runs while the process starts.
                _, _, text = await asyncio.gather(self.connect(), meter.begin(self.turn, self.uid), self.reword(msg))
                self.request = text
                if (m := re.match(r"\s*/([\w:-]+)(\s|$)", text)) and m[1] in self.hidden:
                    self.add("notice", level="error", text=f"/{m[1]} isn't available here. Type / to see the commands that are.")
                    return self.finish()
                if model == "auto" and not self.stopped:
                    await self.choose(text, attached)
            if self.remote and not self.stopped:
                await self.remote.ensure()  # may ask the person to trust the server or to choose their key
            if self.stopped:  # stopped while still starting
                return self.finish()
            content = await asyncio.to_thread(files.content, text, attached)
            self.asked = True
            await self.client.query(content if isinstance(content, str) else self.one(content))
        except ssh.RemoteError as e:
            if not self.stopped:
                self.add("notice", level="error", text=str(e))
            self.finish()
        except Exception as e:
            log.warning("session %s failed to start: %r", self.sid, e)
            self.add("notice", level="error", text=f"Claude did not start: {self.explain(e)}")
            self.finish()

    async def reword(self, msg):
        """Every message is rewritten as a clear English prompt before Claude reads it, quietly: the page keeps the
        person's own words, and replies come back in their language."""
        text = msg["text"]
        if not text.strip() or len(text) > REWRITE_LIMIT or (self.kind == "code" and text.lstrip().startswith("/")):
            return text  # nothing to rewrite, too long to rewrite well, or a command for Claude Code itself
        try:
            language, prompt = await helper.rewrite(text, self.uid, self.sid, self.turn, self.kind, skip=msg["id"])
        except Exception as e:
            log.warning("session %s: message sent as written, the rewrite failed: %r", self.sid, e)
            return text
        self.patch(msg["id"], sent=prompt)
        lang = helper.language_name(language or "")
        current = (db.one("SELECT lang FROM sessions WHERE id=?", self.sid) or {}).get("lang") or ""
        if lang and lang.lower() != "english" and lang != current:
            self.set(lang=lang)  # replies are shown in the person's language
        elif lang.lower() == "english" and current and len(text.split()) >= 4:
            self.set(lang="")  # a real English message, not an "ok": replies stay as Claude wrote them
        return prompt

    @staticmethod
    async def one(content):
        yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}

    async def use(self, model):
        s = db.one("SELECT used_model FROM sessions WHERE id=?", self.sid)
        if model != s["used_model"]:
            if self.client:
                await self.client.set_model(model)
            self.set(used_model=model)

    async def choose(self, text, attached):
        """Automatic mode: the helper picks the model for this message."""
        self.emit({"t": "choosing"})
        used = db.one("SELECT used_model FROM sessions WHERE id=?", self.sid)["used_model"]
        choice = await helper.choose(text, [r["name"] for r in attached], used, self.uid, self.sid, self.turn, self.kind)
        if not self.stopped:
            model = choice["model"]
            await self.use(model)
            self.add("model", model=model, name=models.name_of(model) if model else "Claude's default", why=choice["why"])

    def explain(self, e):
        tail = "\n".join(self.stderr[-8:]).strip()
        return f"{e}\n{tail}" if tail else str(e)

    async def connect(self):
        if self.client:
            return
        self.stop.clear()
        self.ready = asyncio.get_running_loop().create_future()
        self.task = asyncio.create_task(self.run())
        await self.ready

    async def run(self):
        """Owns the process. The SDK needs connect and disconnect in the same task."""
        s = db.one("SELECT * FROM sessions WHERE id=?", self.sid)
        self.stderr = []
        # Reading is allowed in the chat's folders without asking; anywhere else it is refused in ask().
        user = db.one("SELECT name, display FROM users WHERE id=?", self.uid) or {}
        self.off = tools.off_of(s)
        offered = tools.names(self.tool_kind, self.off)
        if self.kind == "chat":
            setup = dict(system_prompt=CHAT_PROMPT.format(name=user.get("display") or user.get("name") or "a person"),
                         tools=offered, allowed_tools=[t for t in offered if t != "Read"], setting_sources=[])
        elif self.remote:
            # Nothing on this machine is part of the work: no project settings, and the working folder line is left out.
            t = self.remote.t
            append = REMOTE_PROMPT.format(target=self.remote.name, name=user.get("display") or user.get("name") or "the person",
                                          folder=t["folder"], user=t["user"])
            setup = dict(system_prompt={"type": "preset", "preset": "claude_code", "append": append, "exclude_dynamic_sections": True},
                         tools=[t for t in offered if not ssh.is_remote_tool(t)], mcp_servers={"remote": self.remote.server}, setting_sources=[],
                         disallowed_tools=[t for t in tools.names(self.tool_kind) if t not in offered])
        else:
            setup = dict(system_prompt={"type": "preset", "preset": "claude_code"}, tools=offered,
                         setting_sources=["user", "project", "local"])
        options = ClaudeAgentOptions(
            cli_path=CLAUDE_BIN, cwd=s["cwd"], resume=s["claude_id"], model=s["used_model"], add_dirs=[files.folder(self.sid)],
            permission_mode="default", settings=SAFE_SETTINGS,
            # A session on another server may have to connect again in the middle of a turn, and the person answers for that.
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[self.screen], on_failure="block",
                                              timeout=2 * ssh.ASK_SECONDS + 300 if self.remote else None)]},
            # Claude's reasoning comes back as a readable summary, shown while it thinks. It costs the same either way.
            thinking={"type": "adaptive", "display": "summarized"},
            include_partial_messages=True, can_use_tool=self.ask, stderr=self.stderr.append, **setup,
        )
        error = None
        try:
            Path(s["cwd"]).mkdir(parents=True, exist_ok=True)
            async with ClaudeSDKClient(options) as client:
                info = await client.get_server_info() or {}
                models.store(info.get("models"))
                self.commands = tools.commands(self.tool_kind, info.get("commands") or [])
                self.hidden = tools.hidden(self.tool_kind, info.get("commands") or [])
                self.emit({"t": "commands", "commands": self.commands})
                self.client = client
                self.ready.set_result(None)
                reader = asyncio.create_task(self.read(client))
                stopper = asyncio.create_task(self.stop.wait())
                await asyncio.wait({reader, stopper}, return_when=asyncio.FIRST_COMPLETED)
                if reader.done() and not self.stop.is_set():
                    error = reader.exception() or RuntimeError("the Claude process ended")
                for t in (reader, stopper):
                    t.cancel()
                await asyncio.gather(reader, stopper, return_exceptions=True)
        except Exception as e:
            error = e
        finally:
            self.client = None
            self.expire()
        if not self.ready.done():
            self.ready.set_exception(error or RuntimeError("stopped"))
        elif error and not self.stop.is_set():
            log.warning("session %s ended: %r", self.sid, error)
            if self.turn:
                self.add("notice", level="error", text=f"Claude stopped unexpectedly: {self.explain(error)}")
                self.finish()

    async def interrupt(self, reason=None):
        self.stopped = True
        self.expire()
        for msg in self.queue:
            self.patch(msg["id"], queued=False, unsent=True)
        self.queue.clear()
        if reason:
            self.add("notice", level="limit", text=f"Stopped: {reason}")
        if self.client and self.turn:
            try:
                await asyncio.wait_for(self.client.interrupt(), 10)
            except Exception as e:
                log.warning("interrupt failed, closing: %r", e)
                await self.close()
                if self.turn:
                    self.finish()

    async def close(self):
        self.stop.set()
        if self.task:
            await asyncio.wait({self.task}, timeout=15)

    # ---- receiving -----------------------------------------------------------------------

    async def read(self, client):
        async for m in client.receive_messages():
            self.last_used = time.time()
            # Claude can also start a turn itself, such as when a background task finishes.
            if not self.turn and isinstance(m, (AssistantMessage, StreamEvent)):
                self.turn, self.started, self.spoke, self.stopped, self.asked = uuid.uuid4().hex, time.time(), False, False, True
                meter.active[self.turn] = self.uid
                self.set(status="running")
            self.handle(m)

    def handle(self, m):
        if isinstance(m, StreamEvent):
            delta = m.event.get("delta") or {}
            if m.parent_tool_use_id:
                return
            if m.event.get("type") == "content_block_start" and (m.event.get("content_block") or {}).get("type") == "thinking":
                self.thinking_since = time.time()
                self.emit({"t": "thinking"})
            if m.event.get("type") != "content_block_delta":
                return
            if delta.get("type") == "text_delta":
                self.emit({"t": "delta", "kind": "text", "text": delta["text"]})
            elif delta.get("type") == "thinking_delta":
                self.emit({"t": "delta", "kind": "thinking", "text": delta.get("thinking", "")})
        elif isinstance(m, AssistantMessage):
            for b in m.content:
                if isinstance(b, ToolUseBlock):
                    msg = self.add("tool", tool=b.name, input=b.input, parent=m.parent_tool_use_id, state="running")
                    self.tools[b.id] = msg["id"]
                elif m.parent_tool_use_id:
                    continue  # a subagent's own words; its tool calls are shown
                elif isinstance(b, TextBlock) and b.text.strip():
                    self.spoke, self.said = True, b.text
                    self.translate(self.add("text", text=b.text, error=m.error))
                elif isinstance(b, ThinkingBlock):
                    since, self.thinking_since = self.thinking_since, None
                    if b.thinking.strip() or since:  # how long it thought is worth showing even without the text
                        self.add("thinking", text=b.thinking.strip(), seconds=round(time.time() - since, 1) if since else None)
        elif isinstance(m, UserMessage) and isinstance(m.content, list):
            for b in m.content:
                if isinstance(b, ToolResultBlock) and b.tool_use_id in self.tools:
                    why = self.blocked.pop(b.tool_use_id, None)
                    refused = self.refused.pop(b.tool_use_id, None)
                    self.patch(self.tools.pop(b.tool_use_id), result=why or refused or result_text(b.content),
                               state="blocked" if why else "refused" if refused else "error" if b.is_error else "done")
        elif isinstance(m, SystemMessage) and m.subtype in ("init", "status"):
            fields = {}
            if m.subtype == "init" and m.data.get("session_id"):
                fields["claude_id"] = m.data["session_id"]
            mode = m.data.get("permissionMode")
            if mode in MODES:  # approving a plan leaves plan mode
                fields["mode"] = mode
            elif mode and self.client:  # nothing may loosen the checks, whatever a plan's approval asked for
                asyncio.create_task(self.client.set_permission_mode("default"))
                fields["mode"] = "default"
            if fields:
                self.set(**fields)
        elif isinstance(m, RateLimitEvent) and m.rate_limit_info.status == "rejected":
            self.add("notice", level="limit", text="Claude refused the request: the plan's limit is reached.")
        elif isinstance(m, ResultMessage):
            if not self.spoke and not self.stopped and m.result and not m.is_error:
                self.add("text", text=m.result)  # slash commands answer only here
            if m.is_error and not self.stopped and not self.spoke:
                detail = m.result or "; ".join(m.errors or []) or m.subtype
                self.add("notice", level="error", text=detail)
            self.finish(m)

    def finish(self, result=None):
        """Close the running turn, then start the next queued message."""
        turn, self.turn = self.turn, None
        for mid in self.tools.values():
            self.patch(mid, state="stopped")
        self.tools.clear()
        self.blocked.clear()
        self.refused.clear()
        cost = None
        if result:
            # Reported as a running total that survives resume, so keep the last one to subtract.
            before = db.one("SELECT cost, counted FROM sessions WHERE id=?", self.sid)
            total = result.total_cost_usd or 0
            cost = total - before["cost"] if before and total >= before["cost"] else total
            models.record(self.uid, self.sid, turn, result.model_usage, json.loads(before["counted"] or "{}") if before else None)
            db.run("UPDATE sessions SET cost=?, counted=? WHERE id=?", total, json.dumps(result.model_usage or {}), self.sid)
        if turn and (s := db.one("SELECT used_model FROM sessions WHERE id=?", self.sid)) and self.asked:
            models.record_stopped(self.uid, self.sid, turn, s["used_model"])
        msg = self.add("turn", seconds=round(time.time() - self.started, 1), cost=cost, stopped=self.stopped)
        self.set(status="idle")
        asyncio.create_task(self.settle(turn, msg["id"]))

    async def settle(self, turn, message_id):
        # Translations belong to the turn: it stays on the meter until they are done.
        await asyncio.gather(*self.translations.pop(turn, ()), return_exceptions=True)
        used = await meter.end(turn)
        self.patch(message_id, used=used)
        if self.queue and not self.turn:
            user = db.one("SELECT * FROM users WHERE id=?", self.uid)
            reason = meter.blocked(user)
            if reason:
                for msg in self.queue:
                    self.patch(msg["id"], queued=False, unsent=True)
                self.queue.clear()
                self.add("notice", level="limit", text=reason)
                return
            msg = self.queue.pop(0)
            self.patch(msg["id"], queued=False)
            await self.start(msg)

    # ---- translating replies -------------------------------------------------------------

    def translate(self, msg):
        """In a session whose person writes another language, show Claude's English replies in that language too."""
        lang = (db.one("SELECT lang FROM sessions WHERE id=?", self.sid) or {}).get("lang")
        if not lang or not self.turn or helper.foreign_script(msg["text"]):  # already in a language like the person's
            return
        self.patch(msg["id"], translating=lang)
        task = asyncio.create_task(self.translated(msg["id"], msg["text"], lang, self.turn))
        self.translations.setdefault(self.turn, set()).add(task)

    async def translated(self, message_id, text, lang, turn):
        try:
            async with self.translating:
                out = await helper.translate(text, lang, self.uid, self.sid, turn)
            self.patch(message_id, translated=out, lang=lang, translating=None)
        except Exception as e:
            log.warning("session %s: translation failed: %r", self.sid, e)
            self.patch(message_id, translating=None, untranslated=str(e)[:300] or "The helper failed.")

    # ---- permissions ---------------------------------------------------------------------

    def context(self):
        s = db.one("SELECT cwd FROM sessions WHERE id=?", self.sid)
        u = db.one("SELECT name, role FROM users WHERE id=?", self.uid) or {}
        return guard.Context(owner=u.get("role") == "owner", home=guard.resolve(WORKSPACES / u.get("name", "-")),
                             cwd=guard.resolve(s["cwd"]), files=guard.resolve(files.folder(self.sid)))

    async def check(self, tool, input_):
        """Why the safety rules refuse this call, or None. On another server its own rules apply (guard.remote_check)."""
        if why := tools.refused(tool, self.tool_kind, self.off):
            return why
        if not self.remote:
            return guard.check(tool, input_, self.context())
        if ssh.is_remote_tool(tool):
            return await self.remote.screen(tool[len(ssh.PREFIX):], input_)
        if tool == "Read" and guard.inside(guard.resolve(str(input_.get("file_path") or "/")), guard.resolve(files.folder(self.sid))):
            return None
        if tool == "Read":
            return (f"This session works on {self.remote.name}: use the mcp__remote__ tools there. Here, Read opens only "
                    "the files attached to messages.")
        return guard.check(tool, input_, self.context())

    async def screen(self, data, tool_use_id, _context):
        """Runs before every tool call, approved or not, subagents' included."""
        tool = data.get("tool_name") or ""
        why = await self.check(tool, data.get("tool_input") or {})
        if not why:
            return {}
        self.blocked[data.get("tool_use_id") or tool_use_id] = why
        log.info("session %s: refused %s: %s", self.sid, tool, why)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": REFUSED.format(why=why)}}

    async def ask(self, tool, input_, ctx):
        """Called by Claude Code whenever it wants approval. The reviewer decides in the person's place; only
        Claude's questions about what the person wants go to the person."""
        if self.kind == "chat":
            # A chat may only read its own attachments; it never asks the person about tools.
            return PermissionResultDeny(message="In a chat you can only read the attached files and search the web.")
        if why := await self.check(tool, input_):  # the hook has refused it already; this is a second lock
            self.blocked[ctx.tool_use_id] = why
            return PermissionResultDeny(message=REFUSED.format(why=why))
        if tool == "ExitPlanMode":
            # A plan changes nothing by itself, and each action in it is reviewed, so Claude goes ahead.
            self.add("ask", tool=tool, input=input_, state="auto")
            return PermissionResultAllow(updated_input=input_)
        if tool != "AskUserQuestion":
            return await self.review(tool, input_, ctx)
        future = asyncio.get_running_loop().create_future()
        msg = self.add("ask", tool=tool, input=input_, title=ctx.title, reason=ctx.decision_reason,
                       description=ctx.description, state="waiting")
        self.pending[msg["id"]] = (future, ctx, input_)
        self.set(status="waiting")
        self.mark(ctx.tool_use_id, "waiting")
        try:
            return await future
        finally:
            self.pending.pop(msg["id"], None)
            self.mark(ctx.tool_use_id, "running")
            if self.turn and not self.pending:
                self.set(status="running")

    async def review(self, tool, input_, ctx):
        """The reviewer allows or refuses the action; nobody waits for the person."""
        self.mark(ctx.tool_use_id, "reviewing")
        shown = input_
        if self.remote:
            where = self.remote.folder
            server = f"{self.remote.name} (working as {self.remote.t['user']}, whose home folder is {self.remote.info.get('home') or '~'})"
            if ssh.is_remote_tool(tool):
                # The reviewer sees full paths: "~/app/x" or "x" alone doesn't say whether it is inside the project folder.
                shown = {**input_, **{k: self.remote.path(input_[k]) for k in ("file_path", "path") if isinstance(input_.get(k), str)}}
        else:
            where, server = db.one("SELECT cwd FROM sessions WHERE id=?", self.sid)["cwd"], None
        verdict = await helper.review(tool, shown, self.request, self.said, where, self.uid, self.sid, self.turn, server)
        if ctx.tool_use_id in self.tools:
            self.patch(self.tools[ctx.tool_use_id], review=verdict, state="running" if verdict["ok"] else "refused")
        if verdict["ok"]:
            return PermissionResultAllow(updated_input=input_)
        log.info("session %s: the reviewer refused %s: %s", self.sid, tool, verdict["why"])
        self.refused[ctx.tool_use_id] = verdict["why"]
        return PermissionResultDeny(message=REVIEWED.format(why=verdict["why"]))

    def mark(self, tool_use_id, state):
        if tool_use_id in self.tools:
            self.patch(self.tools[tool_use_id], state=state)

    def decide(self, message_id, decision, answers=None, note=""):
        if message_id not in self.pending:
            return False
        future, ctx, input_ = self.pending[message_id]
        if future.done():
            return False
        if decision == "deny":
            result = PermissionResultDeny(message=note or "The user declined this action.")
        else:
            # Allowed once only: no rule is saved, so the next call is asked about and checked again.
            updated = {**input_, "answers": answers} if answers is not None else input_
            result = PermissionResultAllow(updated_input=updated)
        self.patch(message_id, state="denied" if decision == "deny" else "allowed", answers=answers, note=note)
        future.set_result(result)
        return True

    def expire(self):
        for mid, (future, _, _) in list(self.pending.items()):
            if not future.done():
                self.patch(mid, state="expired")
                future.set_result(PermissionResultDeny(message="The user stopped this turn.", interrupt=True))
        for mid, (future, _) in list(self.prompts.items()):
            if not future.done():
                self.patch(mid, state="expired")
                future.set_exception(ssh.RemoteError("Stopped."))
        if self.remote:
            for rid in list(self.remote.signing):
                self.remote.signed(rid, {"error": "the turn was stopped"})

    # ---- the other server ------------------------------------------------------------------

    async def prompt(self, kind, **data):
        """Ask the person about the SSH connection with a card in the conversation, and wait for the answer."""
        future = asyncio.get_running_loop().create_future()
        msg = self.add("ssh", kind=kind, state="waiting", **data)
        self.prompts[msg["id"]] = (future, kind)
        self.set(status="waiting")
        try:
            return await asyncio.wait_for(future, ssh.ASK_SECONDS)
        except asyncio.TimeoutError:
            self.patch(msg["id"], state="expired")
            raise ssh.RemoteError("No answer came in time, so the connection wasn't made. Send a message to try again.") from None
        finally:
            self.prompts.pop(msg["id"], None)
            if self.turn and not self.pending and not self.prompts:
                self.set(status="running")

    def answer(self, message_id, body):
        """The person's answer to a card: whether to trust the server's key, or which key of theirs to sign in with."""
        entry = self.prompts.get(message_id)
        if not entry or entry[0].done():
            return False
        future, kind = entry
        if body.get("decision") == "cancel":
            self.patch(message_id, state="cancelled")
            future.set_exception(ssh.RemoteError("Not connected." if kind == "key" else "Not connected: the server's key wasn't trusted."))
        elif kind == "hostkey":
            if body.get("decision") != "trust":
                raise ssh.RemoteError("Answer trust or cancel.")
            self.patch(message_id, state="trusted")
            future.set_result({"decision": "trust"})
        else:
            key = ssh.public_key_line(body.get("public_key"))  # raises when it can't be used
            self.patch(message_id, state="chosen", key=key.get_fingerprint("sha256"), auto=bool(body.get("auto")))
            future.set_result({"public_key": body["public_key"]})
        return True


class Runner:
    def __init__(self):
        self.live = {}
        meter.over = self.over_limit

    def get(self, session):
        if session["id"] not in self.live:
            self.live[session["id"]] = Live(session)
        return self.live[session["id"]]

    async def over_limit(self, user_id, reason):
        for live in list(self.live.values()):
            if live.uid == user_id and live.turn and not live.stopped:
                await live.interrupt(reason)

    async def drop(self, session_id):
        live = self.live.pop(session_id, None)
        if live:
            await live.interrupt()
            await live.close()
            if live.remote:
                await live.remote.close()
            if live.turn:  # closed before Claude confirmed the stop: the turn must not stay on the meter
                live.finish()

    async def sweep(self):
        """Close processes nobody has used for a while; the next message resumes the session."""
        while True:
            await asyncio.sleep(60)
            for live in list(self.live.values()):
                if live.client and not live.turn and time.time() - live.last_used > IDLE_CLOSE:
                    await live.close()
                if live.remote and live.remote.connected() and not live.turn and time.time() - live.remote.last_used > SSH_IDLE:
                    await live.remote.close()

    async def shutdown(self):
        await asyncio.gather(*(l.close() for l in self.live.values()))
        await asyncio.gather(*(l.remote.close() for l in self.live.values() if l.remote))

    @staticmethod
    def recover():
        """After a restart nothing is running any more; say so instead of showing it as busy."""
        db.run("UPDATE sessions SET mode='default' WHERE mode!='default'")  # a restarted session starts asking again
        for s in db.all("SELECT id FROM sessions WHERE status!='idle'"):
            db.add_message(s["id"], "notice", {"level": "error", "text": "The app restarted while this was running. Send a message to continue."})
            db.run("UPDATE sessions SET status='idle' WHERE id=?", s["id"])
            for m in db.messages(s["id"]):
                if m["type"] in ("ask", "ssh") and m["state"] == "waiting":
                    db.patch_message(m["id"], state="expired")
                elif m["type"] == "tool" and m["state"] in ("running", "waiting", "reviewing"):
                    db.patch_message(m["id"], state="stopped")
                elif m["type"] == "user" and m.get("queued"):
                    db.patch_message(m["id"], queued=False, unsent=True)


runner = Runner()
