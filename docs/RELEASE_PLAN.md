# Release plan

Ship prebuilt firmware so people can flash a strip without installing ESP-IDF. **The weekly release
and the HACS mirror run**; CI, versioned HA releases, and the browser flasher are still to do.
Tracked in [TODO.md](TODO.md).

## The idea

- Every push compiles and tests everything.
- Once a week, if anything changed, GitHub builds every variant and publishes a release.
- The release page opens with a cheat sheet: flash from the browser, update over the air, done.
- It all runs on free GitHub capacity — public repos get unlimited Actions minutes.

## Workflows

**`ci.yml` — every push and pull request**

- Firmware: host tests with the coverage gate, plus a compile of every release variant and one debug
  build.
- CLI and hass: `make` (lint, types, tests).
- A newer push to the same branch cancels the older run.

**`release.yml` — weekly, or by hand**

- Runs Monday 06:00 UTC, or from the Actions tab.
- Exits early if there are no commits since the last release tag.
- Tags the release by date: `v2026.12.07`. A second release that day gets `v2026.12.07.1`.
- The tag becomes the firmware version (written to `firmware/version.txt`, ESP-IDF's `PROJECT_VER`),
  so `ota` and Home Assistant show it.
- Builds every variant in parallel, adds `SHA256SUMS`, writes the notes from
  `.github/release-notes.md` plus the commits since the last tag, and publishes the release.
- A manual run with _publish_ unticked builds everything and keeps the files and notes as an artifact.
- Later: copy the images to GitHub Pages for the browser flasher.

**`hass-mirror.yml` — every push to `main` that touches `hass/`, or by hand**

- HACS reads an integration only from `custom_components/` at a repo root, so it's served from a
  generated mirror, [`sormy/art-ac-strip-hass`](https://github.com/sormy/art-ac-strip-hass).
- Runs `hass/scripts/publish-mirror.sh`: subtree-splits `hass/` and force-pushes it to the mirror's
  `main`. One run at a time.
- Pushes with a deploy key: write access on the mirror, private key in the `MIRROR_DEPLOY_KEY`
  secret. `GITHUB_TOKEN` can't push to another repo.
- Without releases, HACS installs the mirror's `main`. Versioned releases need a GitHub Release in
  the mirror at each tag, which a deploy key can't create: that step takes a fine-grained token with
  Contents write on the mirror.

## Variants and files

Every valid combination, release profile, stock board — the 11 that `make variants` lists and the e2e
matrix tests — each in the release and the debug profile. Debug files carry a `-debug` suffix and
the notes warn up front that they contain the `debug` backdoor: for testing, never for security. A
different outlet count or pin wiring means building from source.

Per variant, `art-ac-strip-<variant>-factory.bin` (bootloader, partition table, and app, flashed at
`0x0`; `make factory`) and `art-ac-strip-<variant>.bin` (OTA), plus one `SHA256SUMS`. No zips: one
download, one command. Images aren't signed; checksums plus GitHub's HTTPS is the trust level, the same
as building it yourself.

The browser flasher can't read release assets (GitHub sends no CORS headers), so it will need the raw
images on GitHub Pages.

## Speed

- **ESP-IDF** — cache `firmware/.toolchain`, keyed on a hash of `firmware/scripts/bootstrap.sh`
  (which pins `v6.1.1`). Bumping the pin rebuilds the cache once; every other run restores it in
  about a minute. The same `make` targets run in CI and locally.
- **Compiler** — ccache (`IDF_CCACHE_ENABLE=1`), cached per variant, so unchanged files aren't
  recompiled.
- **Python** — `setup-uv` with its cache; Python pinned to the version the toolchain expects.
- **Variants build in parallel** as a matrix.

Two GitHub limits to know:

- Caches unused for 7 days are evicted. Pushes keep them warm; a quiet week means one cold build
  (~10 min).
- Scheduled workflows pause after 60 days without repo activity. A push re-enables them.

## Release notes

`.github/release-notes.md` is the whole getting-started story for someone who lands on the release
page with 15 minutes: parts, which file, flashing, the wiring diagram, Wi-Fi, Home Assistant, the
button, updates, and what to do when it doesn't work, with copy-paste commands and full download URLs.
Keep it in step with the README and `hass/README.md`.

## Browser flasher

One page on GitHub Pages using [ESP Web Tools](https://esphome.github.io/esp-web-tools/): an Install
button per variant, the mains warning, and a link to the release. Each variant has a small manifest
pointing at its factory image.

## Docs to update

- README Quick start: browser flash, then OTA. Building from source moves to `firmware/README.md`.
- How releases work and how to cut one by hand: [`firmware/README.md`](../firmware/README.md#releases).

## Checklist

**1. CI**

- [ ] `ci.yml`: firmware tests + coverage, every release variant compiles, one debug build, CLI and
      hass `make`.
- [ ] Toolchain, ccache, and uv caches; check a warm run finishes in a few minutes.
- [ ] Python pinned for the toolchain.

**2. Versioning**

- [x] Firmware version comes from the tag (`PROJECT_VER`), falling back to the commit for local
      builds.
- [ ] `ota` and Home Assistant show it.
- [ ] The same tag stamps `cli/pyproject.toml` and the hass `manifest.json`, so all three share one
      version. PyPI and the HACS mirror stay in the existing TODO item.

**3. Release**

- [x] `release.yml`: weekly schedule, manual trigger, skip when nothing changed.
- [x] Date tag, variant matrix, factory and OTA image per variant, `SHA256SUMS`.
- [x] Release notes from the template + commit list.

**4. Flasher**

- [ ] Pages site with ESP Web Tools and per-variant manifests, refreshed by each release.
- [ ] Flash a real XIAO from the page in Chrome.

**5. HACS mirror**

- [x] Deploy key on the mirror (write), private key as the `MIRROR_DEPLOY_KEY` secret.
- [x] `hass-mirror.yml`: sync on push to `main` under `hass/`, manual trigger, one run at a time.
- [ ] With versioning: a fine-grained token, and a release in the mirror at each tag.

**6. Docs**

- [x] README Quick start points to releases; `firmware/README.md` explains them.
- [ ] First release by hand; check the release-notes commands work on a clean machine.

## Open questions

1. **Version scheme.** Proposed: date tags (`v2026.12.07`), which fit weekly releases. Semantic
   versions are the alternative, but need someone to decide each bump.
2. **Release day and time.** Proposed: Monday 06:00 UTC.
3. **Pre-releases.** Proposed: mark weekly builds as normal releases. The alternative is marking
   them pre-release and promoting one by hand when it has run on hardware.
