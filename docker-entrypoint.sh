#!/bin/sh
# Make the data directory writable for the app user, then run the command as that user.
set -e
DATA="${ANALYST_HOME:-/data}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA"
  chown -R analyst:analyst "$DATA" 2>/dev/null || true
  exec setpriv --reuid=analyst --regid=analyst --init-groups "$@"
fi
exec "$@"
