# The Kevin Email mail service (server/kevinmail). Same base as the
# kevin-server images: Alpine carries no unpatched HIGH findings. Pinned by
# digest.
#
# Build context is server/:
#   docker build -t kevin-mail server/
FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b

# tzdata: Kevin's prompts and the briefing think in the house's time
# (zoneinfo with KEVINMAIL_TZ or TZ, set in the Deployment); Alpine ships no
# zone files without it.
RUN apk upgrade --no-cache && apk add --no-cache tzdata

# Fail the build, not the first connection, if the base drifts:
#  - post-quantum TLS (X25519MLKEM768) to the providers needs OpenSSL 3.5+;
#  - the store's FTS5 contentless_delete needs SQLite 3.43+ (Debian bookworm
#    has 3.40, so stay on Alpine or as new).
RUN python -c "import ssl, sqlite3, sys, zoneinfo; \
print(ssl.OPENSSL_VERSION, 'sqlite', sqlite3.sqlite_version); \
zoneinfo.ZoneInfo('Europe/Paris'); \
sys.exit(0 if ssl.OPENSSL_VERSION_INFO[:2] >= (3, 5) \
         and sqlite3.sqlite_version_info >= (3, 43) else 1)"

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip
COPY kevinmail ./kevinmail

# Pod Security "restricted": a fixed non-root user, nothing to write but /data.
RUN adduser -D -H -u 10001 kevinmail && mkdir /data && chown 10001:10001 /data
USER 10001:10001

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    KEVINMAIL_PORT=8080 \
    KEVINMAIL_METRICS_PORT=9100
EXPOSE 8080 9100
CMD ["python", "-m", "kevinmail.main"]
