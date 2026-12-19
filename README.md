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
          "owner": true,                             may open Settings and use any folder (optional)
          "limit": { "5h": 20, "weekly": 20 },       percent of the whole plan, or one number for both
          "ssh_keys": ["ssh-ed25519 AAAA... laptop"] one or more public keys
        }
      ]
    }

(The explanations are not part of the file. `users.example.json` is a clean copy to start from.)

Changes apply within seconds, without a restart. If the file has a mistake, the last good version stays in force and
Settings shows what is wrong. Removing a key signs that person out; removing a person stops their sessions but keeps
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
Claude Code session in a project folder, with every tool, and asks before it acts. Both count toward the same limits.

The page is navy blue, in a light and a dark mode. It follows the device's setting until someone picks one with the
theme button next to their name (Auto, Light, Dark); the choice is kept in that browser.

## Models

Each session runs on a model you pick, or on **Auto**: the helper, a light model, reads each message and picks the
cheapest model that fits. The list shows current models from cheapest to dearest with Anthropic's API prices, and how
much of the 5-hour and weekly limits the account used with each. The prices are in `server/models.py`; a Claude plan
isn't billed by them.

The helper also rewrites a rough request when you press **Improve**. It is Claude Haiku unless Settings names another
Claude model or an OpenAI-compatible endpoint such as OpenRouter, whose cheapest models are listed there.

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

- Code: `/opt/jakelaudi` (owned by root). Accounts: `/etc/jakelaudi/users.json`. Data: `/var/lib/jakelaudi`. Projects: `/home/claude/projects/<name>`.
- `/etc/caddy/jakelaudi.caddy` is imported at the end of `/etc/caddy/Caddyfile`. If that file is replaced by the
  mentora deployment, add the import line again.

## How it works

- `server/runner.py`: one real `claude` process per chat or coding session, through the Claude Agent SDK. Approvals
  and questions go to the browser. Idle processes close after 15 minutes and resume on the next message.
- `server/accounts.py`: watches the accounts file and applies it.
- `server/helper.py`: the light model: improves prompts and picks models.
- `server/models.py`: the list of models, their prices and each account's use of them.
- `server/files.py`: attachments.
- `server/meter.py`: reads the plan's 5-hour and weekly use from Claude and charges each account its part.
- `server/auth.py`: passwords and SSH signatures (checked by `ssh-keygen -Y verify`).
- `server/app.py`, `server/db.py`: routes and SQLite storage.
- `web/`: the page. No build step.

## Limits

A limit of 20% means 20% of the whole plan's window. The plan has one meter, so what it moves by is split
equally between the turns running in this app at that moment. If Claude is used elsewhere on the same plan
during a turn, that use is charged to the turn too, so an account can stop early but not late by that cause.
Within a turn, the share is split between models by what their tokens cost.
Use is checked every 30 seconds, so a running turn can go slightly over. If the limits can't be read, nothing is sent.

The usage request is marked experimental by Anthropic and may change with a Claude Code update.

## Security

- The `claude` user has a locked password, no sudo, and can only write to its own folders.
- `deploy/claude-user.nft` blocks that user from the server's internal services (Redis, Caddy admin, mail, databases).
  It is a fixed list of ports: add new internal services by hand.
- Accounts are not isolated from each other. All sessions run as the same `claude` user, so anyone who can approve
  commands can read other people's sessions and the app's data, and use the connected Claude account. Names, keys and
  limits are put back from the accounts file if someone changes them in the database, but the record of past use is not.

## Tests

    .venv/bin/pip install pytest && .venv/bin/python -m pytest tests

These use the real `claude` program with a stubbed model and made-up limits, so they need no account.
