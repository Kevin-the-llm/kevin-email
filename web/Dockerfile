# The web build of the app, served as static files on the mail host (like
# https://mail.example.com). The build context is the repo root:
#
#   docker build -f web/Dockerfile .
#
# It holds no data. The browser calls /v1/ on the same host (the ingress
# sends it to kevin-mail), and signs in at /kevin/api/auth/, which this
# server passes to Kevin's chat server at KEVIN_CHAT_URL. So no CORS and no
# other origin is ever needed.

# Stage 1: the Flutter web build. Same image and same Flutter as CI:
# the image's 3.44, replaced by the pinned 3.50 from tool/install_flutter.sh.
FROM ghcr.io/cirruslabs/flutter@sha256:46691e311715845de03a3ba4753a475476936805b29431b1f00f1816981033f8 AS build
COPY app/tool/install_flutter.sh /tmp/install_flutter.sh
RUN sh /tmp/install_flutter.sh /opt/flutter-pinned
ENV PATH=/opt/flutter-pinned/bin:$PATH
WORKDIR /src
COPY app/ app/
COPY shared/api/ shared/api/
WORKDIR /src/app
# --no-web-resources-cdn: CanvasKit is served from the mail host, not from
# Google's CDN. The page then loads nothing from outside the house, which is
# what the Content-Security-Policy in nginx.conf.template enforces.
# The fallback fonts (emoji, CJK, Arabic, ...) are fetched from gstatic at
# build time with pinned sha256s and served from /fonts/ on the mail host.
# Without them the CSP blocks the fonts, so a missing script fails the build.
RUN git config --global --add safe.directory '*' \
 && if [ ! -f pubspec.lock ]; then echo 'app/pubspec.lock is missing' >&2; exit 1; fi \
 && if [ ! -f tool/fetch_fallback_fonts.sh ]; then echo 'app/tool/fetch_fallback_fonts.sh is missing' >&2; exit 1; fi \
 && flutter pub get --enforce-lockfile \
 && bash tool/fetch_fallback_fonts.sh \
 && flutter build web --release --no-web-resources-cdn --no-source-maps

# Stage 2: nginx as a non-root user (uid 101) on port 8080.
FROM nginxinc/nginx-unprivileged:1.30.6-alpine-slim@sha256:5d8bb9437d74a600ec5dbf90c035451c724dc33eac8d3a71078f6f8612c345f6
# The image fills KEVIN_CHAT_URL into the template at start, writing
# /etc/nginx/conf.d/default.conf. The stock one goes, so a conf.d it can't
# write leaves nginx with no server at all instead of one without the CSP.
USER root
RUN rm /etc/nginx/conf.d/default.conf
USER 101
COPY web/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /src/app/build/web/ /usr/share/nginx/html/
ENV KEVIN_CHAT_URL=http://librechat:3080
EXPOSE 8080
