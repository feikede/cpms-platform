#!/bin/sh
set -e
quotes-migrate
exec /usr/local/bin/supercronic -passthrough-logs /app/crontab
