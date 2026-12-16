#!/usr/bin/env bash
# Makes the GitHub Release v<version> at this commit, with the signed APK,
# the app bundle (AAB) and their checksums on it when one was built. The
# release also makes the tag. Needs GH_TOKEN with contents: write.
#   scripts/publish-apk.sh 1.2.0
set -euo pipefail

app_name="kevin-email"
api="https://api.github.com/repos/$GITHUB_REPOSITORY/releases"

# Made as a draft, so a run that stops halfway never leaves a release
# without its APK. Prints the new release's id.
create_draft_release() {
  local version="$1"
  curl -fsS -X POST -H "Authorization: Bearer $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" "$api" \
    -d "{\"tag_name\":\"v$version\",\"target_commitish\":\"$GITHUB_SHA\",\"name\":\"v$version\",\"generate_release_notes\":true,\"draft\":true}" \
    | grep -o '"id": *[0-9]*' | head -1 | grep -o '[0-9]*$'
}

upload_file() {
  local release_id="$1"
  local file_path="$2"
  curl -fsS -X POST -H "Authorization: Bearer $GH_TOKEN" \
    -H "Content-Type: application/octet-stream" \
    --data-binary @"$file_path" \
    "https://uploads.github.com/repos/$GITHUB_REPOSITORY/releases/$release_id/assets?name=$(basename "$file_path")" \
    > /dev/null
}

publish_release() {
  local release_id="$1"
  curl -fsS -X PATCH -H "Authorization: Bearer $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" "$api/$release_id" \
    -d '{"draft":false}' > /dev/null
}

main() {
  local version="$1"
  cd "$(dirname "$0")/../app"

  local release_id
  release_id=$(create_draft_release "$version")
  if [ -z "$release_id" ]; then
    echo "The release was not created." >&2
    exit 1
  fi
  local apk_file="$app_name-$version.apk"
  if [ -f "$apk_file" ]; then
    upload_file "$release_id" "$apk_file"
    upload_file "$release_id" "$apk_file.sha256"
    upload_file "$release_id" "$app_name-$version.aab"
    upload_file "$release_id" "$app_name-$version.aab.sha256"
  else
    echo "No signed APK was built: the release has the images only."
  fi
  publish_release "$release_id"
  echo "Released v$version"
}

main "$@"
