#!/bin/sh
# Installs the Flutter this app is built with, checked against its pinned
# sha256, and prints the folder to put first on PATH. The CI image ships an
# older Flutter whose TLS is not post-quantum (lib/platform/PQ-TLS.md).
#
#   tool/install_flutter.sh [destination]    (default /opt/flutter-<version>)
set -eu
version=3.50.2
# From Flutter's releases_linux.json for this version.
sha256=7a625ddf6a3370342e36e9a8b81092150f02455457ba81a17286e1ad0fd71462
destination=${1:-/opt/flutter-$version}
archive_url=https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/flutter_linux_${version}-stable.tar.xz

if [ ! -x "$destination/bin/flutter" ]; then
  download_folder=$(mktemp -d)
  curl -fsSL --retry 3 -o "$download_folder/flutter.tar.xz" "$archive_url" >&2
  echo "$sha256  $download_folder/flutter.tar.xz" | sha256sum -c - >&2
  mkdir -p "$destination"
  tar -xJf "$download_folder/flutter.tar.xz" -C "$destination" --strip-components=1
  rm -rf "$download_folder"
fi
echo "$destination/bin"
