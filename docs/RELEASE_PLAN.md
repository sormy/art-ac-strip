# Release plan

Ship prebuilt firmware so people can flash a strip without installing ESP-IDF. **Not started**, apart
from the HACS mirror, which runs.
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
- The tag becomes the firmware version, so `ota` and Home Assistant show it.
- Builds the variants, packs them, writes notes from the template, and publishes the release.
- Copies the images to GitHub Pages for the browser flasher.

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

## Variants

Release builds only, one per BLE security mode, each with the default open-LAN Wi-Fi and the stock
board:

| Variant    | Who it's for                                  |
| ---------- | --------------------------------------------- |
| `bonded`   | most people — one phone or Home Assistant     |
| `hmac-cmd` | Home Assistant with several Bluetooth proxies |
| `open`     | the bench — anyone nearby can switch it       |

Debug builds are never published: they contain the `debug` backdoor. A different outlet count or pin
wiring, BLE-only or Wi-Fi-only, or an `hmac` LAN means building from source.

## Release files

For each variant, one archive:

```
art-ac-strip-v2026.12.07-bonded.zip
├── art-ac-strip-bonded-factory.bin   # first flash over USB, written at 0x0
└── art-ac-strip-bonded.bin           # over-the-air updates
```

Plus `SHA256SUMS`. Images aren't signed; checksums plus GitHub's HTTPS is the trust level, the same
as building it yourself.

The browser flasher can't read release assets (GitHub sends no CORS headers), so the raw images also
go to GitHub Pages.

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

## Cheat sheet (release template)

`.github/release-template.md`, filled in by the workflow:

> **Install from your browser** — Chrome or Edge, no software: open the
> [flasher](https://sormy.github.io/art-ac-strip/), plug the XIAO in over USB, pick a variant, click
> Install.
>
> **Or from a terminal** (only [uv](https://docs.astral.sh/uv/) needed):
>
> ```
> uvx esptool --chip esp32c3 write-flash 0x0 art-ac-strip-bonded-factory.bin
> ```
>
> **Update an installed strip over Bluetooth:**
>
> ```
> uvx --from "git+https://github.com/sormy/art-ac-strip#subdirectory=cli" \
>     art-ac-strip ota art-ac-strip-bonded.bin
> ```
>
> **Which variant?** `bonded` unless you know you need another — see
> [Which security mode?](https://github.com/sormy/art-ac-strip#which-security-mode).
>
> ⚠️ **Mains voltage.** Read
> [HARDWARE.md](https://github.com/sormy/art-ac-strip/blob/main/docs/HARDWARE.md) before opening a
> strip.
>
> **Changes** — commit list since the last release.

## Browser flasher

One page on GitHub Pages using [ESP Web Tools](https://esphome.github.io/esp-web-tools/): an Install
button per variant, the mains warning, and a link to the release. Each variant has a small manifest
pointing at its factory image.

## Docs to update

- README Quick start: browser flash, then OTA. Building from source moves to `firmware/README.md`.
- `docs/RELEASE.md` (new, short): how releases work and how to cut one by hand.

## Checklist

**1. CI**

- [ ] `ci.yml`: firmware tests + coverage, every release variant compiles, one debug build, CLI and
      hass `make`.
- [ ] Toolchain, ccache, and uv caches; check a warm run finishes in a few minutes.
- [ ] Python pinned for the toolchain.

**2. Versioning**

- [ ] Firmware version comes from the tag (`PROJECT_VER`), falling back to the commit for local
      builds.
- [ ] `ota` and Home Assistant show it.
- [ ] The same tag stamps `cli/pyproject.toml` and the hass `manifest.json`, so all three share one
      version. PyPI and the HACS mirror stay in the existing TODO item.

**3. Release**

- [ ] `release.yml`: weekly schedule, manual trigger, skip when nothing changed.
- [ ] Date tag, variant matrix, zip per variant, `SHA256SUMS`.
- [ ] Release notes from the template + commit list.

**4. Flasher**

- [ ] Pages site with ESP Web Tools and per-variant manifests, refreshed by each release.
- [ ] Flash a real XIAO from the page in Chrome.

**5. HACS mirror**

- [x] Deploy key on the mirror (write), private key as the `MIRROR_DEPLOY_KEY` secret.
- [x] `hass-mirror.yml`: sync on push to `main` under `hass/`, manual trigger, one run at a time.
- [ ] With versioning: a fine-grained token, and a release in the mirror at each tag.

**6. Docs**

- [ ] README Quick start, `firmware/README.md`, `docs/RELEASE.md`.
- [ ] First release by hand; check the cheat sheet commands work on a clean machine.

## Open questions

1. **Version scheme.** Proposed: date tags (`v2026.12.07`), which fit weekly releases. Semantic
   versions are the alternative, but need someone to decide each bump.
2. **Release day and time.** Proposed: Monday 06:00 UTC.
3. **Pre-releases.** Proposed: mark weekly builds as normal releases. The alternative is marking
   them pre-release and promoting one by hand when it has run on hardware.
