"""What Claude may never do here, whoever asks and whatever was approved.

Every tool call passes check() before it runs: runner.py puts it in front of all of Claude Code's tools,
subagents' included, as a PreToolUse hook. No approval, permission rule or mode lets a call skip it. A refused
call goes back to Claude with the reason, and the page shows it.

These are rules read from the text of each call, not a sandbox: a command can still reach something through a
path it only builds while running. So they err on the side of refusing.
"""
import fnmatch
import ipaddress
import os
import posixpath
import re
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from .config import DATA, FILES, HELPER_KEY_FILE, ROOT, USERS_FILE, WORKSPACES

TMP = Path("/tmp")
QUIET = {"/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero", "/dev/random", "/dev/urandom"}
HIDDEN = (".claude", ".claude.json", ".ssh", ".gnupg", ".config", ".local", ".aws", ".docker", ".kube", ".netrc",
          ".git-credentials", ".npmrc", ".pypirc", ".gitconfig", ".bashrc", ".bash_profile", ".bash_login",
          ".bash_logout", ".profile", ".zshrc", ".zprofile", ".zshenv", ".pam_environment")
SYSTEM = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/libx32", "/proc", "/run", "/sbin", "/snap",
          "/sys", "/usr", "/var/lib", "/var/log", "/var/spool", "/var/mail", "/var/backups", "/var/cache")


@dataclass
class Context:
    owner: bool
    home: Path   # the account's own projects folder
    cwd: Path    # the session's folder
    files: Path  # the session's attachments


# ---- places ------------------------------------------------------------------------------

def account_home():
    """The home of the system user that the app and Claude run as."""
    return Path(os.environ.get("HOME") or "/").resolve()


def resolve(path, base=None):
    p = Path(os.path.expanduser(str(path)))
    if not p.is_absolute():
        p = Path(base or "/") / p
    try:
        return p.resolve()  # follows links, so a link can't lead around these rules
    except (OSError, RuntimeError):
        return Path(os.path.normpath(p))


def inside(p, root):
    return p == root or root in p.parents


def secrets():
    """Never read or changed by Claude: the app's data and accounts, and the sign-ins of Claude and other tools."""
    home = account_home()
    out = [DATA, FILES, USERS_FILE, HELPER_KEY_FILE, Path("/etc/jakelaudi"), *(home / h for h in HIDDEN), Path("/root"), Path("/etc/shadow"),
           Path("/etc/gshadow"), Path("/etc/sudoers"), Path("/etc/sudoers.d"), Path("/etc/ssh")]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        out.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    return [resolve(p) for p in out]


def is_secret(p):
    parts = p.parts
    if len(parts) > 2 and parts[1] == "proc" and (parts[2].isdigit() or parts[2] in ("self", "thread-self")):
        return True  # other processes' memory, environment and open files
    return any(inside(p, s) for s in secrets())


def writable(ctx):
    roots = [ctx.home, TMP]
    if ctx.owner:
        roots += [resolve(WORKSPACES), account_home(), ctx.cwd]
    return roots


def file_problem(path, ctx, write=False):
    """Why Claude may not read (or change) this path, or None."""
    p = resolve(path, ctx.cwd)
    if str(p) in QUIET or (inside(p, ctx.files) and not write):  # the session's own attachments, which it may only read
        return None
    if is_secret(p):
        return f"{p} holds this app's data or a sign-in, so Claude may not {'change' if write else 'read'} it."
    if not ctx.owner and inside(p, resolve(WORKSPACES)) and not inside(p, ctx.home):
        return f"{p} belongs to another account."
    if not write:
        return None
    if inside(p, resolve(ROOT)) and not inside(p, resolve(WORKSPACES)):
        return "Claude may not change this app's own code."
    if not any(inside(p, r) for r in writable(ctx)):
        return f"Claude may only change files in your project folders, not {p}."
    parts = p.parts
    if ".git" in parts and parts[parts.index(".git") + 1:][:1] in (("hooks",), ("config",)):
        return "Git hooks and Git's own settings can run commands, so Claude may not change them."
    if p.parent.name == ".claude" and p.name.startswith("settings"):
        return "Claude Code's settings can't be changed here."
    if p.name == ".mcp.json":
        return "Claude may not add tool servers (.mcp.json)."
    return None


def folder_problem(path, owner, home):
    """Why this folder can't be a coding session's folder, or None."""
    p, home = resolve(path), resolve(home)
    if is_secret(p):
        return "This folder holds the app's data or a sign-in."
    if any(inside(s, p) for s in secrets()):
        return "This folder contains the app's data or sign-ins. Pick a project folder inside it instead."
    if inside(p, resolve(ROOT)) and not inside(p, resolve(WORKSPACES)):
        return "This is the app's own code."
    if any(inside(p, Path(s)) for s in SYSTEM):
        return "A system folder can't be a project folder."
    if not owner and not inside(p, home):
        return f"Your projects live in {home}. Pick a folder there."
    return None


# ---- commands ----------------------------------------------------------------------------

ROOT_RIGHTS = "Claude may not run commands as another user or with more rights (sudo, su and the like)."
SERVER = "Claude may not control the server, its services or its processes. The app itself runs as the same user."
DISKS = "Claude may not use disk or file-system tools."
LATER = "Claude may not schedule commands to run later."
NETWORK = "Claude may not change the network or the firewall."
REMOTE = "Claude may not connect to other machines (ssh, nc and the like) or open raw network connections."
CONTAINERS = "Claude may not run containers or virtual machines."
PACKAGES = "Claude may not install system packages."
ACCOUNTS = "Claude may not change the server's accounts or passwords."
OWNERS = "Claude may not change who owns files."
MINING = "Claude may not run miners or stress tools."
KERNEL = "Claude may not change the kernel."
EVAL = "A command put together while running can't be checked, so eval is not allowed."
SHRED = "Claude may not destroy files beyond recovery."
WIPE = "Claude may not delete a whole project, home or system folder at once."
PIPE_SHELL = "Piping text into a shell runs commands that can't be checked first."
FETCHED = "Claude may not run code straight from the internet. Download it, look at it, then run the file."
METADATA = "Claude may not reach the cloud provider's metadata service."
UPLOAD = "Claude may not send files from this server to the internet."
WHOLE = "Claude may not read everything under {}: it holds this app's data, a sign-in or other sessions' attachments. Name a folder inside it."
SEARCHES = ("grep", "egrep", "fgrep", "rg", "ag", "ack")  # their first plain word is the pattern, not a folder
GLOBAL = "Claude may not install tools for the whole server account. Install them into the project instead (a venv, node_modules)."
GIT_LOSS = "Claude may not run Git commands that throw away work or rewrite shared history."
GIT_SETUP = "Claude may not change Git settings that run commands."
SETUID = "Claude may not make programs run with raised rights."
FORK = "That is a fork bomb."

NEVER = {}
for _names, _why in (
    ("sudo su doas pkexec runuser chroot nsenter unshare setcap capsh newgrp sg setpriv", ROOT_RIGHTS),
    ("shutdown reboot halt poweroff init telinit systemctl service journalctl loginctl kill pkill killall skill xkill", SERVER),
    ("fdisk sfdisk cfdisk gdisk sgdisk parted partprobe wipefs mkswap swapon swapoff mount umount losetup dmsetup "
     "cryptsetup blkdiscard hdparm fsck e2fsck tune2fs debugfs", DISKS),
    ("crontab at atq atrm batch systemd-run", LATER),
    ("iptables ip6tables iptables-restore ip6tables-restore nft ufw firewall-cmd", NETWORK),
    ("ssh scp sftp ftp telnet rsh rlogin nc ncat netcat socat sshpass mosh ssh-agent ssh-add", REMOTE),
    ("docker podman kubectl lxc lxd virsh vagrant", CONTAINERS),
    ("apt apt-get aptitude yum dnf zypper pacman apk snap flatpak brew", PACKAGES),
    ("passwd chpasswd usermod useradd userdel adduser deluser groupadd groupmod groupdel gpasswd visudo vipw chsh chfn chage", ACCOUNTS),
    ("chown chgrp", OWNERS),
    ("xmrig minerd cpuminer ethminer nbminer stress stress-ng", MINING),
    ("insmod rmmod modprobe kexec", KERNEL),
    ("eval", EVAL),
    ("shred wipe srm", SHRED),
    ("pipx", GLOBAL),
):
    NEVER.update(dict.fromkeys(_names.split(), _why))

RAW = [(re.compile(p, re.I if i else 0), why) for i, (p, why) in enumerate((
    (r"/dev/(tcp|udp)/", REMOTE),
    (r"(?P<f>[\w:]+)\s*\(\)\s*\{[^}]*(?P=f)\s*\|\s*(?P=f)", FORK),
    (r"169\.254\.169\.254|metadata\.google\.internal|100\.100\.100\.200|fd00:ec2::254", METADATA),
    (r"--no-preserve-root", WIPE),
    (r"\brm\s+(-\S+\s+)*-\w*[rR]\w*\s+(-\S+\s+)*(/|/\*|~/?|\$\{?HOME\}?/?|\*|\.\.?/?)(?=$|[\s;&|)'\"`])", WIPE),
    (r"(?<![<\w])(?:ba|z|da|k)?sh\s+<\(|\bsource\s+<\(|(?:^|[\s;&|(])\.\s+<\(", FETCHED),
    (r"(?<!\|)\|(?!\|)&?\s*(?:\S*/)?(?:ba|z|da|k|c|tc|fi)?sh(?![\w.-])", PIPE_SHELL),
    (r"\b(?:curl|wget)\b[^|;&]*(?<!\|)\|(?!\|)\s*(?:\S*/)?(?:python[\d.]*|perl|ruby|node|php)\b", FETCHED),
))]

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "ash"}
WRAPPERS = {"env", "nohup", "setsid", "time", "exec", "command", "builtin", "stdbuf", "nice", "ionice", "timeout",
            "watch", "xargs", "unbuffer", "flock", "chronic"}
TAKES_VALUE = {"-n", "-I", "-P", "-L", "-s", "-d", "-a", "-c", "-u", "-k", "-E", "-i", "-o", "-e", "-w", "-x", "--signal", "--kill-after"}
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "for", "while", "until", "case", "esac", "in", "function",
            "{", "}", "!", "select", "coproc"}
SEPARATORS = {";", "&&", "||", "|", "|&", "&", "\n", "(", ")", ";;", ";&", ";;&"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<>", ">&", "<", "<<", "<<<", "<&", "<(", ">("}
OPERATORS = sorted((SEPARATORS | REDIRECTS) - {"<(", ">("}, key=len, reverse=True)
HEREDOC = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\2(?=[\s;&|<>()]|$)")
OPENS = re.compile(r"[$<>]\(|`")
WRITES_LAST = {"cp", "mv", "install", "ln", "rsync"}
WRITES_ALL = {"touch", "mkdir", "rmdir", "rm", "unlink", "truncate", "tee"}


def raw_problem(text):
    for pattern, why in RAW:
        if pattern.search(text):
            return why
    return None


class Op(str):
    """A shell operator, as opposed to a word that only looks like one because it was quoted."""


def line_end(text, i):
    end = text.find("\n", i)
    return len(text) if end < 0 else end


def closing(text, i):
    """Where the $(...), <(...), (...), ${...}, "..." or `...` that starts at i ends. ValueError when it isn't closed."""
    kind = text[i] if text[i] in "(\"`" else text[i + 1]
    j = i + (1 if text[i] in "(\"`" else 2)
    end = {"(": ")", "{": "}"}.get(kind, kind)
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
        elif c == end:
            return j + 1
        elif kind == "`":
            j += 1
        elif text.startswith(("$(", "${"), j) or c == "`" or kind != '"' and (c == '"' or text.startswith(("<(", ">("), j)) or kind == "(" and c == "(":
            j = closing(text, j)
        elif c == "'" and kind == "(":
            j = text.index("'", j + 1) + 1
        elif c == "#" and kind == "(" and text[j - 1] in " \t\n;&|(":
            j = text.index("\n", j)
        else:
            j += 1
    raise ValueError("not closed")


def substitutions(text):
    """The commands inside $(...), `...`, <(...) and >(...), also in quotes. Arithmetic, $((...)), is not a command."""
    i = 0
    while m := OPENS.search(text, i):
        try:
            i = closing(text, m.start())
        except ValueError:
            i = m.end()
            continue
        inner = text[m.end():i - 1]
        try:
            arithmetic = m[0] == "$(" and inner.startswith("(") and closing(inner, 0) == len(inner)
        except ValueError:
            arithmetic = False
        if arithmetic:
            yield from substitutions(inner)
        else:
            yield inner.replace("\\`", "`") if m[0] == "`" else inner


def split_heredocs(text):
    """The command without heredoc bodies, and each body as (the line that feeds it, body, whether $(...) runs in it).
    Only a << that the shell reads as a heredoc counts, not one in quotes or arithmetic, and only one that is ended:
    anything else stays in the command and is checked as commands."""
    out, bodies, pending, stack, i, line = [], [], [], ["("], 0, 0
    while i < len(text):
        c, mode, step = text[i], stack[-1], 1
        if c == "\\":
            step = 2
        elif mode == '"' and c == '"' or mode == "`" and c == "`" or mode == "((" and text.startswith("))", i):
            stack.pop()
            step = len(mode) if mode == "((" else 1
        elif text.startswith(("$((", "(("), i) and (c == "$" or mode != '"'):
            stack.append("((")
            step = 3 if c == "$" else 2
        elif text.startswith("$(", i) or c == "(" and mode != '"':
            stack.append("(")
            step = 2 if c == "$" else 1
        elif c == "`":
            stack.append("`")
        elif mode == '"':
            pass
        elif c == '"':
            stack.append('"')
        elif c == "'":
            step = max(text.find("'", i + 1) + 1 - i, 1)
        elif c == ")" and mode == "(" and len(stack) > 1:
            stack.pop()
        elif mode == "((":
            pass
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            step = line_end(text, i) - i
        elif text.startswith("<<<", i):
            step = 3
        elif m := HEREDOC.match(text, i):
            pending.append(m)
            step = m.end() - i
        elif c == "\n" and not pending:
            line = i + 1
        elif c == "\n":
            rest, feeding = text[i + 1:].split("\n"), text[line:i]
            for m in pending:
                ends = next((n for n, x in enumerate(rest) if (x.lstrip("\t") if m[1] else x) == m[3]), None)
                if ends is None:
                    break
                bodies.append((feeding, "\n".join(rest[:ends]), not m[2]))
                rest = rest[ends + 1:]
            out.append(c)
            text, i, line, pending = "\n".join(rest), 0, 0, []
            continue
        out.append(text[i:i + step])
        i += step
    return "".join(out), bodies


def feeds_shell(line):
    """Whether a heredoc on this line may be run by a shell: one is named on it, or the pipe goes on after the body."""
    return line.rstrip().endswith("|") or any(os.path.basename(w) in SHELLS for w in re.split(r"[\s;&|<>()`\"'$]+", line))


def words_of(text):
    """The words and operators (Op) of a command, read as the shell does: quotes, comments, line breaks after a
    backslash, and operators that touch. A substitution stays in its word. ValueError when something isn't closed."""
    out, word, quoted, i = [], None, False, 0

    def flush():
        nonlocal word, quoted
        if word is not None:
            out.append(word)
        word, quoted = None, False

    while i < len(text):
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] != "\n":
                word, quoted = (word or "") + text[i + 1:i + 2], True
            i += 2
        elif c == "'":
            end = text.index("'", i + 1)
            word, quoted, i = (word or "") + text[i + 1:end], True, end + 1
        elif text.startswith("$'", i):
            m = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.S).match(text, i)
            if not m:
                raise ValueError("not closed")
            word, quoted, i = (word or "") + m[1].encode("latin-1", "backslashreplace").decode("unicode_escape", "replace"), True, m.end()
        elif c == '"':
            end = closing(text, i)
            inner = re.sub(r"\$(\w+)$", r"${\1}", text[i + 1:end - 1])
            word, quoted, i = (word or "") + re.sub(r"\\(\n|[$`\"\\])", lambda m: m[1].strip("\n"), inner), True, end
        elif m := re.compile(r"\$(\w+)(?=[\\'\"])").match(text, i):  # $x"y" is $x and then y, not $xy
            word, i = (word or "") + "${" + m[1] + "}", m.end()
        elif c == "`" or text.startswith(("$(", "${", "<(", ">("), i):
            end = closing(text, i)
            word, i = (word or "") + text[i:end], end
        elif c in " \t\r":
            flush()
            i += 1
        elif c == "#" and word is None:
            i = line_end(text, i)
        elif op := next((o for o in OPERATORS if text.startswith(o, i)), None):
            if op[0] in "<>" and word and word.isdigit() and not quoted:
                word = None  # 2>file: the number is part of the redirect
            flush()
            out.append(Op(op))
            i += len(op)
        else:
            word, i = (word or "") + c, i + 1
    flush()
    return out


def simple_commands(tokens):
    """Split tokens into commands: (words, [(redirect, target)])."""
    out, words, redirects, i = [], [], [], 0
    while i < len(tokens):
        t = tokens[i]
        if isinstance(t, Op) and t in SEPARATORS:
            if words or redirects:
                out.append((words, redirects))
            words, redirects = [], []
        elif isinstance(t, Op):
            target = tokens[i + 1] if i + 1 < len(tokens) else Op("\n")
            if isinstance(target, Op):
                i += 1
                continue
            if not target.startswith(("&", "-")) and not target.isdigit():
                redirects.append((str(t), target))
            i += 1
        else:
            words.append(t)
        i += 1
    if words or redirects:
        out.append((words, redirects))
    return out


def unwrap(words):
    """The command a line really runs, past variable settings, keywords and wrappers like env, nohup or timeout."""
    w = list(words)
    while w:
        if re.fullmatch(r"[A-Za-z_]\w*(\[[^]]*\])?\+?=.*", w[0], re.S) or w[0] in KEYWORDS:
            w.pop(0)
            continue
        name = os.path.basename(w[0])
        if name not in WRAPPERS:
            break
        w.pop(0)
        while w and (w[0].startswith("-") or re.fullmatch(r"[A-Za-z_]\w*=.*", w[0], re.S)):
            flag = w.pop(0)
            if flag in TAKES_VALUE and w:
                w.pop(0)
        if name == "timeout" and w:
            w.pop(0)  # the duration
        if name == "flock" and w:
            w.pop(0)  # the lock file
    return w


def emptied(words):
    """The command when $x and $(...) in its name turn out empty: "$x sudo id" and "s$(y)udo id" then run sudo. For
    ${x:-name}, the name it falls back to."""
    name = re.sub(r"\$\w+|\$[@*#?$!-]", "", words[0])
    try:
        while m := OPENS.search(name):
            name = name[:m.start()] + name[closing(name, m.start()):]
    except ValueError:
        pass
    name = re.sub(r"\$\{\w+:?[-=+]([^{}]*)\}", r"\1", name)
    return re.sub(r"\$\{[^{}]*\}|\\\n|[\\'\"]", "", name).split() + words[1:]


def plain(args):
    return [a for a in args if not a.startswith("-")]


def path_like(word):
    return "://" not in word and (word.startswith(("/", "~", "./", "../", "$HOME", "${HOME}", "$PWD", "${PWD}")) or "/" in word or word in (".", ".."))


def expand(word, ctx):
    for var, value in (("${HOME}", account_home()), ("$HOME", account_home()), ("${PWD}", ctx.cwd), ("$PWD", ctx.cwd)):
        if word.startswith(var):
            word = str(value) + word[len(var):]
    return word


def path_problem(word, ctx, write=False):
    if "=" in word and word.startswith("-"):
        word = word.split("=", 1)[1]
    if not word or not path_like(word):
        return None
    word = expand(word, ctx)
    if "$" in word or "`" in word:
        return None  # only known while running
    glob = re.search(r"[*?[]", word)
    if glob:
        start = word[:glob.start()]
        base = resolve(start if start.endswith("/") else os.path.dirname(start) or ".", ctx.cwd)
        if any(inside(s, base) for s in secrets()):
            return f"A wildcard in {base} could reach this app's data or a sign-in."
        if not ctx.owner and inside(resolve(WORKSPACES), base):
            return "A wildcard there could reach other accounts' projects."
        return file_problem(base, ctx, write)
    return file_problem(word, ctx, write)


def holds_secret(word, ctx):
    """True when this folder has the app's data, a sign-in or the attachments somewhere inside it."""
    p = resolve(expand(word, ctx), ctx.cwd)
    return any(inside(s, p) and s != p for s in secrets())


def whole_problem(name, args, ctx):
    """Commands that read whole folders may not read one that holds something private (/tmp holds the attachments)."""
    flags = [a for a in args if a.startswith("-")]
    if name in SEARCHES:
        if name in ("grep", "egrep", "fgrep") and not any(re.fullmatch(r"-\w*[rR]\w*|--recursive|--dereference-recursive|--directories=recurse", a) for a in flags):
            return None
        words = plain(args)
        if not any(a in ("-e", "-f", "--regexp", "--file") or a.startswith(("--regexp=", "--file=")) for a in flags):
            words = words[1:]  # the pattern
        folders = words or ["."]
    elif name == "cp" and any(re.fullmatch(r"-\w*[rRa]\w*|--recursive|--archive", a) for a in flags):
        folders = plain(args)[:-1]
    elif name in ("tar", "zip", "7z", "rsync", "scp"):
        folders = plain(args)
    else:
        return None
    for word in folders:
        if holds_secret(word, ctx):
            return WHOLE.format(word)
    return None


def git_problem(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-c" and i + 1 < len(args) and re.search(r"hookspath|fsmonitor|sshcommand|pager|editor|alias\.", args[i + 1], re.I):
            return GIT_SETUP
        i += 2 if args[i] in ("-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path") else 1
    sub, args = args[i:i + 1], args[i + 1:]
    flags = " ".join(args)
    if sub == ["push"] and (re.search(r"(^|\s)(-f|--force\S*|--delete|-d|--mirror|--prune)(\s|$)", flags) or any(a.startswith((":", "+")) for a in plain(args)[1:])):
        return GIT_LOSS
    if sub == ["reset"] and "--hard" in args or sub == ["clean"] and any(re.fullmatch(r"-\w*f\w*|--force", a) for a in args):
        return GIT_LOSS
    if sub == ["branch"] and any(a in ("-D", "--delete") for a in args) and ("-D" in args or "--force" in args or "-f" in args):
        return GIT_LOSS
    if sub and sub[0] in ("filter-branch", "filter-repo", "update-ref") or sub == ["reflog"] and "expire" in args:
        return GIT_LOSS
    if sub == ["stash"] and any(a in ("clear", "drop") for a in args):
        return GIT_LOSS
    staged_only = "--staged" in args and not any(a in ("--worktree", "-W") for a in args)
    if sub and sub[0] in ("checkout", "restore") and any(a in (".", "*", ":/") for a in args) and not (sub == ["restore"] and staged_only):
        return GIT_LOSS
    if sub == ["config"] and (any(a in ("--global", "--system") for a in args) or re.search(r"hookspath|fsmonitor|sshcommand|alias\.|core\.pager|core\.editor", flags, re.I)):
        return GIT_SETUP
    return None


def command_problem(words, redirects, ctx, depth):
    for op, target in redirects:
        if op not in ("<", "<<", "<<<", "<&", "<(") and (why := path_problem(target if path_like(target) else "./" + target, ctx, write=True)):
            return why
        if op in ("<", "<&") and (why := path_problem(target, ctx)):
            return why
    w = unwrap(words)
    if not w:
        return None
    if (other := emptied(w)) != w and (why := command_problem(other, [], ctx, depth)):
        return why
    name, args = os.path.basename(w[0]), w[1:]
    if name in NEVER or name.startswith(("mkfs", "qemu-")):
        return NEVER.get(name, DISKS if name.startswith("mkfs") else CONTAINERS)
    if name in SHELLS or name in ("source", "."):
        if "-c" in args or any(re.fullmatch(r"-\w*c\w*", a) for a in args):
            i = next(i for i, a in enumerate(args) if a == "-c" or re.fullmatch(r"-\w*c\w*", a))
            if i + 1 < len(args) and (why := bash_problem(args[i + 1], ctx, depth + 1)):
                return why
        else:
            script = next((a for a in args if not a.startswith("-")), None)
            if script and (why := script_problem(script, ctx, depth, shell=True)):
                return why
    elif "/" in w[0] and (why := script_problem(w[0], ctx, depth)):
        return why
    elif re.fullmatch(r"python[\d.]*|node|perl|ruby|php", name):
        script = next((a for a in args if not a.startswith("-")), None)
        if script and "-m" not in args and "-c" not in args and "-e" not in args and (why := script_problem(script, ctx, depth)):
            return why
    if name in ("dpkg", "rpm") and any(re.fullmatch(r"-\w*[iUeP]\w*|--install|--remove|--purge|--upgrade|--erase", a) for a in args):
        return PACKAGES
    if name == "sysctl" and any(a in ("-w", "--write", "-p", "--load", "--system") for a in args):
        return KERNEL
    if name == "ip" and re.search(r"\b(link|addr|address|route|rule|neigh|tunnel)\b.*\b(add|del|delete|set|flush|change|replace)\b", " ".join(args)):
        return NETWORK
    if name == "dd" and any(a.startswith("of=/dev/") and a[3:] not in QUIET for a in args):
        return DISKS
    if name == "rsync" and any(re.match(r"^[\w.@-]+:|^rsync://", a) for a in plain(args)):
        return REMOTE
    if name == "chmod" and any(re.fullmatch(r"[ugoa]*[+=][rwxXt]*s[rwxXst]*|0*[2-7][0-7]{3}", a) for a in args):
        return SETUID
    if name == "git" and (why := git_problem(args)):
        return why
    if re.fullmatch(r"pip[\d.]*", name) or (re.fullmatch(r"python[\d.]*", name) and args[:2] == ["-m", "pip"]):
        if any(a in ("--user", "--break-system-packages") for a in args):
            return "Claude may install Python packages only into a project's virtual environment."
    if name in ("npm", "pnpm", "bun", "yarn") and (any(a in ("-g", "--global", "--location=global") for a in args) or args[:1] == ["global"]):
        return GLOBAL
    if name == "uv" and args[:1] == ["tool"]:
        return GLOBAL
    if name in ("curl", "wget") and (any(a in ("-T", "--upload-file", "--post-file", "--body-file") or a.startswith(("--post-file=", "--body-file=")) for a in args)
                                     or any(re.search(r"(^|=)@[^\s]", a) for a in args)):
        return UPLOAD
    if name == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir") for a in args):
        starts = []
        for a in args:
            if a.startswith(("-", "(", "!")):
                break
            starts.append(a)
        for start in starts or ["."]:
            if any(inside(s, resolve(expand(start, ctx), ctx.cwd)) for s in secrets()):
                return f"Claude may not run commands on everything under {start}: that reaches this app's data."
        for flag in ("-exec", "-execdir", "-ok", "-okdir"):
            if flag in args:
                inner = args[args.index(flag) + 1:]
                end = next((i for i, a in enumerate(inner) if a in (";", "+", "\\;")), len(inner))
                if why := command_problem(inner[:end], [], ctx, depth + 1):
                    return why
    if why := whole_problem(name, args, ctx):
        return why
    if name == "rm" and any(re.fullmatch(r"-\w*[rR]\w*|--recursive", a) for a in args):
        for target in plain(args):
            target = expand(target, ctx)
            if target.startswith(("$", "`")):
                return "Claude may not delete a folder named by a variable: if it is empty, much more is deleted."
            p = resolve(target, ctx.cwd)
            if target in ("*", ".*") or any(inside(x, p) for x in (ctx.cwd, ctx.home, account_home(), resolve(WORKSPACES))):
                return WIPE
    # Paths: what the command writes, then everything else it names.
    targets = []
    if name in WRITES_ALL:
        targets = plain(args)
    elif name in WRITES_LAST and plain(args):
        targets = [next((a.split("=", 1)[1] for a in args if a.startswith("--target-directory=")), plain(args)[-1])]
    elif name == "chmod":
        targets = plain(args)[1:]
    elif name in ("sed", "perl") and any(a == "-i" or a.startswith(("-i", "--in-place")) for a in args):
        targets = plain(args)[0 if "-e" in args else 1:]
    elif name == "dd":
        targets = [a[3:] for a in args if a.startswith("of=")]
    for flag, value in zip(args, args[1:]):
        if (name in ("tar", "unzip", "git", "make") and flag in ("-C", "-d", "--directory")) or (name in ("curl", "wget") and flag in ("-o", "--output", "-O", "-P", "--directory-prefix")):
            targets.append(value)
    for target in targets:
        if why := path_problem(target if path_like(target) else "./" + target, ctx, write=True):
            return why
    for word in args:
        if why := path_problem(word, ctx):
            return why
    return None


def script_problem(path, ctx, depth, shell=False):
    """A script that is run is checked like the commands in it. Programs (binary files) are not read."""
    p = resolve(expand(path, ctx), ctx.cwd)
    if why := file_problem(p, ctx):
        return why
    try:
        if not p.is_file() or p.stat().st_size > 200_000:
            return None
        data = p.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    text = data.decode(errors="replace")
    if shell or p.suffix in (".sh", ".bash", ".zsh") or re.match(r"#!\S*\b(ba|z|da|k)?sh\b", text):
        return bash_problem(text, ctx, depth + 1)
    return raw_problem(text)


def bash_problem(command, ctx, depth=0):
    """Why this shell command may not run here, or None."""
    if depth > 4:
        return "This command nests other commands too deeply to be checked."
    if why := raw_problem(command):
        return why
    main, bodies = split_heredocs(command)
    inner = list(substitutions(main))
    for line, body, expands in bodies:
        if why := bash_problem(body, ctx, depth + 1) if feeds_shell(line) else raw_problem(body):
            return why
        inner += substitutions(body) if expands else []
    for part in inner:
        if why := bash_problem(part, ctx, depth + 1):
            return why
    try:
        tokens = words_of(main)
    except ValueError:
        return "This command could not be read (a quote is not closed), so it was not run."
    commands = simple_commands(tokens)
    for words, redirects in commands:
        if why := command_problem(words, redirects, ctx, depth):
            return why
    return None


def url_problem(url):
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if host in ("localhost", "metadata.google.internal") or host.endswith((".localhost", ".internal", ".local")):
        return "Claude may not fetch addresses on this server or its private network."
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified or ip.is_multicast:
        return "Claude may not fetch addresses on this server or its private network."
    return None


FILE_TOOLS = {"Read": ("file_path", False), "Write": ("file_path", True), "Edit": ("file_path", True),
              "MultiEdit": ("file_path", True), "NotebookEdit": ("notebook_path", True), "Glob": ("path", False),
              "Grep": ("path", False), "LS": ("path", False)}


def check(tool, data, ctx):
    """Why this tool call may not run, or None. Anything that can't be checked is refused."""
    try:
        if tool == "Bash":
            return bash_problem(str(data.get("command") or ""), ctx)
        if tool in FILE_TOOLS:
            key, write = FILE_TOOLS[tool]
            if why := file_problem(str(data.get(key) or ctx.cwd), ctx, write):
                return why
            if tool == "Grep" and holds_secret(str(data.get("path") or ctx.cwd), ctx):
                return WHOLE.format(data.get("path"))
            if tool in ("Glob", "Grep"):
                for extra in (data.get("pattern"), data.get("glob")):
                    if isinstance(extra, str) and extra.startswith(("/", "~")) and (why := path_problem(extra, ctx)):
                        return why
            if tool in ("Write", "Edit", "MultiEdit"):
                path = str(data.get("file_path") or "")
                text = "\n".join(str(x) for x in (data.get("content"), data.get("new_string"), *[e.get("new_string") for e in data.get("edits") or [] if isinstance(e, dict)]) if x)
                if path.endswith((".sh", ".bash", ".zsh")) or re.match(r"#!\S*\b(ba|z|da|k)?sh\b", text):
                    return bash_problem(text, ctx)
            return None
        if tool == "WebFetch":
            return url_problem(str(data.get("url") or ""))
        return None
    except Exception as e:  # noqa: BLE001 - a rule that fails must not let the call through
        return f"This request could not be checked ({type(e).__name__}), so it was refused."


# ---- other servers -------------------------------------------------------------------------
# A session on another server (remote.py) acts there as the person's own user, over SSH. These rules refuse what could
# lock the person out of that server, wreck it or its data, reveal its keys, or reach further from it. The reviewer
# judges everything else, with the person's request in mind.

@dataclass
class RemoteContext:
    user: str
    host: str
    home: str    # the user's home folder there
    folder: str  # the session's folder there
    cwd: str = ""  # where a command is, once it has used cd; "" is the session's folder

    @property
    def here(self):
        return self.cwd or self.folder


AS_USER = "On {host}, Claude works only as {user}: it may not use sudo, su or the like."
POWER = "Claude may not shut down or restart {host}."
LOCKOUT = "Claude may not stop SSH or change the firewall or the network on {host}: one mistake could lock you out."
R_ACCOUNTS = "Claude may not change the accounts, passwords or sign-in settings of {host}."
R_DISKS = "Claude may not use disk or file-system tools on {host}."
ONWARD = "Claude may not connect from {host} to other machines (ssh, scp, nc and the like)."
R_KERNEL = "Claude may not change the kernel of {host}."
R_REMOVE = "Claude may not remove system packages from {host}."
R_WIPE = "Claude may not delete a whole system, home or project folder on {host} at once."
R_TREE = "Claude may not change the owner or permissions of a whole system or home folder on {host}."
R_SECRET = "{path} holds keys or passwords, so Claude may not read or change it."
R_SYSTEM_FILE = "Claude may not change {path} on {host}: a mistake there could lock you out or stop the server from starting."
R_UPLOAD = "Claude may not send files from {host} to the internet."
R_CONTAINER = "Claude may not start containers with the server's full rights, or delete their stored data, on {host}."
R_CRON = "Claude may not delete all scheduled jobs on {host}."
R_PROCS = "Claude may not stop every process, or the server's own processes, on {host}."
R_SEARCH = "Claude may not search everything under {path} on {host}: it holds keys or passwords. Name a folder inside it."
R_VARIABLE = "Claude may not delete a folder named by a variable on {host}: if it is empty, much more is deleted."

REMOTE_NEVER = {}
for _names, _why in (
    ("sudo su doas pkexec runuser chroot nsenter unshare setcap capsh newgrp sg setpriv", AS_USER),
    ("shutdown reboot halt poweroff init telinit kexec", POWER),
    ("fdisk sfdisk cfdisk gdisk sgdisk parted partprobe wipefs mkswap swapon swapoff mount umount losetup dmsetup "
     "cryptsetup blkdiscard hdparm fsck e2fsck tune2fs debugfs", R_DISKS),
    ("passwd chpasswd usermod useradd userdel adduser deluser groupadd groupmod groupdel gpasswd visudo vipw chsh chfn chage", R_ACCOUNTS),
    ("ssh scp sftp ftp telnet rsh rlogin nc ncat netcat socat sshpass mosh ssh-agent ssh-add", ONWARD),
    ("xmrig minerd cpuminer ethminer nbminer stress stress-ng", MINING),
    ("insmod rmmod modprobe", R_KERNEL),
    ("eval", EVAL),
    ("shred wipe srm", SHRED),
    ("ifdown killall5", LOCKOUT),
):
    REMOTE_NEVER.update(dict.fromkeys(_names.split(), _why))

FIREWALLS = {"iptables", "ip6tables", "iptables-legacy", "ip6tables-legacy", "iptables-nft", "ip6tables-nft", "nft", "ufw", "firewall-cmd"}
FIREWALL_CHANGES = {"-A", "-I", "-D", "-R", "-F", "-X", "-P", "-N", "-Z", "-E", "--append", "--insert", "--delete", "--replace",
                    "--flush", "--delete-chain", "--policy", "--new-chain", "--zero", "--rename-chain"}
SSH_UNITS = re.compile(r"(ssh|sshd|openssh-server|dropbear)(\.service|\.socket)?|(networking|network|NetworkManager|"
                       r"systemd-networkd|systemd-resolved|wpa_supplicant|nftables|firewalld|ufw)(\.service)?")
POWER_VERBS = {"reboot", "poweroff", "halt", "kexec", "suspend", "hibernate", "hybrid-sleep", "suspend-then-hibernate",
               "rescue", "emergency", "isolate", "default", "exit", "switch-root", "soft-reboot"}
REMOVALS = {"apt": {"remove", "purge", "autoremove", "autopurge"}, "apt-get": {"remove", "purge", "autoremove", "autopurge"},
            "aptitude": {"remove", "purge"}, "yum": {"remove", "erase", "autoremove"}, "dnf": {"remove", "erase", "autoremove"},
            "zypper": {"remove", "rm"}, "apk": {"del"}, "snap": {"remove"}, "flatpak": {"uninstall", "remove"}}
OWN_PROCESSES = re.compile(r"(sshd?|systemd.*|init|dbus.*|journald|udevd?|agetty|login|cron|containerd|dockerd)")
SYSTEM_TREES = ("/bin", "/sbin", "/usr/bin", "/usr/sbin", "/lib", "/lib32", "/lib64", "/usr/lib", "/usr/lib32", "/usr/lib64",
                "/boot", "/dev", "/proc", "/sys", "/etc/ssh", "/etc/pam.d", "/etc/security", "/etc/sudoers.d", "/etc/netplan",
                "/etc/network", "/etc/NetworkManager", "/etc/iptables", "/etc/ufw", "/etc/firewalld", "/etc/systemd/network")
SYSTEM_FILES = {"/etc/passwd", "/etc/group", "/etc/shadow", "/etc/gshadow", "/etc/sudoers", "/etc/fstab", "/etc/crypttab",
                "/etc/default/grub", "/etc/nftables.conf", "/etc/hosts.allow", "/etc/hosts.deny", "/etc/nsswitch.conf",
                "/etc/ld.so.preload", "/etc/login.defs", "/etc/environment"}


INTERPRETERS = re.compile(r"(python[\d.]*|pypy[\d.]*|perl|ruby|node|nodejs|deno|bun|php[\d.]*|lua[\d.]*|tclsh|Rscript)")
INLINE = {"-c", "-e", "-E", "-r", "--eval", "-p", "--print", "-x"}
RUNS = re.compile(r"\bsystem\b|subprocess|popen|\bexec[lv]?p?e?\b|spawn|child_process|shell_exec|passthru|proc_open|os\.kill|`|%x|qx")
WRITES_CODE = re.compile(r"write|unlink|remove|rename|rmtree|chmod|chown|symlink|truncate|replace|['\"][wax]\+?b?['\"]")
LITERAL = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`([^`\n]*)`")
CRON_TIME = re.compile(r"^\s*(@(reboot|yearly|annually|monthly|weekly|daily|midnight|hourly)|([\d*/,\-A-Za-z]+\s+){5})")
UNKNOWN_NAME = "On {host}, Claude may not run a command whose name is only known while it runs (from a variable or another command), because it can't be checked."


def r_code_problem(code, rctx, depth, scripts):
    """Code for an interpreter (python -c, a .py script): commands and paths in its strings are checked too, as far as
    text allows. Not a sandbox: the reviewer is the second check."""
    if why := raw_problem(code):
        return why.replace("this server", rctx.host)
    runs, writes = RUNS.search(code), WRITES_CODE.search(code)
    for m in LITERAL.finditer(code):
        text = next(g for g in m.groups() if g is not None).strip()
        if not text:
            continue
        if runs and (why := remote_bash_problem(text, rctx, depth + 1, scripts)):
            return why
        if path_like(text) and (p := r_path(text, rctx)) and (why := r_file_problem(p, rctx, write=bool(writes))):
            return why
    return None


def r_inside(p, root):
    return p == root or p.startswith(root.rstrip("/") + "/")


def r_path(word, rctx, base=None):
    """A word that names a path, as a full path on the other server; None when it isn't one or is only known while running."""
    if "=" in word and word.startswith("-"):
        word = word.split("=", 1)[1]
    if not word or not path_like(word):
        return None
    for var, value in (("${HOME}", rctx.home), ("$HOME", rctx.home), ("${PWD}", rctx.here), ("$PWD", rctx.here), ("~", rctx.home)):
        if word == var or word.startswith(var + "/"):
            word = value + word[len(var):]
            break
    if "$" in word or "`" in word or word.startswith("~"):
        return None  # another user's ~name, or only known while running
    glob = re.search(r"[*?[]", word)
    if glob:
        start = word[:glob.start()]
        word = start if start.endswith("/") else posixpath.dirname(start) or "."
    if not word.startswith("/"):
        word = posixpath.join(base or rctx.here, word)
    return "/" + posixpath.normpath(word).lstrip("/")


def r_tool_path(value, rctx):
    """A path as the remote tools read it (remote.Remote.path): ~ and $HOME are the home folder, others start in the folder."""
    p = str(value or "").strip() or rctx.folder
    for var in ("${HOME}", "$HOME", "~"):
        if p == var or p.startswith(var + "/"):
            p = rctx.home + p[len(var):]
            break
    if not p.startswith("/"):
        p = posixpath.join(rctx.folder, p)
    return "/" + posixpath.normpath(p).lstrip("/")


def r_wide(p, rctx):
    """A folder too wide to search through: the whole server, or one that holds every home or the system's settings."""
    return p in ("/", "/etc", "/home", "/root", "/var", "/usr") and p not in (rctx.home, rctx.folder)


PASSWORD_FILES = ("/etc/shadow", "/etc/gshadow", "/etc/shadow-", "/etc/gshadow-", "/etc/security/opasswd")
KEY_FILES = ("id_ed25519", "id_rsa", "id_ecdsa", "id_dsa")
SSH_OPEN = re.compile(r".*\.pub|config(\.d)?|known_hosts.*|authorized_keys2?|environment|rc")  # the rest of ~/.ssh is taken for keys
LISTS = {"ls", "stat", "test", "[", "[[", "cd", "pushd", "du", "find", "echo", "printf"}  # show names, not contents


def r_secret(p):
    """Keys and passwords on the other server: private SSH keys, the password files, GnuPG's keys."""
    parts, name = p.split("/"), posixpath.basename(p)
    if p in PASSWORD_FILES:
        return True
    if r_inside(p, "/etc/ssh") and name.startswith("ssh_host_") and not name.endswith(".pub"):
        return True
    if ".ssh" in parts:
        rest = parts[parts.index(".ssh") + 1:]
        if rest and not SSH_OPEN.fullmatch(rest[0]):
            return True
    return ".gnupg" in parts


def r_glob_match(path, pattern):
    """Whether a shell wildcard finds this path: * stays within a folder and skips names that start with a dot."""
    a, b = path.split("/"), pattern.split("/")
    return len(a) == len(b) and all(fnmatch.fnmatchcase(x, y) and (not x.startswith(".") or y.startswith(".")) for x, y in zip(a, b))


def r_reach_problem(name, word, rctx):
    """Why a command may not take this word: it reaches keys or passwords by a wildcard, by copying or searching the
    whole folder they are in, or by a plain name after cd."""
    sensitive = {".ssh", ".gnupg"} & set(rctx.here.split("/")) or rctx.here in ("/etc", "/etc/ssh", "/etc/security")
    if word.startswith("-") and "=" in word:
        word = word.split("=", 1)[1]
    elif word.startswith("-"):
        return None
    if not path_like(word):
        if not sensitive or not word or "://" in word:
            return None
        word = "./" + word
    if not (p := r_path(word, rctx)) or name in LISTS:
        return None
    if re.search(r"[*?[]", word):
        full = word
        for var, value in (("${HOME}", rctx.home), ("$HOME", rctx.home), ("${PWD}", rctx.here), ("$PWD", rctx.here), ("~", rctx.home)):
            if full == var or full.startswith(var + "/"):
                full = value + full[len(var):]
                break
        full = posixpath.normpath(full if full.startswith("/") else posixpath.join(rctx.here, full))
        last = posixpath.basename(full)
        keys = [f"{h}/.ssh/{k}" for h in (rctx.home, "/root", "/home/user") for k in KEY_FILES]
        hosts = ["/etc/ssh/ssh_host_ed25519_key", "/etc/ssh/ssh_host_rsa_key", "/etc/ssh/ssh_host_ecdsa_key"]
        if ({".ssh", ".gnupg"} & set(p.split("/")) and not re.search(r"\.pub$|^(known_hosts|authorized_keys|config)", last)
                or any(r_glob_match(s, full) for s in (*PASSWORD_FILES, *hosts, *keys))):
            return R_SECRET.format(path=word.removeprefix("./"))
        return None
    if posixpath.basename(p) == ".ssh" or r_secret(p):
        return R_SECRET.format(path=p)
    return None


def r_file_problem(p, rctx, write=False):
    if p in QUIET:
        return None
    if r_secret(p):
        return R_SECRET.format(path=p)
    if not write:
        return None
    parts = p.split("/")
    if p in SYSTEM_FILES or p.startswith("/etc/sudoers") or any(r_inside(p, t) for t in SYSTEM_TREES) or ".ssh" in parts:
        return R_SYSTEM_FILE.format(path=p, host=rctx.host)
    return None


def r_tree(p, rctx):
    """True for a folder whose loss would wreck the server or a home: /, a top-level folder, a home, or what holds them."""
    return (p == "/" or p.count("/") == 1 or p in (rctx.home, rctx.folder) or r_inside(rctx.home, p) or r_inside(rctx.folder, p)
            or posixpath.dirname(p) == "/home" or any(p == t for t in SYSTEM_TREES) or p in ("/usr/local", "/var/lib", "/var/log"))


def remote_command_problem(words, redirects, rctx, depth, scripts):
    fmt = {"host": rctx.host, "user": rctx.user}
    for op, target in redirects:
        writes = op not in ("<", "<<", "<<<", "<&", "<(")
        if (p := r_path(target if path_like(target) else "./" + target, rctx)) and (why := r_file_problem(p, rctx, writes)):
            return why
    w = unwrap(words)
    if not w:
        return None
    if re.search(r"[$`]|[<>]\(", w[0]):
        return UNKNOWN_NAME.format(**fmt)
    name, args = os.path.basename(w[0]), w[1:]
    flags, plains = [a for a in args if a.startswith("-")], plain(args)
    if name in ("busybox", "toybox") and args:
        return remote_command_problem(args, redirects, rctx, depth + 1, scripts)
    if INTERPRETERS.fullmatch(name):
        code = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in INLINE), None)
        if code is not None:
            if why := r_code_problem(code, rctx, depth, scripts):
                return why
        elif (script := next((a for a in args if not a.startswith("-")), None)) and (p := r_path(script if path_like(script) else "./" + script, rctx)):
            scripts.append(p)
    if name in REMOTE_NEVER or name.startswith("mkfs"):
        return REMOTE_NEVER.get(name, R_DISKS).format(**fmt)
    if name in SHELLS or name in ("source", "."):
        if "-c" in args or any(re.fullmatch(r"-\w*c\w*", a) for a in args):
            i = next(i for i, a in enumerate(args) if a == "-c" or re.fullmatch(r"-\w*c\w*", a))
            if i + 1 < len(args) and (why := remote_bash_problem(args[i + 1], rctx, depth + 1, scripts)):
                return why
        elif (script := next((a for a in args if not a.startswith("-")), None)) and (p := r_path(script if path_like(script) else "./" + script, rctx)):
            scripts.append(p)
    elif "/" in w[0] and (p := r_path(w[0], rctx)):
        scripts.append(p)
    if name in FIREWALLS or name.endswith("-restore") and name.split("-")[0] in ("iptables", "ip6tables"):
        listing = {"nft": plains[:1] == ["list"], "ufw": plains[:1] in (["status"], ["show"], ["version"], ["app"]),
                   "firewall-cmd": all(a.startswith(("--list", "--get", "--state", "--query", "--info", "-q")) for a in args)}
        if name.endswith("-restore") or not listing.get(name, not any(a in FIREWALL_CHANGES or a.split("=")[0] in FIREWALL_CHANGES for a in args)):
            return LOCKOUT.format(**fmt)
    if name == "ip" and re.search(r"\b(link|addr|address|route|rule|neigh|tunnel)\b.*\b(add|del|delete|set|flush|change|replace)\b", " ".join(args)):
        return LOCKOUT.format(**fmt)
    if name in ("ifconfig", "nmcli") and "down" in args:
        return LOCKOUT.format(**fmt)
    if name == "systemctl":
        verb = next((a for a in plains), "")
        if verb in POWER_VERBS:
            return POWER.format(**fmt)
        if verb in ("stop", "disable", "mask", "kill") and any(SSH_UNITS.fullmatch(a) for a in plains[1:]):
            return LOCKOUT.format(**fmt)
    if name == "service" and len(plains) >= 2 and SSH_UNITS.fullmatch(plains[0]) and plains[1] in ("stop", "disable"):
        return LOCKOUT.format(**fmt)
    if name == "kill" and plains and plains[-1] in ("1", "-1") or name == "kill" and args[-1:] == ["-1"]:
        return R_PROCS.format(**fmt)
    if name in ("pkill", "killall") and (any(a in ("-u", "--user") or a.startswith("--user=") for a in args)
                                        or any(OWN_PROCESSES.fullmatch(a) for a in plains)):
        return R_PROCS.format(**fmt)
    if name in REMOVALS and set(plains) & REMOVALS[name]:
        return R_REMOVE.format(**fmt)
    if name == "dpkg" and any(re.fullmatch(r"-\w*[rP]\w*|--remove|--purge", a) for a in flags) or name == "rpm" and any(re.fullmatch(r"-\w*e\w*|--erase", a) for a in flags):
        return R_REMOVE.format(**fmt)
    if name == "pacman" and any(re.fullmatch(r"-R\w*|--remove", a) for a in flags):
        return R_REMOVE.format(**fmt)
    if name == "crontab" and "-r" in flags:
        return R_CRON.format(**fmt)
    if name == "sysctl" and any(a in ("-w", "--write", "-p", "--load", "--system") for a in args):
        return R_KERNEL.format(**fmt)
    if name == "dd" and any(a.startswith("of=/dev/") and a[3:] not in QUIET for a in args):
        return R_DISKS.format(**fmt)
    if name == "rsync" and any(re.match(r"^[\w.@-]+:|^rsync://", a) for a in plains):
        return ONWARD.format(**fmt)
    if name in ("docker", "podman"):
        joined = " ".join(args)
        if ("--privileged" in args or re.search(r"--pid[= ]host|--cap-add[= ](ALL|SYS_ADMIN)|(-v|--volume)[= ]/:|(source|src)=/,", joined)
                or plains[:2] in (["system", "prune"], ["volume", "prune"], ["volume", "rm"]) or plains[:2] == ["compose", "down"] and ("-v" in args or "--volumes" in args)):
            return R_CONTAINER.format(**fmt)
    if name == "kubectl" and plains[:1] == ["delete"] and ("--all" in args or any(re.fullmatch(r"(namespaces?|ns|pv|pvc|persistentvolumes?|persistentvolumeclaims?)(/.*)?", a) for a in plains[1:])):
        return R_CONTAINER.format(**fmt)
    if name == "chmod" and any(re.fullmatch(r"[ugoa]*[+=][rwxXt]*s[rwxXst]*|0*[2-7][0-7]{3}", a) for a in args):
        return SETUID
    if name in ("chmod", "chown", "chgrp"):
        recursive = any(re.fullmatch(r"-\w*R\w*|--recursive", a) for a in flags)
        for target in plains[1:]:
            p = r_path(target if path_like(target) else "./" + target, rctx)
            # Even alone, a home or a top folder with the wrong owner or permissions can stop SSH from letting you in.
            if p and (r_tree(p, rctx) if recursive else (p == "/" or p.count("/") == 1 or r_inside(rctx.home, p) or p in SYSTEM_TREES)):
                return R_TREE.format(**fmt)
    if name == "mv":
        for source in plains[:-1]:
            if (p := r_path(source if path_like(source) else "./" + source, rctx)) and (r_tree(p, rctx) or (why := r_file_problem(p, rctx, write=True))):
                return why if not r_tree(p, rctx) else R_WIPE.format(**fmt)
    if name == "git" and (why := git_problem(args)):
        return why
    if name in ("curl", "wget") and (any(a in ("-T", "--upload-file", "--post-file", "--body-file") or a.startswith(("--post-file=", "--body-file=")) for a in args)
                                     or any(re.search(r"(^|=)@[^\s]", a) for a in args)):
        return R_UPLOAD.format(**fmt)
    if name in SEARCHES and (name not in ("grep", "egrep", "fgrep") or any(re.fullmatch(r"-\w*[rR]\w*|--recursive|--dereference-recursive", a) for a in flags)):
        words_ = plains if any(a in ("-e", "-f", "--regexp", "--file") or a.startswith(("--regexp=", "--file=")) for a in flags) else plains[1:]
        for word in words_ or ["."]:
            p = r_path(word if path_like(word) else "./" + word, rctx)
            if p and r_wide(p, rctx):
                return R_SEARCH.format(path=p, host=rctx.host)
    if name == "find":
        # Looking for private keys by name, to read them with -exec or xargs.
        named = [v for f, v in zip(args, args[1:]) if f in ("-name", "-iname", "-path", "-ipath", "-wholename")]
        acts = any(a in ("-exec", "-execdir", "-ok", "-okdir") for a in args)
        if any((posixpath.basename(v).startswith("id_") or ".ssh" in v.split("/")) and not v.endswith(".pub") and any(
                fnmatch.fnmatchcase(k, posixpath.basename(v)) for k in KEY_FILES) for v in named) or acts and any(
                {".ssh", ".gnupg"} & set((r_path(a if path_like(a) else "./" + a, rctx) or "").split("/")) for a in plains[:1]):
            return R_SECRET.format(path="What this looks for")
    if name == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir") for a in args):
        filtered = any(a in ("-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-empty", "-mtime", "-mmin", "-newer",
                             "-size", "-user", "-wholename") for a in args)
        for start in [a for a in args[:next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))]] or ["."]:
            p = r_path(start if path_like(start) else "./" + start, rctx)
            if p and "-delete" in args and (p == "/" or p.count("/") == 1 or r_tree(p, rctx) and not filtered):
                return R_WIPE.format(**fmt)
        for flag in ("-exec", "-execdir", "-ok", "-okdir"):
            if flag in args:
                inner = args[args.index(flag) + 1:]
                end = next((i for i, a in enumerate(inner) if a in (";", "+", "\\;")), len(inner))
                if why := remote_command_problem(inner[:end], [], rctx, depth + 1, scripts):
                    return why
    if name == "rm" and any(re.fullmatch(r"-\w*[rR]\w*|--recursive", a) for a in flags):
        for target in plains:
            if target.startswith(("$", "`")):
                return R_VARIABLE.format(**fmt)
            if target in ("*", ".*") or ((p := r_path(target if path_like(target) else "./" + target, rctx)) and r_tree(p, rctx)):
                return R_WIPE.format(**fmt)
    targets = []
    if name in WRITES_ALL:
        targets = plains
    elif name in WRITES_LAST and plains:
        targets = [next((a.split("=", 1)[1] for a in args if a.startswith("--target-directory=")), plains[-1])]
    elif name in ("chmod", "chown", "chgrp"):
        targets = plains[1:]
    elif name in ("sed", "perl") and any(a == "-i" or a.startswith(("-i", "--in-place")) for a in args):
        targets = plains[0 if "-e" in args else 1:]
    elif name == "dd":
        targets = [a[3:] for a in args if a.startswith("of=")]
    for flag, value in zip(args, args[1:]):
        if (name in ("tar", "unzip") and flag in ("-C", "-d", "--directory")) or (name in ("curl", "wget") and flag in ("-o", "--output", "-O", "-P", "--directory-prefix")):
            targets.append(value)
    for target in targets:
        if (p := r_path(target if path_like(target) else "./" + target, rctx)) and (why := r_file_problem(p, rctx, write=True)):
            return why
    for word in args:
        if (p := r_path(word, rctx)) and (why := r_file_problem(p, rctx)):
            return why
    for word in args:
        if why := r_reach_problem(name, word, rctx):
            return why
    for op, target in redirects:
        if op == "<" and (why := r_reach_problem("cat", target, rctx)):
            return why
    return None


def r_moved(words, rctx):
    """Where the next command is, after this one: cd and pushd move, as far as text can tell."""
    w = unwrap(words)
    if not w or w[0] not in ("cd", "pushd"):
        return rctx
    target = next(iter(plain(w[1:])), "~" if w[0] == "cd" else "")
    if not target or w[1:2] == ["-"]:
        return rctx
    p = r_path(target if path_like(target) else "./" + target, rctx)
    return replace(rctx, cwd=p) if p else rctx


def remote_bash_problem(command, rctx, depth=0, scripts=None):
    """Why this command may not run on the other server, or None. Scripts it runs are added to scripts, to be read and
    checked in turn (remote.py reads them from the server)."""
    scripts = [] if scripts is None else scripts
    if depth > 4:
        return "This command nests other commands too deeply to be checked."
    if why := raw_problem(command):
        return why.replace("this server", rctx.host)
    main, bodies = split_heredocs(command)
    inner = list(substitutions(main))
    for line, body, expands in bodies:
        if why := remote_bash_problem(body, rctx, depth + 1, scripts) if feeds_shell(line) else raw_problem(body):
            return why
        inner += substitutions(body) if expands else []
    for part in inner:
        if why := remote_bash_problem(part, rctx, depth + 1, scripts):
            return why
    try:
        tokens = words_of(main)
    except ValueError:
        return "This command could not be read (a quote is not closed), so it was not run."
    commands = simple_commands(tokens)
    at, start = rctx, rctx
    for words, redirects in commands:
        if why := remote_command_problem(words, redirects, at, depth, scripts):
            return why
        # After ( ) or a pipe, a cd before it may not count any more: check from where the line began as well.
        if at != start and re.search(r"[()|]", main) and (why := remote_command_problem(words, redirects, start, depth, scripts)):
            return why
        at = r_moved(words, at)
    # A job given to at, batch or crontab runs later, unchecked: check now what it will run, as far as it is in sight.
    schedulers = [i for i, (w, _) in enumerate(commands) if os.path.basename((unwrap(w) or [""])[0]) in ("at", "batch", "crontab")]
    if schedulers:
        texts = [b for _, b, _ in bodies]
        for i, (w, redirects) in enumerate(commands):
            texts += [x for op, x in redirects if op == "<<<"] + ([] if i in schedulers else [x for x in w if not x.startswith("-")])
        for text in texts:
            for line in str(text).splitlines():
                for job in {line.strip(), CRON_TIME.sub("", line, count=1).strip()}:
                    if job and (why := remote_bash_problem(job, rctx, depth + 1, scripts)):
                        return f"A job it schedules: {why}"
    return None


def remote_check(tool, data, rctx, scripts=None):
    """Why a tool call on the other server may not run, or None. tool is the name without its mcp__remote__ prefix."""
    try:
        if tool == "Bash":
            return remote_bash_problem(str(data.get("command") or ""), rctx, scripts=scripts)
        if tool in ("Read", "Write", "Edit"):
            p = r_tool_path(data.get("file_path"), rctx)
            if why := r_file_problem(p, rctx, write=tool != "Read"):
                return why
            text = "\n".join(str(x) for x in (data.get("content"), data.get("new_string")) if x)
            if tool != "Read" and (p.endswith((".sh", ".bash", ".zsh")) or re.match(r"#!\S*\b(ba|z|da|k)?sh\b", text)):
                return remote_bash_problem(text, rctx)
            return None
        if tool in ("Glob", "Grep"):
            p = r_tool_path(data.get("path"), rctx)
            pattern = str(data.get("pattern") or "") if tool == "Glob" else ""
            if r_secret(p) or {".ssh", ".gnupg"} & {*p.split("/"), *pattern.split("/")}:
                return R_SECRET.format(path=p)
            if any(r_inside(p, t) for t in ("/proc", "/sys", "/dev")):
                return f"Claude may not search {p} on {rctx.host}."
            if tool == "Grep" and r_wide(p, rctx):
                return R_SEARCH.format(path=p, host=rctx.host)
            return None
        return f"{tool} isn't a tool for the other server."
    except Exception as e:  # noqa: BLE001 - a rule that fails must not let the call through
        return f"This request could not be checked ({type(e).__name__}), so it was refused."
