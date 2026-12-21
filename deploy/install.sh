#!/bin/sh
# Installs or updates JaKelaudi. Run as root. Safe to run again; accounts and sessions are kept.
#   code      /opt/jakelaudi       owned by root, so Claude's sessions can't change the app
#   accounts  /etc/jakelaudi/users.json   names, SSH keys and limits: owned by root, the app only reads it
#   helper    /etc/jakelaudi/openrouter.key   the helper's OpenRouter key, if any: set it with deploy/helper-key.sh
#   data      /var/lib/jakelaudi   passwords, conversations and attachments
#   projects  /home/claude/projects
set -eu
cd "$(dirname "$0")/.."
if ! id claude >/dev/null 2>&1; then
	useradd --create-home --shell /bin/bash --comment "JaKelaudi (Claude Code)" claude
	passwd --lock claude >/dev/null   # nobody signs in to the server as this user
fi
chmod 700 /home/claude
install -d -o claude -g claude -m 700 /home/claude/projects
install -d -m 755 /opt/jakelaudi
rsync -a --delete --chown=root:root --chmod=D755,F644 --exclude __pycache__ server web requirements.txt deploy/claude-user.nft /opt/jakelaudi/
[ -x /opt/jakelaudi/.venv/bin/python ] || python3 -m venv /opt/jakelaudi/.venv
/opt/jakelaudi/.venv/bin/pip install -q -r requirements.txt
/opt/jakelaudi/.venv/bin/python -m compileall -q /opt/jakelaudi/server
# Files created here belong to the claude group, so the app can still read the file after an editor replaced it.
install -d -o root -g claude -m 2750 /etc/jakelaudi
if [ ! -e /etc/jakelaudi/users.json ]; then
	if [ -e /var/lib/jakelaudi/app.db ]; then deploy/accounts.sh export; else cat users.example.json; fi >/etc/jakelaudi/users.new
	chmod 640 /etc/jakelaudi/users.new
	mv /etc/jakelaudi/users.new /etc/jakelaudi/users.json
fi
install -m 644 deploy/jakelaudi.service /etc/systemd/system/jakelaudi.service
systemctl daemon-reload
systemctl enable -q jakelaudi
systemctl restart jakelaudi
