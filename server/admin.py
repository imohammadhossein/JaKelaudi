"""Account tasks for the server's terminal.

  python -m server.admin check FILE            is this accounts file valid?
  python -m server.admin export                print an accounts file from the accounts the app has now
  python -m server.admin reset-password USER   the person sets a new password at their next sign-in
"""
import asyncio
import sys
from pathlib import Path


async def check(path):
    from .accounts import Problem, parse
    try:
        people = await parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, Problem) as e:
        sys.exit(f"Problem: {e}")
    for p in people:
        print(f"{p['user']} ({p['name']}, {p['role']}): 5-hour {p['caps'][0]:g}%, weekly {p['caps'][1]:g}%, "
              f"{len(p['keys'])} key(s): {', '.join(k[1] or k[2] for k in p['keys'])}")
    print("The file is valid.")


def export():
    import json

    from . import db
    people = [{"user": u["name"], "name": u["display"] or u["name"], "owner": u["role"] == "owner",
               "limit": {"5h": u["cap_5h"], "weekly": u["cap_7d"]},
               "ssh_keys": [f"{k['pub']} {k['comment']}".strip() for k in db.all("SELECT pub, comment FROM keys WHERE user_id=? ORDER BY id", u["id"])]}
              for u in db.all("SELECT * FROM users WHERE active=1 ORDER BY id")]
    print(json.dumps({"users": people}, indent=2))


def reset(name):
    from . import db
    user = db.one("SELECT * FROM users WHERE name=?", name) or sys.exit(f"No account called {name}.")
    db.run("UPDATE users SET pw='' WHERE id=?", user["id"])
    db.run("DELETE FROM logins WHERE user_id=?", user["id"])
    print(f"{user['name']} is signed out and sets a new password at the next sign-in.")


match sys.argv[1:]:
    case ["check", path]:
        asyncio.run(check(path))
    case ["export"]:
        export()
    case ["reset-password", name]:
        reset(name)
    case _:
        sys.exit(__doc__)
