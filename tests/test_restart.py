"""A restart in the middle of a turn must not leave a session looking busy."""
import os
import signal
import subprocess
import sys
import time

import httpx

from tests.test_e2e import PORT, PW, ROOT, asked, client, home, idle, new, of, owner, wait, waiting  # noqa: F401


def test_restart_mid_turn(home, owner):  # noqa: F811
    sid = new(owner, cwd="restart")
    owner.post(f"/sessions/{sid}/messages", json={"text": "Create hello.py"})
    wait(owner, sid, lambda r: any(m["state"] == "reviewing" for m in of(r, "tool")))  # killed while the reviewer decides
    pid = int(subprocess.check_output(["pgrep", "-f", f"tests.demo {PORT} {home}"]).split()[0])
    os.kill(pid, signal.SIGKILL)
    time.sleep(1)
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "PYTHONPATH": str(ROOT)}
    p = subprocess.Popen([sys.executable, "-m", "tests.demo", str(PORT), str(home)], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                owner.get("/me")
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        r = owner.get(f"/sessions/{sid}").json()  # still signed in
        assert r["session"]["status"] == "idle" and not waiting(r)
        assert "restarted" in of(r, "notice")[-1]["text"] and of(r, "tool")[0]["state"] == "stopped"
        owner.post(f"/sessions/{sid}/messages", json={"text": "REMEMBER?"})
        r = wait(owner, sid, idle())
        assert "I can see" in of(r, "text")[-1]["text"] and "see 1 " not in of(r, "text")[-1]["text"]  # resumed
    finally:
        p.terminate()
        p.wait(20)
