#!/usr/bin/env bash
# validate-app.sh -- the app checks: the analyzer and the Dart tests
# (test/contract_test.dart parses shared/api/examples). CI runs this file.
#
#   ./scripts/validate-app.sh    # from anywhere; needs Flutter 3.50 on PATH
#                                # (app/tool/install_flutter.sh prints where)
set -euo pipefail

main() {
  cd "$(dirname "$0")/../app"
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    # The checkout belongs to another user than the container's root.
    git config --global --add safe.directory '*'
  fi

  flutter pub get --enforce-lockfile
  flutter analyze --no-fatal-infos
  flutter test
  echo "All app checks passed."
}

main "$@"
