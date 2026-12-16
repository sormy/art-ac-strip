#!/usr/bin/env bash
# Prints the release notes: .github/release-notes.md with TAG and REPO filled in, then the commits
# since PREVIOUS (none for the first release).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
: "${TAG:?}" "${REPO:?}"
PREVIOUS="${PREVIOUS:-}"
export TAG REPO

envsubst '${TAG} ${REPO}' < .github/release-notes.md
echo
if [[ -z "$PREVIOUS" ]]; then
    echo "## Changes"
    echo
    echo "First release."
    exit 0
fi
echo "## Changes since $PREVIOUS"
echo
git log --no-merges --format='- %s (%h)' "$PREVIOUS..HEAD"
