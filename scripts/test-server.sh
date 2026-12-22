#!/bin/sh
# Runs the mail service's tests in the same Python image the service ships
# in, so the TLS and SQLite checks see the same OpenSSL and SQLite.
#   scripts/test-server.sh
set -e
cd "$(dirname "$0")/.."

python_image=$(awk '/^FROM python:/ {print $2}' server/Dockerfile)

docker run --rm --volume "$PWD:/src" --workdir /src/server "$python_image" sh -c '
    # Without openssl the IMAP and sync tests skip themselves.
    apk add --no-cache tzdata openssl >/dev/null
    pip install --quiet --no-cache-dir -r requirements.txt -r requirements-dev.txt
    python -m unittest discover -s tests
'
