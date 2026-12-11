# GUI resources: sources and usage notes

Retrieval and verification date: **2026-08-11**.

## Official DRAGON BALL LEGENDS assets

| Local file | Upstream URL | Context page | Format / dimensions | SHA-256 |
| --- | --- | --- | --- | --- |
| `official/logo_legends.webp` | <https://dble.bn-ent.net/shared/img/logo_legends.webp> | <https://dble.bn-ent.net/en/> | WebP RGBA, 690 x 400 | `8073267e8afbd1b5e74844d780fb37bd56d62606e71828b3e9a5631eaeea8087` |
| `official/chrono_crystal.webp` | <https://dble.bn-ent.net/shared/img/crystal.webp> | <https://dble.bn-ent.net/en/tournament-of-power/> | WebP RGBA, 64 x 62 | `400730b4aa5f71cdc313c9cdbe71992d4c85003dd3ea1b72e0239b48a2f1c30f` |

These two files were downloaded directly from the official Bandai Namco
DRAGON BALL LEGENDS website. They remain the property of their respective
rights holders and are included only as product-identification/UI resources.
Review the publisher's terms before redistribution or commercial use.

Official site copyright notices:

- ©BIRD STUDIO/SHUEISHA, TOEI ANIMATION
- ©Bandai Namco Entertainment Inc.

## Project-original fallback icons

All files under `icons/*.svg` are small original interface glyphs created for
this project. They are **not official DRAGON BALL LEGENDS artwork**.

In particular:

- `icons/energy.svg` is an original lightning-bolt energy placeholder.
- `icons/zeni.svg` is an original gold coin/Zeni placeholder.
- `icons/cc.svg` is an original generic crystal fallback. Prefer the official
  `official/chrono_crystal.webp` when the real Chrono Crystal image is wanted.
- `icons/medal.svg`, `icons/soul.svg`, `icons/equipment.svg`,
  `icons/ticket.svg`, `icons/exp.svg`, and `icons/friendship.svg` are original
  48 x 48 reward-category glyphs.

`icon_map.json` provides normalized aliases and a deterministic precedence
order for mapping reward names/categories to these files. Short aliases such
as `cc`, `fp`, and `xp` should be matched as complete tokens, as noted in the
mapping file, to prevent false positives.

A targeted search of the official `dble.bn-ent.net` domain did not identify a
standalone official Energy or Zeni icon suitable for direct download. The two
original placeholders above avoid copying unverified third-party artwork.

## Runtime compatibility stars

The following 32 x 32 RGBA PNG files were copied read-only from the existing
disposable runtime copy at
`work/free-runtime-full-copy/_internal/data/assets/`:

| Local file | SHA-256 |
| --- | --- |
| `stars/MChaIco_icnStar.png` | `deb2b2c735d0e46a7c2b8f9cc6b5157f98164770c394451ad985aa79d0fed4f4` |
| `stars/MChaIco_icnRainbowStar.png` | `5a9e8d58de4eccf81124607e7e02352f73189733d2c9bc0c4aa7c2d478bd60a8` |
| `stars/MChaIco_icnPlentyStar.png` | `a0e20c83532039e2721c01eadb1e33d4ad72f8f6009a57329aae5209f5ae0678` |
| `stars/MChaIco_icnGrayStar.png` | `b1399d67c8dd023567318cd3418ad41e4c327aaf4a10946861acc1f84ece60b2` |

Their upstream authorship/licence could not be independently verified from
the runtime package alone. Treat them as internal compatibility resources and
do not redistribute them publicly without a separate rights review.

## Recommended GUI usage

- Use `official/logo_legends.webp` for the header/branding area, preserving its
  aspect ratio and transparent background.
- Use `official/chrono_crystal.webp` at its native size or downscale it; avoid
  aggressive upscaling because the source is 64 x 62.
- Use `icons/energy.svg` and `icons/zeni.svg` as clearly non-official fallback
  badges until official assets with traceable URLs are available.
- Use the star PNGs only where the exact 32 x 32 runtime-style rank indicator
  is needed.
