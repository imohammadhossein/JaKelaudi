#!/bin/sh
# Run as root.
#   deploy/accounts.sh                       check /etc/jakelaudi/users.json and list who is in it
#   deploy/accounts.sh reset-password USER   USER chooses a new password at the next sign-in
set -eu
if [ $# -eq 0 ]; then set -- check /etc/jakelaudi/users.json; fi
cd /opt/jakelaudi
exec runuser -u claude -- env -i HOME=/home/claude PATH=/usr/bin:/bin JAK_DATA=/var/lib/jakelaudi JAK_WORKSPACES=/home/claude/projects \
	/opt/jakelaudi/.venv/bin/python -m server.admin "$@"
