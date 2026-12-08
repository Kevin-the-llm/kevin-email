#!/bin/sh
# Puts Flutter web's fallback fonts (Roboto and the Noto set: emoji, CJK,
# Arabic, symbols...) into web/fonts/, so the web build serves them from
# the mail host itself. The page's CSP allows fonts from 'self' only, so
# without them any letter the bundled fonts lack would show as an empty box.
#
# Run before "flutter build web" (from app/):
#   tool/fetch_fallback_fonts.sh && flutter build web --no-web-resources-cdn
#
# Each file is checked against tool/fallback_fonts.sha256; any mismatch
# fails the build. web/fonts/ is not committed (about 38 MB).
# After a Flutter upgrade, test/platform/fallback_fonts_test.dart says if the
# engine's list changed; then rebuild the list (see that test).
set -eu
cd "$(dirname "$0")/.."
list=tool/fallback_fonts.sha256
out=web/fonts
base=https://fonts.gstatic.com/s
cfg=$(mktemp)
trap 'rm -f "$cfg"' EXIT
while read -r sum path; do
  f="$out/$path"
  if [ -f "$f" ] && echo "$sum  $f" | sha256sum -c --status -; then continue; fi
  mkdir -p "$(dirname "$f")"
  printf 'url = "%s/%s"\noutput = "%s"\n' "$base" "$path" "$f" >> "$cfg"
done < "$list"
if [ -s "$cfg" ]; then
  curl -fsS --retry 3 --parallel --parallel-max 8 -K "$cfg"
fi
( cd "$out" && sha256sum --quiet -c "../../$list" )
echo "fallback fonts ready: $(wc -l < "$list") files in $out"
