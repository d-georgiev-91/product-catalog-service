#!/bin/sh
# Starts the API container: brings the schema up to date, optionally fills a
# brand new database with demo data, then hands the process over to gunicorn.
set -e

python manage.py migrate --noinput

# Demo environments only; production never sets this.
if [ "$SEED_DEMO_DATA" = "true" ]; then
    python manage.py seed_catalog --if-empty
fi

# exec replaces the shell, so gunicorn receives Docker's stop signal directly.
exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3
