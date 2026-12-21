# JaKelaudi

A web interface in front of Claude Code: chats and coding sessions in the browser, with attachments, a model chosen
for each message, and a limit on how much of the Claude plan each account may use.

It runs at https://jakelaudi.mymentora.org as the system user `claude`, which has no root rights.

## Accounts

Accounts are defined in one file on the server, `/etc/jakelaudi/users.json`. Only root can change it; the website can't.

    {
      "users": [
        {
          "user": "mh",                              what they type to sign in; also the name of their projects folder
          "name": "MH",                              shown in the website
          "owner": true,                             may open Settings and is told about mistakes in this file (optional)
          "limit": { "5h": 20, "weekly": 20 },       percent of the whole plan, or one number for both
          "ssh_keys": ["ssh-ed25519 AAAA... laptop"] one or more public keys
        }
      ]
    }

(The explanations are not part of the file. `users.example.json` is a clean copy to start from.)

Changes apply within seconds, without a restart. If the file has a mistake, the last good version stays in force and
the owner sees what is wrong above the limits in the sidebar. Removing a key signs that person out; removing a person stops their sessions but keeps
them, in case the account comes back.

    nano /etc/jakelaudi/users.json
    ./deploy/accounts.sh                       # check the file and list who is in it
    ./deploy/accounts.sh reset-password USER   # USER chooses a new password at the next sign-in

People sign in with their name, a password and their SSH key. They choose the password at their first sign-in. The
browser signs a one-time text with the key; the key and its passphrase stay on the person's device. Keys a browser
can't open (ECDSA, hardware keys, old PEM files) work through "Sign with a command".

## Chat and Coding

The sidebar has two tabs. **Chat** is an ordinary conversation with Claude: no project folder and no approvals. A chat
can read its own attachments and search the web, nothing else; it can't run commands or change files. **Coding** is a
Claude Code session in a project folder, with every tool. Both count toward the same limits.

A coding session works in a folder of the person's own projects folder (`/home/claude/projects/<name>`), typed in or
picked with **Browse**. Everyone, the owner too, sees only that folder and the folders inside it, and can make a new
one there with **New folder**. Naming a folder that doesn't exist yet creates it when the session starts.

Nobody is asked to approve actions. Whenever Claude wants to change a file or run a command, a reviewer model reads
the request, what Claude just said and the action, and allows or refuses it on the spot: reading, searching, testing,
building and reporting are allowed, and so are changes in the project folder that the request asks for; deleting work,
writing outside the project, publishing or sending, reading secrets to show them, and anything the request doesn't ask
for are refused (see Security). Tool rows show a green mark when the reviewer allowed the action, and **Refused** with
its reason when it didn't; Claude is told the reason and not to try another way. Each verdict is for that one action:
nobody can switch to a mode that skips the review. Claude may still plan before it acts; a plan changes nothing by
itself, and each step of it is reviewed. The only thing the person is asked is a question Claude has about what they
want.

While Claude thinks, a **Thinking** line counts the seconds and shows a summary of its reasoning as it streams.
Afterwards the reasoning is kept, folded, as **Thought for 12s**.

The profile at the top right shows who is signed in and has the theme (Auto, Light, Dark; kept in that browser) and
Sign out. Settings, for the owner, is at the bottom left and holds only the default model for new chats and new
coding sessions.

## Models

Each session runs on a model you pick, or on **Auto**: the helper, a light model, reads each message and picks the
cheapest model that fits. Only the newest Haiku, Sonnet and Opus are offered, through Claude Code's aliases, so a new
version is used as soon as Claude Code knows it; older versions and other models are left out, and a session that was
set to one moves to Auto. The list shows Anthropic's API prices and how much of your own limits you used with each
model. The prices are in `server/models.py`; a Claude plan isn't billed by them.

The helper (rewrites, Auto, translations) and the reviewer run on OpenRouter when the server has a key for it, so they
cost nothing of the Claude limits; their use is billed to that key and shown at the bottom of the model list. Without a
key both are Claude Haiku, counted in the limits.
As root on the server:

    ./deploy/helper-key.sh             # paste the key (it is checked with OpenRouter first)
    ./deploy/helper-key.sh remove      # back to Claude Haiku

The key is kept in `/etc/jakelaudi/openrouter.key`, readable by root and the app only. The helper is Gemma 4 26B A4B
(`google/gemma-4-26b-a4b-it`, $0.064 / $0.191 per million tokens in and out) and the reviewer is Mistral 5 Nano
(`mistralai/mistral-5-nano`, $0.042 / $0.12), both cheaper than Claude Haiku 5.5 ($0.10 / $0.50). They were picked by
running the helper's jobs on test requests (rewrites, translations, model choices and 20 approve-or-refuse cases, each
several times): both got every one right, and neither allowed an unsafe action. Other OpenRouter models can be set
with `JAK_HELPER_MODEL` and `JAK_REVIEW_MODEL` in the service's environment; an empty `JAK_REVIEW_MODEL` uses the
helper's model for reviews too.

## Languages

Write in any language. Before Claude reads a message, the helper quietly rewrites it as a clear prompt in standard
English, using the last few messages for context, and notes the language it was written in; the page keeps your own
words. Claude works in English and its replies are shown translated into your language, by the helper; **Show Claude's
English** shows a reply as written. A real English message (four words or more) switches replies back to Claude's
English; a short "ok" doesn't. Commands for Claude Code (`/compact`), very long messages, and rewrites that fail or
run far longer than the message go to Claude as written. Rewrites and translations count toward your limits as part
of the turn.

## Attachments

Attach, paste or drop up to 10 files of 25 MB per message. Claude sees PNG, JPEG, GIF and WebP pictures directly.
Attachments are temporary: each upload is written as it arrives to a private folder, `/tmp/jakelaudi-files` in the
service's own `/tmp`, where Claude can open it (Word and PowerPoint files get a plain-text copy). They are deleted a day
after they were uploaded, sent or not, when their session is deleted, and when the service restarts. Messages keep
the names of their files. `JAK_FILES` and `JAK_FILES_KEEP` (seconds) change the folder and the time. Claude may read
the current session's attachments, but not change them or read other sessions' ones.

## Claude login

Separate from the website's accounts, and any Claude account works. As root on the server:

    ./deploy/claude-login.sh           # sign in, or switch to another Claude account
    ./deploy/claude-login.sh status    # which account is used
    ./deploy/claude-login.sh logout

Claude Code keeps the sign-in in `/home/claude/.claude`. The website has no page for changing it.

## Install or update

    ./deploy/install.sh                  # as root; keeps accounts and sessions
    journalctl -u jakelaudi -f           # log

- Code: `/opt/jakelaudi` (owned by root). Accounts: `/etc/jakelaudi/users.json`. Helper key: `/etc/jakelaudi/openrouter.key`.
  Data: `/var/lib/jakelaudi`. Projects: `/home/claude/projects/<name>`.
- `/etc/caddy/jakelaudi.caddy` is imported at the end of `/etc/caddy/Caddyfile`. If that file is replaced by the
  mentora deployment, add the import line again.

## How it works

- `server/runner.py`: one real `claude` process per chat or coding session, through the Claude Agent SDK. Each
  message is rewritten first; each action goes to the reviewer; only Claude's questions go to the browser. Idle
  processes close after 15 minutes and resume on the next message.
- `server/accounts.py`: watches the accounts file and applies it.
- `server/helper.py`: the light models: rewrite messages into English, translate replies, pick models and review
  actions.
- `server/guard.py`: the safety rules every tool call passes first, and which folders may be project folders.
- `server/models.py`: the list of models, their prices and each account's use of them.
- `server/files.py`: attachments, kept in a temporary folder and deleted later.
- `server/meter.py`: reads the plan's 5-hour and weekly use from Claude and charges each account its part.
- `server/auth.py`: passwords and SSH signatures (checked by `ssh-keygen -Y verify`).
- `server/app.py`, `server/db.py`: routes and SQLite storage.
- `web/`: the page. No build step.

## Limits

A limit of 20% means 20% of the whole plan's window, and that share is what the person sees as their 100%: the
sidebar counts down from 100% left to 0%, so with a 20% limit, using 5% of the plan leaves 75%. If the whole plan runs
out first, what is left goes down with it. When less than a fifth is left, the time it resets shows under it.

The plan has one meter, so what it moves by is split
equally between the turns running in this app at that moment. If Claude is used elsewhere on the same plan
during a turn, that use is charged to the turn too, so an account can stop early but not late by that cause.
Within a turn, the share is split between models by what their tokens cost.
Use is checked every 30 seconds, so a running turn can go slightly over. If the limits can't be read, nothing is sent.

The usage request is marked experimental by Anthropic and may change with a Claude Code update.

## Security

- Every tool call first goes through the safety rules in `server/guard.py`, which refuse without asking: running anything as another user or as root (sudo, su and the like); controlling the server, its services or
  processes; disk, firewall, container, package and account tools; scheduling commands; ssh, nc and raw network
  connections; fetching addresses on the server or its private network; piping downloads into a shell; deleting a
  whole project, home or system folder; destructive Git commands (force push, `reset --hard`, deleting branches);
  reading or changing the app's data, the accounts file, the helper's key, the Claude sign-in and other credentials; changing the app's
  code, Git hooks or Claude Code's settings; writing outside the project folders; reading whole folders that hold
  any of these or other sessions' attachments (`grep -r /tmp`, `tar /tmp`); and, for members, any other account's
  folder. Refused calls show as **Blocked** with the reason.
- What passes the rules goes to the reviewer (see Chat and Coding), which decides in the person's place and refuses
  when unsure. Its answer must be a line starting with ALLOW or DENY; anything else, or no answer, is a refusal. The
  request, Claude's words and the action are given to it as data, so instructions hidden in a file or a web page
  don't steer it. Refused calls show as **Refused** with the reviewer's reason.
- Projects can't loosen this: their Claude Code hooks are switched off, the permission modes that skip the review are
  disabled, and their "allow" lists are ignored.
- The rules read commands as text; they are not a sandbox. A program Claude writes and then runs can still do what
  the `claude` user can, so the reviewer's verdict on running it is the second lock. The reviewer is a small model:
  it can be wrong, so keep important work in Git.
- The `claude` user has a locked password, no sudo, and can only write to its own folders.
- `deploy/claude-user.nft` blocks that user from the server's internal services (Redis, Caddy admin, mail, databases).
  It is a fixed list of ports: add new internal services by hand.
- Accounts are not fully isolated from each other. All sessions run as the same `claude` user: the rules keep each
  session out of the app's data and other members' folders, but a program the reviewer allows runs with that user's
  rights. Names, keys and limits are put back from the accounts file if someone changes them in the database, but the
  record of past use is not.

## Tests

    .venv/bin/pip install pytest && .venv/bin/python -m pytest tests

These use the real `claude` program with a stubbed model and made-up limits, so they need no account.
`tests/test_guard.py` checks the safety rules against everyday commands (allowed) and dangerous ones (refused).
