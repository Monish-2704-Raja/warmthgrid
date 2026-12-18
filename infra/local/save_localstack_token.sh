#!/bin/sh
# Saves a LocalStack auth token to infra/local/.localstack.env (git-ignored, readable only by you)
# without showing it on screen or putting it in shell history. Works in sh, bash and zsh.
set -eu
dir=$(cd "$(dirname "$0")" && pwd)
out="$dir/.localstack.env"
printf 'Paste your LocalStack auth token, then press Return (it will not be shown): '
stty -echo
trap 'stty echo' EXIT INT TERM
IFS= read -r token
stty echo
printf '\n'
case "$token" in
  ''|*[!A-Za-z0-9_.-]*) echo "That does not look like a token (empty, or contains spaces or symbols). Nothing saved." >&2; exit 1 ;;
esac
umask 077
printf 'LOCALSTACK_AUTH_TOKEN=%s\n' "$token" > "$out"
echo "Saved to $out (only you can read it)."
