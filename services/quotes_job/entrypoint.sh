#!/bin/sh
set -e
quotes-migrate
exec supercronic -passthrough-logs /app/crontab
