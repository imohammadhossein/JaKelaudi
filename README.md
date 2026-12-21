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

Claude asks before it changes files or runs commands, and each approval is for that one action: nobody can switch to a
mode that skips the questions or allow something "from now on". Dangerous actions are refused before anyone is asked
(see Security). Claude may still plan before it acts; approving a plan doesn't loosen anything.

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

The helper runs on OpenRouter when the server has a key for it, so it costs nothing of the Claude limits; its use is
billed to that key and shown at the bottom of the model list. Without a key it is Claude Haiku, counted in the limits.
As root on the server:

    ./deploy/helper-key.sh             # paste the key (it is checked with OpenRouter first)
    ./deploy/helper-key.sh remove      # back to Claude Haiku

The key is kept in `/etc/jakelaudi/openrouter.key`, readable by root and the app only. The model is
`anthropic/claude-haiku-5.5`; another OpenRouter model can be set with `JAK_HELPER_MODEL` in the service's environment.

## Languages

**Improve** rewrites what you typed as a clear prompt in standard English, from any language, and notes the language
you wrote in. When you send it, Claude works in English and its replies are shown translated into your language, by
the helper; **Show Claude's English** shows a reply as written, and your own message keeps your words, with the English
that was sent a click away. The header says "Replies in Persian" (for example) while this is on; click it to stop.
Writing in English with Improve stops it too. Translations count toward your limits as part of the turn.

## Attachments

Attach, paste or drop up to 10 files of 25 MB per message. Claude sees PNG, JPEG, GIF and WebP pictures directly. Every file is also
saved in `/var/lib/jakelaudi/files`, where Claude can open it; Word and PowerPoint files get a plain-text copy.
Deleting a session deletes its attachments.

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

- `server/runner.py`: one real `claude` process per chat or coding session, through the Claude Agent SDK. Approvals
  and questions go to the browser. Idle processes close after 15 minutes and resume on the next message.
- `server/accounts.py`: watches the accounts file and applies it.
- `server/helper.py`: the light model: improves prompts into English, translates replies and picks models.
- `server/guard.py`: the safety rules every tool call passes first, and which folders may be project folders.
- `server/models.py`: the list of models, their prices and each account's use of them.
- `server/files.py`: attachments.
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

- Every tool call, approved or not, first goes through the safety rules in `server/guard.py`, which refuse without
  asking: running anything as another user or as root (sudo, su and the like); controlling the server, its services or
  processes; disk, firewall, container, package and account tools; scheduling commands; ssh, nc and raw network
  connections; fetching addresses on the server or its private network; piping downloads into a shell; deleting a
  whole project, home or system folder; destructive Git commands (force push, `reset --hard`, deleting branches);
  reading or changing the app's data, the accounts file, the helper's key, the Claude sign-in and other credentials; changing the app's
  code, Git hooks or Claude Code's settings; writing outside the project folders; and, for members, any other
  account's folder. Refused calls show as **Blocked** with the reason.
- Projects can't loosen this: their Claude Code hooks are switched off and the permission modes that skip approvals
  are disabled.
- The rules read commands as text; they are not a sandbox. A program Claude writes and then runs can still do what
  the `claude` user can, so the approval you give for running it is the second lock. Approve only what you understand.
- The `claude` user has a locked password, no sudo, and can only write to its own folders.
- `deploy/claude-user.nft` blocks that user from the server's internal services (Redis, Caddy admin, mail, databases).
  It is a fixed list of ports: add new internal services by hand.
- Accounts are not fully isolated from each other. All sessions run as the same `claude` user: the rules keep each
  session out of the app's data and other members' folders, but a program someone approves runs with that user's
  rights. Names, keys and limits are put back from the accounts file if someone changes them in the database, but the
  record of past use is not.

## Tests

    .venv/bin/pip install pytest && .venv/bin/python -m pytest tests

These use the real `claude` program with a stubbed model and made-up limits, so they need no account.
`tests/test_guard.py` checks the safety rules against everyday commands (allowed) and dangerous ones (refused).
