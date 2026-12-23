"""Coding sessions on another server, over SSH (README: "Other servers").

Claude runs here, as in every session; only its file and command tools act on the other server. This app makes the
SSH connection, and the person's browser signs the login with their own SSH key, as it signs their sign-in here: the
private key never reaches this server, and nothing that could log in again is kept. Each connection belongs to one
session of one account and lives only inside this process: there is no socket or file that the commands Claude runs
on this machine could use. It closes when nobody has used it for a while.

The other server's own key is checked on every connection. The first time, the person confirms its fingerprint; after
that, a changed key stops the connection until they look at it."""
import asyncio
import base64
import ipaddress
import logging
import posixpath
import re
import shlex
import socket
import time
import uuid
from dataclasses import dataclass

import asyncssh
from claude_agent_sdk import create_sdk_mcp_server, tool

from . import db, guard
from .config import SSH_ALLOW

log = logging.getLogger("jak.remote")
TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep")
PREFIX = "mcp__remote__"
SIGNABLE = (b"ssh-ed25519", b"rsa-sha2-512", b"rsa-sha2-256")  # what the browser can sign with
OUTPUT_LIMIT = 2_000_000     # bytes of command output read back
RESULT_LIMIT = 30_000        # characters of a result that go to Claude
READ_LIMIT = 2_000_000       # bytes of a file read in one go
FILE_LIMIT = 5_000_000       # bytes of a file Claude may write or edit
SCRIPT_LIMIT = 60_000        # bytes of one command
ASK_SECONDS = 600            # how long a card waits for the person
SIGN_SECONDS = 45            # how long a signature may take once the key is chosen
USER = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}")
LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
HOSTNAME = re.compile(rf"{LABEL}(?:\.{LABEL})*\.?")


class RemoteError(Exception):
    """Something to tell the person (or Claude) as it is."""


def is_remote_tool(name):
    return isinstance(name, str) and name.startswith(PREFIX) and name[len(PREFIX):] in TOOLS


# ---- where -------------------------------------------------------------------------------

def parse(text, folder="~"):
    """{"user", "host", "port", "folder"} from "user@host", "user@host:2222" or "user@[2001:db8::1]:22"."""
    text = (text or "").strip()
    if text.lower().startswith("ssh://"):
        text = text[6:].rstrip("/")
    m = re.fullmatch(r"([^@\s]+)@(\[[0-9A-Fa-f:.]+\]|[^:@\s\[\]/]+)(?::(\d{1,5}))?", text)
    if not m:
        raise RemoteError("Write the server as user@host, for example deploy@example.com or root@203.0.113.7:2222.")
    user, host, port = m[1], m[2].strip("[]"), int(m[3] or 22)
    if not USER.fullmatch(user):
        raise RemoteError(f"“{user}” doesn't look like a user name.")
    try:
        host = str(ipaddress.ip_address(host))
    except ValueError:
        if len(host) > 253 or not HOSTNAME.fullmatch(host):
            raise RemoteError(f"“{host}” doesn't look like a server name.") from None
        host = host.lower().rstrip(".")
    if not 1 <= port <= 65535:
        raise RemoteError("The port must be between 1 and 65535.")
    return {"user": user, "host": host, "port": port, "folder": clean_folder(folder)}


def clean_folder(folder):
    folder = (folder or "").strip() or "~"
    if len(folder) > 1024 or re.search(r"[\x00-\x1f\x7f]", folder):
        raise RemoteError("That folder name doesn't look right.")
    if folder.startswith("~"):
        if folder != "~" and not folder.startswith("~/"):
            raise RemoteError("Write the folder as a full path, like /srv/app, or as ~/app for one in the home folder.")
        rest = posixpath.normpath("/" + folder[1:].lstrip("/"))
        folder = "~" if rest == "/" else "~" + rest
    elif folder.startswith("/"):
        folder = "/" + posixpath.normpath(folder).lstrip("/")
    else:
        raise RemoteError("Write the folder as a full path, like /srv/app, or as ~/app for one in the home folder.")
    parts = folder.split("/")
    if ".ssh" in parts or ".gnupg" in parts or any(guard.r_inside(folder, t) for t in ("/proc", "/sys", "/dev", "/boot", "/etc/ssh")):
        raise RemoteError("That folder holds keys or the system itself, so it can't be a project folder.")
    return folder


def label(t, folder=False):
    host = f"[{t['host']}]" if ":" in t["host"] else t["host"]
    text = f"{t['user']}@{host}" + (f":{t['port']}" if t["port"] != 22 else "")
    return f"{text} {t['folder']}" if folder else text


def bindable(ip):
    """True when the address belongs to this machine."""
    try:
        with socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((ip, 0))
        return True
    except OSError:
        return False


def refused(ip):
    """Why the app won't connect to this address, or None."""
    a = ipaddress.ip_address(ip.split("%")[0])
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    if a.is_unspecified or a.is_multicast or a.is_link_local or a.is_reserved and not a.is_loopback:  # 0.0.0.0 reaches this machine
        return f"{ip} is not an address a server can have."
    if a.is_loopback or bindable(str(a)):
        if "local" in SSH_ALLOW:  # for tests only
            return None
        return "That is the server JaKelaudi runs on. Its own coding sessions work here already, so it doesn't connect to itself."
    if not a.is_global and not SSH_ALLOW & {"private", "local"}:
        return f"{ip} is on a private network, which the app doesn't reach unless the owner allows it (JAK_SSH_ALLOW=private)."
    return None


async def address(host, port):
    """The address to connect to: the first one the name has that the app may reach."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise RemoteError(f"{host} could not be found ({e.strerror}).") from None
    why = f"{host} has no address."
    for *_, sockaddr in infos:
        if not (why := refused(sockaddr[0])):
            return sockaddr[0]
    raise RemoteError(why)


# ---- host keys -----------------------------------------------------------------------------

KEY_NAMES = {"ssh-ed25519": "ED25519", "ssh-rsa": "RSA", "ecdsa-sha2-nistp256": "ECDSA", "ecdsa-sha2-nistp384": "ECDSA",
             "ecdsa-sha2-nistp521": "ECDSA", "sk-ssh-ed25519@openssh.com": "ED25519-SK", "ssh-dss": "DSA"}


def about_key(key):
    return {"fingerprint": key.get_fingerprint("sha256"), "key_type": KEY_NAMES.get(key.get_algorithm(), key.get_algorithm())}


def saved_key(user_id, t):
    row = db.one("SELECT key FROM host_keys WHERE user_id=? AND host=? AND port=?", user_id, t["host"], t["port"])
    return asyncssh.import_public_key(row["key"]) if row else None


def save_key(user_id, t, key):
    db.run("INSERT INTO host_keys VALUES(?,?,?,?,?) ON CONFLICT(user_id, host, port) DO UPDATE SET key=excluded.key, added=excluded.added",
           user_id, t["host"], t["port"], " ".join(key.export_public_key().decode().split()[:2]), time.time())


def public_key_line(text):
    """The person's public key as "type base64", from what the page sent."""
    parts = str(text or "").split()
    if len(parts) < 2:
        raise RemoteError("The page sent no public key.")
    try:
        key = asyncssh.import_public_key(f"{parts[0]} {parts[1]}")
    except (asyncssh.KeyImportError, ValueError) as e:
        raise RemoteError(f"The page sent a key that can't be read ({e}).") from None
    if not any(a in SIGNABLE for a in key.sig_algorithms):
        raise RemoteError("Browsers can sign only with Ed25519 and RSA keys.")
    return key


class BrowserKey(asyncssh.SSHKeyPair):
    """The person's SSH key, which only their browser holds: each signature is asked of the page, then checked here."""

    _key_type = "browser"

    def __init__(self, key, signer):
        algs = [a for a in key.sig_algorithms if a in SIGNABLE]
        super().__init__(key.algorithm, algs[0], algs, algs, key.public_data, None)
        self.key, self.signer = key, signer

    async def sign_async(self, data):
        return await self.signer(self.key, data, self.sig_algorithm.decode())


class _Client(asyncssh.SSHClient):
    def __init__(self, remote):
        self.remote = remote

    def connection_lost(self, exc):
        self.remote.lost(exc)


# ---- one session's server ------------------------------------------------------------------

@dataclass
class Result:
    status: int | None
    out: bytes
    err: bytes
    cut: bool
    late: bool  # stopped because it took too long

    def text(self, which="out"):
        return (self.out if which == "out" else self.err).decode(errors="replace")


def q(text):
    return shlex.quote(str(text))


class Remote:
    """The other server one coding session works on, and the SSH connection to it."""

    def __init__(self, live, target):
        self.live, self.t = live, target
        self.conn = None
        self.info = {}          # what the server has: home, bash, timeout, rg, system
        self.lock = asyncio.Lock()
        self.signing = {}       # request id -> future of the page's signature
        self.sign_error = None
        self.host_key = None    # the server's key, as the person trusted it
        self.last_used = time.time()
        self.server = create_sdk_mcp_server("remote", tools=self.tools())

    @property
    def name(self):
        return label(self.t)

    @property
    def folder(self):
        """The session's folder, as a full path on the server."""
        home = self.info.get("home") or "~"
        f = self.t["folder"]
        return home if f == "~" else home + f[1:] if f.startswith("~/") else f

    def connected(self):
        return self.conn is not None

    def lost(self, exc):
        if self.conn is not None:
            log.info("session %s: the connection to %s closed: %r", self.live.sid, self.name, exc)
        self.conn = None
        self.live.emit({"t": "ssh", "connected": False})

    async def close(self):
        conn, self.conn = self.conn, None
        if conn:
            conn.close()
            try:
                await asyncio.wait_for(conn.wait_closed(), 5)
            except (asyncio.TimeoutError, OSError, asyncssh.Error):
                pass
            self.live.emit({"t": "ssh", "connected": False})

    def context(self):
        return guard.RemoteContext(user=self.t["user"], host=self.t["host"], home=self.info.get("home") or "/home/" + self.t["user"],
                                   folder=self.folder)

    async def screen(self, tool, data):
        """The safety rules for one tool call. Scripts that a command runs are read from the server and checked too."""
        try:
            await self.ensure()
        except RemoteError as e:
            return str(e)
        ctx, scripts = self.context(), []
        if why := guard.remote_check(tool, data, ctx, scripts):
            return why
        for path in list(dict.fromkeys(scripts))[:5]:
            try:
                content = await self.fetch(path, 200_000)
            except RemoteError:
                continue  # a script that isn't there fails by itself
            if len(content) > 200_000 or b"\0" in content:
                continue  # a program, not a script
            text = content.decode(errors="replace")
            # A shell script by its first line or its name; one with neither line nor extension is taken as one too.
            shell = (bool(re.match(r"#!\S*\b(ba|z|da|k)?sh\b", text)) or path.endswith((".sh", ".bash"))
                     or not text.startswith("#!") and "." not in posixpath.basename(path))
            if why := (guard.remote_bash_problem(text, ctx, 1) if shell else guard.r_code_problem(text, ctx, 1, [])):
                return f"{path}: {why}"
        return None

    # ---- connecting ----------------------------------------------------------------------

    async def ensure(self):
        """Connect unless connected. Asks the person when it has to; raises RemoteError with what to tell them."""
        self.last_used = time.time()
        if self.connected():
            return
        async with self.lock:
            if not self.connected():
                await self.connect()

    async def connect(self):
        t, uid = self.t, self.live.uid
        self.live.emit({"t": "ssh", "connecting": True})
        ip = await address(t["host"], t["port"])
        try:
            key = await asyncio.wait_for(asyncssh.get_server_host_key(ip, t["port"], config=None), 20)
        except asyncio.TimeoutError:
            raise RemoteError(f"{self.name} didn't answer within 20 seconds.") from None
        except (OSError, asyncssh.Error) as e:
            raise RemoteError(f"{self.name} could not be reached: {reason(e)}") from None
        if key is None:
            raise RemoteError(f"{self.name} sent no host key, so it can't be checked.")
        saved = saved_key(uid, t)
        if saved is None or saved.public_data != key.public_data:
            answer = await self.live.prompt("hostkey", target=self.name, **about_key(key), **({"old": about_key(saved)} if saved else {}))
            if answer.get("decision") != "trust":
                raise RemoteError("Not connected: the server's key wasn't trusted.")
            save_key(uid, t, key)
        self.host_key = key
        answer = await self.live.prompt("key", target=self.name, user=t["user"], host=t["host"])
        person = public_key_line(answer.get("public_key"))
        self.sign_error = None
        try:
            conn = await asyncio.wait_for(asyncssh.connect(
                ip, t["port"], username=t["user"], known_hosts=([key], [], []), client_keys=[BrowserKey(person, self.sign)],
                client_factory=lambda: _Client(self), agent_path=None, config=None, password_auth=False, kbdint_auth=False,
                gss_auth=False, host_based_auth=False, preferred_auth="publickey", ignore_encrypted=True, login_timeout=90,
                keepalive_interval=30, keepalive_count_max=4, client_version="JaKelaudi"), 100)
        except asyncio.TimeoutError:
            raise RemoteError(f"Signing in to {self.name} took too long.") from None
        except asyncssh.PermissionDenied:
            raise RemoteError(self.sign_error or f"{self.name} didn't accept your key for {t['user']}. Add its public key to "
                              f"~/.ssh/authorized_keys of {t['user']} on that server, or choose another key.") from None
        except (OSError, asyncssh.Error) as e:
            raise RemoteError(self.sign_error or f"Signing in to {self.name} failed: {reason(e)}") from None
        self.conn = conn
        try:
            await self.probe()
        except Exception:
            await self.close()
            raise
        self.live.add("ssh", kind="connected", target=self.name, folder=self.folder, system=self.info.get("system", ""),
                      key=person.get_fingerprint("sha256"), made=self.info.get("made", False))
        self.live.emit({"t": "ssh", "connected": True})

    async def sign(self, key, data, alg):
        """Ask the person's page for one signature, and check it before it goes out."""
        rid = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.signing[rid] = future
        self.live.emit({"t": "ssh_sign", "id": rid, "data": base64.b64encode(data).decode(), "alg": alg, "user": self.t["user"],
                        "key": f"{key.get_algorithm()} {base64.b64encode(key.public_data).decode()}",
                        "host": self.host_key.get_fingerprint("sha256") if self.host_key else ""})
        try:
            answer = await asyncio.wait_for(future, SIGN_SECONDS)
        except asyncio.TimeoutError:
            self.sign_error = "No open page signed the login. Keep this session open in your browser, then send the message again."
            raise ValueError(self.sign_error) from None
        finally:
            self.signing.pop(rid, None)
        if answer.get("error"):
            self.sign_error = f"Your page didn't sign the login: {str(answer['error'])[:300]}"
            raise ValueError(self.sign_error)
        try:
            signature = base64.b64decode(str(answer.get("signature") or ""), validate=True)
            ok = key.verify(data, signature)
        except (ValueError, asyncssh.Error):
            ok = False
        if not ok:
            self.sign_error = "Your page's signature didn't match the key it named."
            raise ValueError(self.sign_error)
        return signature

    def signed(self, rid, answer):
        future = self.signing.get(rid)
        if not future or future.done():
            return False
        future.set_result(answer)
        return True

    async def probe(self):
        """What the server has: the home folder, bash, timeout and ripgrep, and the session's folder (made if missing)."""
        r = await self.exec('printf "%s\\n" "$HOME"; command -v bash || echo; command -v timeout || echo; command -v rg || echo; '
                            'uname -srm 2>/dev/null || echo; id -un 2>/dev/null || echo', timeout=30, connect=False)
        lines = r.text().splitlines() + [""] * 6
        home = lines[0].strip()
        if r.status != 0 or not home.startswith("/"):
            raise RemoteError(f"{self.name} didn't run a test command: {(r.text('err') or r.text()).strip()[:300] or 'no answer'}")
        self.info = {"home": home.rstrip("/") or "/", "bash": lines[1].strip() or "/bin/sh", "timeout": lines[2].strip(),
                     "rg": lines[3].strip(), "system": lines[4].strip(), "made": False}
        folder = self.folder
        r = await self.exec(f"if [ -d {q(folder)} ]; then echo there; else mkdir -p -- {q(folder)} && echo made; fi", timeout=30, connect=False)
        if r.text().strip() not in ("there", "made"):
            raise RemoteError(f"The folder {folder} isn't on {self.name} and couldn't be made: {r.text('err').strip()[:300]}")
        self.info["made"] = r.text().strip() == "made"

    # ---- running -------------------------------------------------------------------------

    @staticmethod
    def command(script):
        """A command that every login shell passes on unchanged: the script travels encoded, and /bin/sh runs it."""
        encoded = base64.b64encode(script.encode()).decode()
        return f"exec /bin/sh -c 'eval \"$(printf %s {encoded} | base64 -d)\"'"

    async def exec(self, script, timeout=120, stdin=None, merge=False, limit=OUTPUT_LIMIT, connect=True):
        if len(script.encode()) > SCRIPT_LIMIT:
            raise RemoteError(f"That command is too long ({len(script):,} characters). Put long scripts in a file with Write, then run the file.")
        if not self.connected():
            if not connect:
                raise RemoteError(f"The connection to {self.name} closed.")
            await self.ensure()
        self.last_used = time.time()
        try:
            proc = await self.conn.create_process(self.command(script), encoding=None, stderr=asyncssh.STDOUT if merge else asyncssh.PIPE)
        except (OSError, asyncssh.Error, AttributeError) as e:
            raise RemoteError(f"The connection to {self.name} failed: {reason(e)}") from None
        out, err, cut = bytearray(), bytearray(), False

        async def pump(stream, buf):
            nonlocal cut
            while chunk := await stream.read(65536):
                room = limit - len(buf)
                buf += chunk[:max(room, 0)]
                if len(chunk) > room:
                    cut = True
                    proc.close()
                    return

        async def feed():
            if stdin:
                proc.stdin.write(stdin)
                await proc.stdin.drain()
            proc.stdin.write_eof()

        late = False
        try:
            await asyncio.wait_for(asyncio.gather(feed(), pump(proc.stdout, out), *(() if merge else (pump(proc.stderr, err),))), timeout + 10)
            await asyncio.wait_for(proc.wait_closed(), 10)
        except asyncio.TimeoutError:
            late = True
            proc.close()
        except (OSError, asyncssh.Error) as e:
            if not cut:
                raise RemoteError(f"The connection to {self.name} failed: {reason(e)}") from None
        finally:
            self.last_used = time.time()
        return Result(proc.exit_status, bytes(out), bytes(err), cut, late)

    def path(self, value, base=None):
        """A full path on the server: ~ and $HOME are the home folder there, and a relative path starts in the folder."""
        p = str(value or "").strip() or (base or self.folder)
        home = self.info.get("home") or "~"
        for start in ("${HOME}", "$HOME", "~"):
            if p == start or p.startswith(start + "/"):
                p = home + p[len(start):]
                break
        if not p.startswith("/"):
            p = posixpath.join(base or self.folder, p)
        return "/" + posixpath.normpath(p).lstrip("/")

    async def fetch(self, path, limit):
        exists = f"[ -f {q(path)} ] || {{ if [ -d {q(path)} ]; then echo 'It is a folder, not a file.' >&2; else echo 'There is no such file.' >&2; fi; exit 2; }}\n"
        r = await self.exec(exists + f"head -c {limit + 1} -- {q(path)}", timeout=60, limit=limit + 1)
        if r.status != 0:
            raise RemoteError(f"{path}: {r.text('err').strip()[:500] or 'it could not be read.'}")
        return r.out

    async def put(self, path, data, make=True):
        if len(data) > FILE_LIMIT:
            raise RemoteError(f"That is {len(data) // 1000:,} KB; files written here can be at most {FILE_LIMIT // 1_000_000} MB.")
        script = (f"mkdir -p -- {q(posixpath.dirname(path))} && " if make else "") + f"cat > {q(path)}"
        r = await self.exec(script, timeout=120, stdin=data)
        if r.status != 0:
            raise RemoteError(f"{path} could not be written: {r.text('err').strip()[:500] or 'the server refused it.'}")

    # ---- Claude's tools ------------------------------------------------------------------

    async def bash(self, a):
        command = str(a.get("command") or "")
        if not command.strip():
            raise RemoteError("The command is empty.")
        seconds = max(1, min(int(a.get("timeout") or 120_000) // 1000, 600))
        run = f"{q(self.info.get('bash') or '/bin/sh')} -c {q(command)}"
        if self.info.get("timeout"):
            run = f"{q(self.info['timeout'])} -k 5 {seconds} {run}"
        script = f"cd -- {q(self.folder)} || exit 97\nexec {run}"
        r = await self.exec(script, timeout=seconds, merge=True)
        text = r.text().rstrip("\n")
        notes = []
        if r.cut:
            notes.append(f"(Only the first {OUTPUT_LIMIT // 1000:,} KB of output were read; the command was stopped there.)")
        if r.late or r.status == 124:
            notes.append(f"(Stopped after {seconds} second{'s' if seconds != 1 else ''}.)")
        elif r.status not in (0, None):
            notes.append(f"(Exit code {r.status})")
        return "\n".join(filter(None, [text or ("(No output)" if r.status == 0 else ""), *notes])), r.status != 0

    async def read(self, a):
        path = self.path(a.get("file_path"))
        offset, limit = a.get("offset"), a.get("limit")
        start = max(1, int(offset or 1))
        count = max(1, min(int(limit or 2000), 5000))
        if offset or limit:
            exists = f"[ -f {q(path)} ] || {{ if [ -d {q(path)} ]; then echo 'It is a folder, not a file.' >&2; else echo 'There is no such file.' >&2; fi; exit 2; }}\n"
            r = await self.exec(exists + f"tail -n +{start} -- {q(path)} | head -n {count}", timeout=60, limit=READ_LIMIT)
            if r.status != 0:
                raise RemoteError(f"{path}: {r.text('err').strip()[:500] or 'it could not be read.'}")
            data, more = r.out, False
        else:
            data = await self.fetch(path, READ_LIMIT)
            more = len(data) > READ_LIMIT
            data = data[:READ_LIMIT]
        if b"\0" in data[:8000]:
            return f"{path} is a binary file, so it can't be shown as text.", False
        if not data:
            return f"(The file is empty{' from that line on' if start > 1 else ''}.)", False
        lines = data.decode(errors="replace").splitlines()
        shown = lines[:count]
        text = "\n".join(f"{i:>6}\t{line if len(line) <= 2000 else line[:2000] + ' …'}" for i, line in enumerate(shown, start))
        if len(lines) > count:
            text += f"\n(The file goes on after line {start + count - 1}: read more with offset and limit.)"
        elif more:
            text += f"\n(Only the first {READ_LIMIT // 1_000_000} MB were read: read further with offset and limit.)"
        return text, False

    async def write(self, a):
        path, content = self.path(a.get("file_path")), str(a.get("content") or "")
        await self.put(path, content.encode())
        n = len(content.splitlines())
        return f"Wrote {n} line{'' if n == 1 else 's'} to {path} on {self.name}.", False

    async def edit(self, a):
        path, old, new = self.path(a.get("file_path")), str(a.get("old_string") or ""), str(a.get("new_string") or "")
        if not old:
            raise RemoteError("old_string is empty. To make a new file, use Write.")
        if old == new:
            raise RemoteError("old_string and new_string are the same, so nothing would change.")
        data = await self.fetch(path, FILE_LIMIT)
        if len(data) > FILE_LIMIT:
            raise RemoteError(f"{path} is larger than {FILE_LIMIT // 1_000_000} MB, too large to edit here.")
        try:
            text = data.decode()
        except UnicodeDecodeError:
            raise RemoteError(f"{path} isn't UTF-8 text, so it can't be edited here.") from None
        found = text.count(old)
        if not found:
            raise RemoteError("old_string isn't in the file. Read the file to see its exact text, spaces included.")
        if found > 1 and not a.get("replace_all"):
            raise RemoteError(f"old_string is in the file {found} times. Include more of the text around it so it is unique, or set replace_all.")
        at = text.index(old)
        changed = text.replace(old, new) if a.get("replace_all") else text.replace(old, new, 1)
        await self.put(path, changed.encode(), make=False)
        first = text[:at].count("\n") + 1
        lines = changed.splitlines()
        lo, hi = max(1, first - 3), min(len(lines), first + new.count("\n") + 3)
        snippet = "\n".join(f"{i:>6}\t{lines[i - 1]}" for i in range(lo, hi + 1))
        return f"Edited {path} on {self.name} ({found if a.get('replace_all') else 1} place{'s' if a.get('replace_all') and found > 1 else ''}). Around the change:\n{snippet}", False

    async def glob(self, a):
        pattern = str(a.get("pattern") or "").strip()
        if not pattern:
            raise RemoteError("The pattern is empty.")
        base = self.path(a.get("path"))
        if pattern.startswith(("/", "~", "$HOME")):
            full = self.path(pattern)
            wild = re.search(r"[*?[{]", full)
            cut = full[:wild.start()].rfind("/") if wild else full.rfind("/")
            base, pattern = full[:cut] or "/", full[cut + 1:]
        prune = r"\( -name .git -o -name node_modules -o -name __pycache__ -o -name .venv -o -name venv \) -prune -o"
        r = await self.exec(f"cd -- {q(base)} && find . -mindepth 1 {prune} \\( -type f -o -type l \\) -print 2>/dev/null | head -n 50000", timeout=120)
        if r.status not in (0, None) and not r.out:
            raise RemoteError(f"{base}: {r.text('err').strip()[:500] or 'the folder could not be read.'}")
        rx = glob_regex(pattern)
        hits = sorted(p[2:] for p in r.text().splitlines() if p.startswith("./") and rx.fullmatch(p[2:]))
        if not hits:
            return "No files match.", False
        more = f"\n(… and {len(hits) - 300} more. Narrow the pattern.)" if len(hits) > 300 else ""
        return "\n".join(posixpath.join(base, h) for h in hits[:300]) + more, False

    async def grep(self, a):
        pattern = str(a.get("pattern") or "")
        if not pattern:
            raise RemoteError("The pattern is empty.")
        path, glob, mode = self.path(a.get("path")), a.get("glob"), a.get("output_mode") or "files_with_matches"
        ignore = a.get("-i") or a.get("ignore_case")
        flag = {"files_with_matches": "-l", "count": "-c"}.get(mode, "-n")
        if self.info.get("rg"):
            cmd = [self.info["rg"], "--no-heading", "--color", "never", "--max-columns", "400", "-g", "!.ssh", "-g", "!.gnupg", flag]
            cmd += ["-i"] if ignore else []
            cmd += ["-g", str(glob)] if glob else []
        else:
            cmd = ["grep", "-rIE", "--exclude-dir=.git", "--exclude-dir=node_modules", "--exclude-dir=.ssh", "--exclude-dir=.gnupg", flag]
            cmd += ["-i"] if ignore else []
            cmd += [f"--include={glob}"] if glob else []
        cmd += ["-e", pattern, "--", path]
        r = await self.exec(" ".join(map(q, cmd)) + " 2>/dev/null | head -n 1000", timeout=120)
        lines = [line for line in r.text().splitlines() if not (flag == "-c" and line.endswith(":0"))]
        if not lines:
            return "No matches.", False
        return "\n".join(lines), False

    def tools(self):
        where = f"{self.name}, the other server this session works on"
        string, integer = {"type": "string"}, {"type": "integer"}

        def schema(required, **props):
            return {"type": "object", "properties": props, "required": required}

        def make(name, description, input_schema, run):
            async def handler(args):
                try:
                    text, failed = await run(args)
                except RemoteError as e:
                    text, failed = str(e), True
                except Exception as e:  # noqa: BLE001 - Claude reads what went wrong
                    log.warning("session %s: %s failed: %r", self.live.sid, name, e)
                    text, failed = f"{name} failed: {reason(e)}", True
                if len(text) > RESULT_LIMIT:
                    text = text[:RESULT_LIMIT] + f"\n… ({len(text) - RESULT_LIMIT:,} more characters not shown)"
                return {"content": [{"type": "text", "text": text}], "is_error": failed}
            return tool(name, description, input_schema)(handler)

        return [
            make("Bash", f"Runs a shell command on {where}, as {self.t['user']}, starting in the session's folder. There is no "
                 "terminal: use commands that don't wait for input (no password prompts, editors or pagers). Output is "
                 "stdout and stderr together. Default time limit 120 seconds, at most 600.",
                 schema(["command"], command=string, description={**string, "description": "What the command does, in a few words"},
                        timeout={**integer, "description": "Time limit in milliseconds"}), self.bash),
            make("Read", f"Reads a text file on {where}. Lines come numbered. Reads the first 2000 lines unless offset "
                 "(the first line, from 1) and limit say otherwise.",
                 schema(["file_path"], file_path={**string, "description": "Full path on that server, or relative to the session's folder"},
                        offset=integer, limit=integer), self.read),
            make("Write", f"Creates or replaces a file on {where}. Folders are made as needed. Read an existing file before you replace it.",
                 schema(["file_path", "content"], file_path=string, content=string), self.write),
            make("Edit", f"Replaces exact text in a file on {where}. old_string must match the file exactly, spaces included, "
                 "and be unique unless replace_all is set.",
                 schema(["file_path", "old_string", "new_string"], file_path=string, old_string=string, new_string=string,
                        replace_all={"type": "boolean"}), self.edit),
            make("Glob", f"Finds files by name pattern on {where}, like **/*.py or src/**/*.ts. Folders such as .git and "
                 "node_modules are skipped.",
                 schema(["pattern"], pattern=string, path={**string, "description": "Where to search; the session's folder by default"}), self.glob),
            make("Grep", f"Searches file contents on {where} with a regular expression. output_mode: files_with_matches "
                 "(the default), content (matching lines with numbers) or count.",
                 schema(["pattern"], pattern=string, path=string, glob={**string, "description": "Only files matching this, like *.js"},
                        output_mode={"type": "string", "enum": ["files_with_matches", "content", "count"]},
                        **{"-i": {"type": "boolean", "description": "Ignore case"}}), self.grep),
        ]


def reason(e):
    text = str(e).strip() or type(e).__name__
    return text if len(text) <= 300 else text[:297] + "…"


def glob_regex(pattern):
    """A glob as a regular expression: * stays within a folder, ** crosses folders, {a,b} is either."""
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            end = pattern.find("]", i + 1)
            if end < 0:
                out.append(re.escape(c))
            else:
                body = pattern[i + 1:end].replace("\\", "\\\\")
                out.append("[" + ("^" + body[1:] if body.startswith("!") else body) + "]")
                i = end
        elif c == "{":
            end = pattern.find("}", i + 1)
            if end < 0:
                out.append(re.escape(c))
            else:
                out.append("(?:" + "|".join(glob_regex(p).pattern for p in pattern[i + 1:end].split(",")) + ")")
                i = end
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out), re.S)
