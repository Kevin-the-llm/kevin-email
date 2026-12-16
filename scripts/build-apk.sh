#!/usr/bin/env bash
# Builds the release APK and app bundle (AAB, for Google Play) and signs
# them with the release key from the ANDROID_SIGNING_* secrets (see the
# README). Without them it builds nothing.
# The result is app/kevin-email-<version>.apk and .aab with their .sha256
# files.
#   scripts/build-apk.sh 1.2.0
set -euo pipefail

# 1.2.3 -> 10203. Each part must stay under 100, so a newer version always
# gets a higher build number, which Android and F-Droid require.
build_number_for() {
  local version="$1"
  local major minor patch
  IFS=. read -r major minor patch <<< "$version"
  echo $(( major * 10000 + minor * 100 + patch ))
}

# The newest apksigner in the Android SDK.
find_apksigner() {
  local newest_build_tools
  newest_build_tools=$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)
  echo "$newest_build_tools/apksigner"
}

# True when all four signing secrets are set.
signing_secrets_are_set() {
  local name
  for name in SIGNING_KEYSTORE_BASE64 SIGNING_STORE_PASSWORD SIGNING_KEY_ALIAS SIGNING_KEY_PASSWORD; do
    if [ -z "${!name:-}" ]; then
      return 1
    fi
  done
  return 0
}

main() {
  local version="$1"
  cd "$(dirname "$0")/../app"
  if ! signing_secrets_are_set; then
    # The release still goes out, with the images only.
    echo "The ANDROID_SIGNING_* secrets are not set: no APK this time."
    exit 0
  fi

  local build_number
  build_number=$(build_number_for "$version")
  flutter build apk --release --build-name="$version" --build-number="$build_number"
  flutter build appbundle --release --build-name="$version" --build-number="$build_number"

  # Not local: the EXIT trap runs after main returns, and set -u would
  # then fail on a local that no longer exists.
  keystore_file=$(mktemp)
  trap 'rm -f "$keystore_file"' EXIT
  echo "$SIGNING_KEYSTORE_BASE64" | base64 -d > "$keystore_file"

  local signed_apk="kevin-email-$version.apk"
  "$(find_apksigner)" sign \
    --ks "$keystore_file" \
    --ks-pass env:SIGNING_STORE_PASSWORD \
    --ks-key-alias "$SIGNING_KEY_ALIAS" \
    --key-pass env:SIGNING_KEY_PASSWORD \
    --out "$signed_apk" \
    build/app/outputs/flutter-apk/app-release.apk
  sha256sum "$signed_apk" > "$signed_apk.sha256"
  echo "Signed $signed_apk (build $build_number)"

  # The same key as the APK, so Play App Signing can use it and Play and
  # GitHub installs can update each other.
  local signed_aab="kevin-email-$version.aab"
  jarsigner \
    -keystore "$keystore_file" \
    -storepass:env SIGNING_STORE_PASSWORD \
    -keypass:env SIGNING_KEY_PASSWORD \
    -signedjar "$signed_aab" \
    build/app/outputs/bundle/release/app-release.aab \
    "$SIGNING_KEY_ALIAS"
  sha256sum "$signed_aab" > "$signed_aab.sha256"
  echo "Signed $signed_aab (build $build_number)"
}

main "$@"
