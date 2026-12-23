# Asset licenses

Distribution basis for the public source snapshot is recorded per file in the strict export inventory. Optional artwork absent from the snapshot has a separate review status.

## ButtonPoint skin templates and examples

- Files: the v1 template, Juniper example, guide images and QA artwork produced by `skin-spec/generate.py`
- Origin: programmatic drawings by ButtonPoint contributors. Physical remote diagrams use the application's normalized hotspot geometry.
- License: GPL-3.0-only

The Windows and dual templates also include an editable guide derived from the GPL-3.0-only RC003 photo listed below. RC001 and Chromecast photos use the application fallback and are not copied into these templates. Atlas lettering uses the Aileron Regular subset documented by Pillow. The typeface author permits use, modification and redistribution. The templates contain rasterized lettering and the guide uses ASCII forms where the subset lacks a symbol. [Pillow ImageFont documentation](https://pillow.readthedocs.io/en/stable/reference/ImageFont.html#PIL.ImageFont.load_default) · [Aileron permissions](https://dotcolon.net/fonts/aileron/)

The diagrammed devices and their names identify compatibility. Third-party branding and product identity remain with their owners.

## ButtonPoint chair silhouette icons

- Files: `apps/windows/rc003/src/motedeck/assets/icons/remote-mic*.png` and
  `remote-mic*.ico` (application, window, tray and status variants, including
  the `-on-dark` taskbar variants), the per-size masters in
  `apps/windows/rc003/src/motedeck/assets/icons/sized/`,
  `apps/windows/rc003/installer/wizard-small.png`, and the sidebar and About
  brand mark `apps/windows/rc003/src/motedeck/qml/assets/brand-figure.png`
  with `brand-mark.svg` and `brand-mark-dark.svg`, which reference it.
  `remote-mic-connected.svg` and `remote-mic-unavailable.svg` are not part of
  this set.
- Origin: the black-and-white silhouette of a person reclining in an office
  chair was generated for this project with OpenAI ChatGPT (GPT) AI at the
  request of the repository owner `cherwinyu`. It was adopted on 2026-11-16 as
  the ClickPilot "Scheme B" mark and served as the default application, tray
  and brand icon until 2026-12-14.
- Processing: project contributors processed the generated artwork inside the
  repository into transparent-background masters, matching light and dark
  taskbar variants, error and paused status badges, and per-size derivatives.
  The [icon packer](apps/windows/rc003/build/generate-app-icon.py) packs the
  committed per-size masters into the desktop ICO files and the small
  installer graphic.
- Permission: on 2026-12-23 the repository owner confirmed this origin and
  authorized redistributing these files with ButtonPoint under GPL-3.0-only,
  the same license as this repository. This record does not describe the
  artwork as hand-drawn.
- License: GPL-3.0-only

Quick Setup identifies services by text.

## Retired ButtonPoint geometric icons

The geometric direction indicator previously used for the application, tray,
brand and installer icons was original geometric artwork licensed
GPL-3.0-only, produced by the
[drawing script](apps/windows/rc003/build/draw-buttonpoint-icons.py). Those
default icons were replaced by the chair silhouette icons recorded above. The
drawing script is not part of any build or check and refuses to overwrite the
committed chair silhouette masters.

## Earlier Windows application icons

- Files: `apps/windows/rc003/src/motedeck/assets/icons/remote-mic-connected.svg`,
  `apps/windows/rc003/src/motedeck/assets/icons/remote-mic-unavailable.svg`, and
  the historical `remote-mic.ico` present at the time of approval
- Origin: the maintainer's selected `JANN.library` microphone and
  microphone-off designs, finalized for Remote Mic with `#4AA8FF` strokes
- Copyright owner: the repository maintainer, confirmed on 2026-09-24
- Permission: the owner approved public distribution of these exact finalized
  blue SVGs and the ICO generated from the connected SVG with Remote Mic on
  2026-09-24. This permission applies to those exact files. The current ICO uses the chair silhouette artwork recorded above.

## RC003 product image

- File: `Resources/RC003-remote-photo.png`
- Origin: independently created by the repository maintainer from a personally
  owned RC003 product; no third-party photograph or promotional image was used
- Copyright: Copyright (C) 2026 ClickPilot contributors
- License: GPL-3.0-only, the same license as this repository
- Public redistribution and modification: permitted under GPL-3.0-only

The product name, product appearance and any visible third-party marks remain
the property of their respective owners. They are shown only to identify the
compatible device and do not imply endorsement.

## Windows application screenshots

- Files: `docs/screenshots/settings-buttons.png` and `docs/screenshots/settings-voice.png`
- Origin: captured by the repository maintainer from this repository's own
  Windows application on a personally controlled test system
- Private data: the published copies contain no user identity, local file
  path, device address, account credential, or secret
- Copyright: Copyright (C) 2026 ClickPilot contributors
- License: GPL-3.0-only, the same license as this repository
- Public redistribution and modification: permitted under GPL-3.0-only

Third-party product names visible in the interface are compatibility examples
only. Their names and marks remain the property of their respective owners and
do not imply inclusion in, sponsorship of, or endorsement of this project.

## Current ButtonPoint screenshots

- Files: `docs/screenshots/buttonpoint-buttons.png` and
  `docs/screenshots/buttonpoint-voice.png`.
- Origin: rendered from ButtonPoint's Qt interface in an isolated test
  environment using the remote-selection and HID upgrade probes, with controlled data.
- License: GPL-3.0-only for repository-created interface content. The licensed
  RC003 illustration retains the terms and attribution described above.
- Review: check text, device identifiers, account details and file paths before
  replacing the images.

Three homepage JPEGs previously recorded here are absent from the distribution.
The earlier maintainer permission applied to those exact historical files.
