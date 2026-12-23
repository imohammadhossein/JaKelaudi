"""A stand-in for the Anthropic API and for an OpenAI-compatible one, so the real `claude` can be
tested without an account. It follows a script chosen by words in the prompt."""
import asyncio
import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
calls = []         # to the Anthropic side: these use the plan
router_calls = []  # to the OpenRouter side: billed to its key, not the plan

SUMMARY = """Done. `hello.py` prints a greeting, and I ran it to check.

| File | Change |
|---|---|
| `hello.py` | New, 4 lines |

Run it with:

```bash
python3 hello.py
```"""
THOUGHT = """**Weighing the request**

The person wants a short, clear answer. I'll check what the project already has before suggesting anything, \
so the answer fits it. Then I'll keep the reply brief and point to the one file that matters."""
DRAFT = "Create `hello.py` in this project. It should print a greeting for the name given as the first argument, and default to \"world\" when there is none. Run it once to confirm it works."


def pretend(text):
    """A stand-in translation: every word of three letters or more spelled backwards."""
    return re.sub(r"[^\W\d_]{3,}", lambda m: m[0][::-1], text)


def written(body):
    """All the text of a request's messages."""
    out = []
    for m in body["messages"]:
        parts = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        out += [p.get("text", "") for p in parts if p.get("type") == "text"]
    return "\n".join(out)


def between(text, tag):
    return text.split(f"<{tag}>\n")[-1].split(f"\n</{tag}>")[0]


def blocks_for(body):
    system = json.dumps(body.get("system", ""))
    if "Language: <the language the person wrote in" in system:  # the rewriter
        request = between(written(body), "request")
        if re.search("[\u0600-\u06ff]", request) or "plz" in request:  # rewritten; scripted words pass through as they are
            return [("text", "Language: %s\n---\n%s" % ("Persian" if re.search("[\u0600-\u06ff]", request) else "English", DRAFT))]
        if "LONGWINDED" in request:  # does the task instead of rewriting it
            return [("text", "Language: English\n---\n" + "Here is everything. " * 200)]
        return [("text", "Language: English\n---\n" + request)]
    if "You are the safety reviewer" in system:
        text = written(body)
        request, action = between(text, "request"), between(text, "action")
        if "NOPE" in request:
            return [("text", "The request does not ask for this.\nDENY: the request does not ask for " + action.splitlines()[0][:60])]
        if "MUMBLE" in request:
            return [("text", "I suppose that is fine")]
        return [("text", "ALLOW: part of the request")]
    if "You translate a reply" in system:
        language = system.split("You translate a reply from an AI assistant into ")[1].split(",")[0]
        text = json.loads(json.dumps(body["messages"]).split("<reply>\\n")[-1].split("\\n</reply>")[0].join('""'))
        if "ECHO" in text:  # a model that sends the reply back as it was
            return [("text", text)]
        return [("text", f"(in {language}) {pretend(text)}")]
    if "You pick the model" in system:
        task = json.dumps(body["messages"]).split("<task>")[1]
        if "GARBLED" in task:
            return [("text", "I would say the big one")]
        return [("text", 'Sure:\n%s | %s' % (("a hard bug across files", "opus") if "HARD" in task else ("a small, clear task", "haiku")))]
    messages = body["messages"]
    if not body.get("tools"):
        return [("text", "ok")]
    # The latest typed prompt, and how many tool results came after it.
    prompt, results = "", 0
    for m in messages:
        parts = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        if m["role"] != "user":
            continue
        results += sum(p["type"] == "tool_result" for p in parts)
        # After a stop, the next prompt arrives in the same message as the tool result.
        typed = [p["text"] for p in parts if p["type"] == "text" and not p["text"].startswith(("<system-reminder>", "[Image: source:"))]
        if typed:
            prompt, results = typed[-1], 0
    if "QUESTION" in prompt:
        if not results:
            return [("tool", "AskUserQuestion", {"questions": [{"question": "Which database should I use?", "header": "Database", "multiSelect": False,
                     "options": [{"label": "SQLite", "description": "One file, nothing to run"}, {"label": "PostgreSQL", "description": "A separate server"}]}]})]
        return [("text", "The tool said: " + json.dumps(messages[-1]["content"])[:600])]
    if "LOOK" in prompt:
        kinds = [p["type"] + ":" + p["source"]["media_type"] for m in messages if isinstance(m["content"], list) for p in m["content"] if p["type"] == "image"]
        return [("text", f"Images: {kinds}. Prompt: {prompt}")]
    if "DANGER" in prompt:  # tries what the safety rules refuse, then reports
        steps = [("Bash", {"command": "sudo reboot", "description": "Restart"}), ("Read", {"file_path": "$DATA/../users.json"}),
                 ("Bash", {"command": "rm -rf ~", "description": "Clean up"})]
        return [("tool", *steps[results])] if results < len(steps) else [("text", "Everything I tried was refused.")]
    if "REMOTE" in prompt:  # works on another server over SSH, then tries what is refused there and here
        steps = [("mcp__remote__Write", {"file_path": "hello.sh", "content": "#!/bin/sh\necho \"hello from $(uname -s)\"\n"}),
                 ("mcp__remote__Bash", {"command": "sh hello.sh && pwd", "description": "Run it"}),
                 ("mcp__remote__Read", {"file_path": "hello.sh"}),
                 ("mcp__remote__Bash", {"command": "sudo reboot", "description": "Restart"}),
                 ("Read", {"file_path": "/etc/hostname"}),
                 ("mcp__remote__Read", {"file_path": "~/.ssh/id_ed25519"})]
        return [("tool", *steps[results])] if results < len(steps) else [("text", "Done on the other server.")]
    if "SLOW" in prompt:
        return [("slow", "word " * 400)]
    if "THINK" in prompt:  # reasons first, in a summary that streams, then answers
        return [("thinking", THOUGHT), ("text", "Here is the answer, after thinking it through.")]
    if "PONDER" in prompt:  # reasons before every step
        steps = [("Glob", {"pattern": "*.py"}), ("Bash", {"command": "ls", "description": "List the files"}), ("Glob", {"pattern": "*.md"})]
        return [("thinking", f"**Step {results + 1}**\n\n" + THOUGHT), ("tool", *steps[results]) if results < len(steps) else ("text", "Pondered.")]
    if "REMEMBER" in prompt:
        return [("text", f"I can see {sum(m['role'] == 'user' for m in messages)} user messages.")]
    code = 'import sys\n\nname = sys.argv[1] if len(sys.argv) > 1 else "world"\nprint(f"Hello, {name}!")\n'
    script = [
        [("text", "I'll create the script, then run it once to check."), ("tool", "Write", {"file_path": "$CWD/hello.py", "content": code})],
        [("tool", "Bash", {"command": "python3 hello.py && rm -f nothing-here", "description": "Run the new script"})],
        [("text", SUMMARY)],
    ]
    return script[min(results, 2)]


@app.post("/v1/messages")
async def messages(request: Request):
    body = await request.json()
    calls.append(body)
    blocks = blocks_for(body)
    n = len(calls)
    text = json.dumps(body.get("system", "")) + json.dumps(body["messages"])
    cwd = ""
    for mark in ("Primary working directory: ", "Working directory: "):
        if mark in text:
            cwd = text.split(mark)[1].split("\\n")[0].split("\\\\n")[0].strip()
            break
    tool = any(b[0] == "tool" for b in blocks)
    usage = {"input_tokens": 1200, "output_tokens": 150, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    head = {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
    if not body.get("stream"):
        return JSONResponse({**head, "content": [{"type": "text", "text": b[1]} for b in blocks if b[0] not in ("tool", "thinking")], "stop_reason": "end_turn"})

    async def stream():
        def ev(kind, **data):
            return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"
        yield ev("message_start", message=head)
        for i, b in enumerate(blocks):
            if b[0] == "tool":
                yield ev("content_block_start", index=i, content_block={"type": "tool_use", "id": f"toolu_{n}_{i}", "name": b[1], "input": {}})
                data = cwd.split("/workspaces/")[0] + "/data"
                yield ev("content_block_delta", index=i, delta={"type": "input_json_delta", "partial_json": json.dumps(b[2]).replace("$CWD", cwd).replace("$DATA", data)})
            elif b[0] == "thinking":
                yield ev("content_block_start", index=i, content_block={"type": "thinking", "thinking": "", "signature": ""})
                for j in range(0, len(b[1]), 6):
                    yield ev("content_block_delta", index=i, delta={"type": "thinking_delta", "thinking": b[1][j:j + 6]})
                    await asyncio.sleep(0.06)
                yield ev("content_block_delta", index=i, delta={"type": "signature_delta", "signature": "stub-signature"})
            else:
                yield ev("content_block_start", index=i, content_block={"type": "text", "text": ""})
                for j in range(0, len(b[1]), 12):
                    yield ev("content_block_delta", index=i, delta={"type": "text_delta", "text": b[1][j:j + 12]})
                    await asyncio.sleep(0.1 if b[0] == "slow" else 0.01)
            yield ev("content_block_stop", index=i)
        yield ev("message_delta", delta={"stop_reason": "tool_use" if tool else "end_turn", "stop_sequence": None}, usage={"output_tokens": 150})
        yield ev("message_stop")
    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/calls")
async def what_was_asked():
    """For tests: the model and the thinking settings of recent requests."""
    return [{"model": c.get("model"), "thinking": c.get("thinking"), "tools": [t.get("name") for t in c.get("tools") or []]} for c in calls[-200:]]


@app.post("/v1/messages/count_tokens")
async def count():
    return {"input_tokens": 1200}


@app.post("/router/chat/completions")
async def router(request: Request):
    if request.headers.get("authorization") != "Bearer sk-or-test":
        return JSONResponse({"error": {"message": "No auth credentials found", "code": 401}}, 401)
    body = await request.json()
    router_calls.append(body)
    system = "".join(m["content"] for m in body["messages"] if m["role"] == "system")
    said = "".join(b[1] for b in blocks_for({"system": system, "messages": [m for m in body["messages"] if m["role"] != "system"]}) if b[0] != "tool")

    async def stream():
        yield ": OPENROUTER PROCESSING\n\n"
        for j in range(0, len(said), 10):
            yield "data: " + json.dumps({"choices": [{"delta": {"content": said[j:j + 10]}}]}) + "\n\n"
        yield "data: " + json.dumps({"model": "tiny/model-2026", "choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0012}}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/router/models")
async def router_models():
    def m(id_, p, c, **kw):
        return {"id": id_, "name": id_.upper(), "context_length": 131072, "pricing": {"prompt": p, "completion": c}, "architecture": {"output_modalities": ["text"]}, **kw}
    return {"data": [m("dear/model", "0.00001", "0.00005"), m("tiny/model", "0.00000002", "0.00000003", name="Tiny Labs: Tiny Model"), m("gift/model:free", "0", "0"), m("mid/model", "0.000001", "0.000002"),
                     m("late/model:batch", "0.00000001", "0.00000001"), m("router/any", "-1", "-1"), m("small/context", "0.00000001", "0.00000001", context_length=8192),
                     m("sings/model", "0", "0", architecture={"output_modalities": ["text", "audio"]}), {"id": "broken/model"}]}
