#!/usr/bin/env bash
# Runs a command, and fails when it tried to reach another machine, naming the tests that did (Linux, stage 390):
#   scripts/offline.sh python3 -m pytest rag_pipeline/tests/ -q
# Blocking the network would show nothing: most of the code goes on without a service that does not answer.
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cc -Wall -shared -fPIC -o "$work/count.so" "$(dirname "$0")/count_network_attempts.c" -ldl || exit 1
export NET_ATTEMPTS="$work/attempts"
NET_PROXY_PORT=$(sed -n 's#.*://.*:\([0-9]*\)/*$#\1#p' <<< "${HTTPS_PROXY:-$https_proxy}"); export NET_PROXY_PORT

LD_PRELOAD="$work/count.so" python3 -c 'import socket; socket.getaddrinfo("example.invalid", 80)' 2> /dev/null
grep -q example.invalid "$NET_ATTEMPTS" || { echo "offline.sh: attempts are not counted here"; exit 1; }
: > "$NET_ATTEMPTS"

LD_PRELOAD="$work/count.so" "$@"; status=$?
[ -s "$NET_ATTEMPTS" ] || exit $status
echo "It tried to reach other machines:"; sort "$NET_ATTEMPTS" | uniq -c | sort -rn
exit 1
