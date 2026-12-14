#!/bin/sh
# Make the data directory writable for the app user, then run the command as that user.
set -e
DATA="${ANALYST_HOME:-/data}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA"
  chown -R analyst:analyst "$DATA" 2>/dev/null || true
  # setpriv changes the user but not the environment: point HOME at the app user's home, or
  # anything that looks in ~ (SDK profiles, gcloud credentials) would try /root and be refused
  export HOME=/home/analyst USER=analyst LOGNAME=analyst
  exec setpriv --reuid=analyst --regid=analyst --init-groups "$@"
fi
exec "$@"
