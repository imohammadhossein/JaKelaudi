#!/bin/sh
# The OpenRouter API key of the helper, the light model behind Improve, Auto and translated replies. Run as root.
#   deploy/helper-key.sh          asks for the key, checks it with OpenRouter and saves it in /etc/jakelaudi/openrouter.key
#   deploy/helper-key.sh remove   deletes it; the helper then uses Claude Haiku, which counts toward your Claude limits
# The key is typed without being shown and never appears in a command line. The app picks it up at once.
set -eu
FILE=/etc/jakelaudi/openrouter.key
if [ "${1:-}" = remove ]; then
	rm -f "$FILE"
	echo "Removed. The helper uses Claude Haiku again."
	exit 0
fi
[ -d /etc/jakelaudi ] || { echo "Install JaKelaudi first: /etc/jakelaudi is missing." >&2; exit 1; }
printf 'Paste your OpenRouter API key (it is not shown) and press Enter: '
stty -echo 2>/dev/null || true
IFS= read -r key || true
stty echo 2>/dev/null || true
echo
key=$(printf '%s' "$key" | tr -d '[:space:]')
case "$key" in
sk-or-*) ;;
*) echo "That isn't an OpenRouter key: they start with sk-or-. Nothing was saved." >&2; exit 1 ;;
esac
# Asking about the key itself costs nothing.
code=$(printf 'header = "Authorization: Bearer %s"\n' "$key" | curl -s -o /dev/null -w '%{http_code}' -K - https://openrouter.ai/api/v1/key || true)
if [ "$code" != 200 ]; then
	echo "OpenRouter didn't accept this key (it answered ${code:-nothing}). Nothing was saved." >&2
	exit 1
fi
umask 027
printf '%s\n' "$key" >"$FILE.new"
chgrp claude "$FILE.new"
chmod 640 "$FILE.new"
mv "$FILE.new" "$FILE"
echo "Saved. The helper now runs on OpenRouter with this key."
