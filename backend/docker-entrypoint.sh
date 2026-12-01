#!/bin/sh
# Apply database migrations, then start the server (or whatever command was given).
set -e

echo "Applying database migrations..."
alembic upgrade head

echo "Starting application..."
exec "$@"
