#!/usr/bin/env bash
# Publish hass/ to the standalone HACS mirror repo (its ROOT = this repo's hass/).
#
# HACS needs custom_components/<domain>/ + hacs.json at a repo *root*. We develop in the monorepo and
# *generate* the mirror from hass/ on demand — one-way, never hand-edited. Reflects committed history
# (commit hass/ changes first). Pure git, no `gh`.
#
#   hass/scripts/publish-mirror.sh                       # push hass/ -> the mirror's main
#   MIRROR=git@github.com:you/fork.git  hass/scripts/publish-mirror.sh
set -euo pipefail

MIRROR="${MIRROR:-git@github.com:sormy/art-ac-strip-hass.git}"
BRANCH="${BRANCH:-main}"
PREFIX="hass"

cd "$(git rev-parse --show-toplevel)"
[ -f "$PREFIX/hacs.json" ] || { echo "no $PREFIX/hacs.json — run from the monorepo" >&2; exit 1; }

# subtree split rewrites hass/ history with hass/ as root; deterministic + cached, so idempotent.
split="$(git subtree split --prefix="$PREFIX")"

# One-way mirror: the monorepo is the single source of truth, so force the mirror to match.
git push --force "$MIRROR" "$split:refs/heads/$BRANCH"
echo "published $PREFIX/ ($(git rev-parse --short "$split")) -> $MIRROR $BRANCH"

# Release (no gh): HACS installs the latest GitHub *Release*; a repo with none installs from the
# default branch, so main alone works. A versioned release needs a Release object (not just a tag) —
# create it in the mirror's web UI, or via the REST API, at manifest.json's version when you cut one.
