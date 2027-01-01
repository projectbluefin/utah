---
name: docs-parity
version: "1.0"
last_updated: "2026-11-27"
id: docs-parity
one_line_purpose: Reconcile Utah's README with the docs.projectbluefin.io/utah page before deleting duplicate prose.
entry_point: docs/skills/docs-parity.md
category: meta
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: [skill-improvement]
tags: [docs, readme, projectbluefin.io, renderer, parity, reconciliation]
description: >-
  README is the upstream source for docs.projectbluefin.io/utah; the docs page
  is rendered at build time. Use when the README changes touch what the docs
  page shows, when the docs page gains a live component, or when reconciling
  the two for a release.
on_device: docs/agent/skills/docs-parity.md
metadata:
  type: procedure
---

# README ↔ docs.projectbluefin.io parity

Utah's user-facing docs page at
[`docs.projectbluefin.io/utah`](https://docs.projectbluefin.io/utah) is
rendered at build time by
[`projectbluefin/documentation`](https://github.com/projectbluefin/documentation)'s
`scripts/fetch-readmes.mjs`: it fetches `README.md` from `projectbluefin/utah`
`main` (the `utah` entry of `src/components/image-identities.json`) into
`src/content/utah-readme.md`, which `docs/utah.mdx` imports. `README.md` is
the canonical source of the page's prose; the committed
`src/content/utah-readme.md` is only a seed the build overwrites.

This skill is the reconciliation contract: what the README owns, what the
docs page owns, and how to land changes without either one of them drifting
into the other.

## What the README owns

Everything that is **true of the source repository right now**:

- Identity, architecture, and the two-repository composition with
  `projectbluefin/utah-packages`.
- The honest pre-alpha status, including which artifacts are published: the
  gnome-setup install medium (built monthly from `:stable` by
  `projectbluefin/dakota-iso`), the
  `:testing` consumer tag after `post-testing-e2e` validates a digest, and the
  rolling `:stable` tag that `execute-release.yml` releases behind the release
  gate, re-released by a daily check whenever `:testing` has moved on (kept as the
  interface by the #336 ruling). A rollback pauses automatic releases until a
  maintainer releases by hand.
- The concise Known gaps list (Secure Boot and live-media boot paths, bootc
  update timers, ESP maintenance via `bootctl`, hardware/codec/driver
  validation, CUDA exclusion, incomplete Dakota parity) — one bullet per gap;
  the docs page never carries a long form.
- The "Parity with Dakota" section — Dakota as the parity target, the pointer
  to `baselines/GAP.md` and #1236, and the base-manifest count table.
- Verification record and provenance links (CI runs, screenshots).
- The "Download and image streams" section: the install medium link
  (`utah-installer-latest.raw.xz`) and the hybrid ISO
  (`utah-installer-latest.iso`), each with its SHA-256 checksum and signature
  bundle links, how to write it (Fedora Media Writer first, GNOME Disks,
  Impression, and the verify-and-`dd` commands), the testing-channel medium
  on GHCR, the retired live ISO, the
  pointer to `docs.projectbluefin.io/utah` for live versions and downloads
  (the catalog lives there, not in the README), the canonical flavor set from
  `config/flavors.json`, and the stream table.

## What the docs page owns

What the README **cannot** carry honestly:

- Live versions. Utah's page has no version catalog of its own; the
  `DriverVersionsCatalog` lives on the documentation site's
  `docs/driver-versions.mdx`. Its `utah-testing` snapshot can be empty, so
  don't describe that state in prose: the page lies the moment data lands.
- The Edit-this-page link, which points at `README.md` on `projectbluefin/utah`
  `main` (set by the docs wrapper, not the README).
- Sidebar and routing metadata (`slug: /utah`, position under Images).
- The `## Downloads & Image Versions` cards (`<ProductDownloadsAndVersions
  product="utah" />`). Their data comes from the documentation repository's
  `scripts/fetch-image-releases.mjs`, which names the Utah downloads itself.
  A README download change does not move these cards:
  change them in `projectbluefin/documentation` too.

Keep these out of the docs wrapper, because the README or the site's data
already carries them and a copy drifts: download URLs, the stream table, and
the GNOME version.

## Editing protocol

When changing the README in a way the docs page surfaces:

1. Make the change in `README.md` on a feature branch against
   `upstream/main`.
2. Run `just check`. The package-parity count check
   ([`scripts/check-doc-counts.py`](../../scripts/check-doc-counts.py))
   trips first if the prose drifts from the manifests.
3. Open the PR against `projectbluefin/utah`'s `main` branch (the docs
   renderer fetches `main`). PR title is a Conventional Commit (`docs:`,
   `fix:`, `feat:`); the merge rebuilds the docs site.
4. After the merge, `docs.projectbluefin.io/utah` is updated by the
   documentation repo's next `pages.yml` run (on push and daily),
   which fetches the new README, resolves relative links, and re-renders.
   No browser-side fetch; no silent stale fallback (the renderer's
   contract — see `docs/skills/variant-docs-pages.md` in
   `projectbluefin/documentation`).

When adding or changing a live component on the docs page (a catalog, a
switch-command widget, a download-button):

1. Land the change in `projectbluefin/documentation` first; the renderer
   must be able to fetch the new README without breaking the existing page.
2. Reference the new component from the README's "Download and image
   streams" section (which links `docs.projectbluefin.io/utah`) so users can
   find it from the upstream source.
3. If the new component replaces prose the README is currently carrying,
   delete the prose **after** the docs-side change has rendered and the
   empty state has been visually confirmed.

## What this skill does not cover

- The doc wrapper file (`docs/utah.mdx`) itself — that lives in
  `projectbluefin/documentation`. Utah only owns the README.
- The catalog data source — Utah does not publish driver versions today; when
  it does, that pipeline lives wherever the build artifacts land.
- Markdown renderer bugs in `projectbluefin/documentation` — file them in
  that repo, not here.
