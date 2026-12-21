"""What Claude may never do here, whoever asks and whatever was approved.

Every tool call passes check() before it runs: runner.py puts it in front of all of Claude Code's tools,
subagents' included, as a PreToolUse hook. No approval, permission rule or mode lets a call skip it. A refused
call goes back to Claude with the reason, and the page shows it.

These are rules read from the text of each call, not a sandbox: a command can still reach something through a
path it only builds while running. So they err on the side of refusing.
"""
import ipaddress
import os
import re
import shlex
from dataclasses import dataclass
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
HEREDOC = re.compile(r"(?<!<)<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
SUBSTITUTION = re.compile(r"\$\(((?:[^()]|\([^()]*\))*)\)|`([^`]*)`|[<>]\(((?:[^()]|\([^()]*\))*)\)")
WRITES_LAST = {"cp", "mv", "install", "ln", "rsync"}
WRITES_ALL = {"touch", "mkdir", "rmdir", "rm", "unlink", "truncate", "tee"}


def raw_problem(text):
    for pattern, why in RAW:
        if pattern.search(text):
            return why
    return None


def split_heredocs(text):
    """The command without heredoc bodies, and each body with the line that feeds it."""
    lines, out, bodies, i = text.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for m in HEREDOC.finditer(line):
            body = []
            while i < len(lines) and (lines[i].lstrip("\t") if m[1] else lines[i]) != m[3]:
                body.append(lines[i])
                i += 1
            i += 1
            bodies.append((line, "\n".join(body)))
    return "\n".join(out), bodies


def strip_comments(text):
    """Drop shell comments: a "#" that starts a word, outside quotes. A "#" inside a word is part of it."""
    out, quote, i = [], None, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            out.append(text[i:i + 2])
            i += 2
            continue
        if quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def words_of(text):
    lex = shlex.shlex(strip_comments(text), posix=True, punctuation_chars=";&|<>()\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def simple_commands(tokens):
    """Split tokens into commands: (words, [(redirect, target)])."""
    out, words, redirects, i = [], [], [], 0
    while i < len(tokens):
        t = tokens[i]
        if t in SEPARATORS:
            if words or redirects:
                out.append((words, redirects))
            words, redirects = [], []
        elif t in REDIRECTS or (t.endswith((">", ">>", "<")) and t.rstrip("<>&|").isdigit()):
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            if not target.startswith(("&", "-")) and not target.isdigit() and target not in SEPARATORS:
                redirects.append((t, target))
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
    for line, body in bodies:
        feeds = unwrap(words_of(line.split("<<")[0]) if line.split("<<")[0].strip() else [])
        if why := (bash_problem(body, ctx, depth + 1) if feeds and os.path.basename(feeds[0]) in SHELLS else raw_problem(body)):
            return why
    for m in SUBSTITUTION.finditer(main):
        if why := bash_problem(next(g for g in m.groups() if g is not None), ctx, depth + 1):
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
