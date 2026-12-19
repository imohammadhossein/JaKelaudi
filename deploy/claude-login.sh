#!/bin/sh
# Signs this server's Claude Code in to a Claude account. Run as root. Nothing to do with accounts on the website.
#   ./claude-login.sh          sign in, or switch to another Claude account
#   ./claude-login.sh status   show which Claude account is used
#   ./claude-login.sh logout   sign out
cd /home/claude || exit 1
as_claude() {
	runuser -u claude -- env -i HOME=/home/claude PATH=/usr/bin:/bin TERM="${TERM:-dumb}" BROWSER=/bin/true DISABLE_AUTOUPDATER=1 \
		/opt/jakelaudi/.venv/lib/python3*/site-packages/claude_agent_sdk/_bundled/claude auth "$@"
}
case "${1:-login}" in
	status) as_claude status; exit ;;
	login) as_claude login --claudeai || exit 1 ;;
	logout) as_claude logout || exit 1 ;;
	*) echo "Use: $0 [login|status|logout]" >&2; exit 2 ;;
esac
systemctl restart jakelaudi   # so running sessions use the new sign-in
as_claude status
