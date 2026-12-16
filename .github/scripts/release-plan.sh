#!/usr/bin/env bash
# Plans a release for GITHUB_OUTPUT: tag=<vYYYY.MM.DD[.N]>, empty when HEAD has nothing since the last
# release tag; previous=<that tag>; variants=<JSON [{name, settings}]> from `make variants`.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

previous=$(git describe --tags --abbrev=0 --match 'v[0-9]*' 2>/dev/null || true)
if [[ -n "$previous" && -z "$(git rev-list "$previous..HEAD")" ]]; then
    echo "nothing since $previous: no release" >&2
    echo "tag="
    exit 0
fi

base="v$(date -u +%Y.%m.%d)" tag="$base" n=0
while git rev-parse -q --verify "refs/tags/$tag" >/dev/null; do
    n=$((n + 1)) tag="$base.$n"
done

echo "tag=$tag"
echo "previous=$previous"
echo "variants=$(make -s --no-print-directory -C firmware variants | jq -R -s -c \
    'split("\n") | map(select(length > 0) | split(" ") | {name: .[0], settings: (.[1:] | join(" "))})')"
