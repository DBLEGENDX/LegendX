# Remote reward and card artwork

Last checked: 2026-08-11.

## Trust boundary

The DB Legends JSON masters provide stable Unity asset keys, but they do not
provide public pixel URLs. `utils/asset_resolver.py` therefore keeps two
separate layers:

1. the local, authoritative game-master mapping from an ID to an asset key;
2. ordered URL candidates for the third-party community site
   [dblegends.net](https://dblegends.net/).

The site states that it is not affiliated with or endorsed by Bandai Namco or
DIMPS. Remote artwork is optional and is never treated as gameplay truth. If
it cannot be downloaded or validated, the GUI uses an icon bundled under
`gui/resources/`.

## Local master evidence

The resolver discovers masters by table name rather than by their changing
hash filename.

| Master table | Stable ID | Asset key | Example in the current local master |
| --- | --- | --- | --- |
| `item_soul_` | `item_id_` | `icon_asset_name_` | `4:10042` → `Cmn_icnsoul_BLU3` |
| `item_training_` | `item_id_` | `icon_asset_name_` | `5:6` → `TrItm_icn006` |
| `item_equipment_` | `item_id_` | `icon_asset_name_` | `7:100` → `EqIco_100` |
| `item_medal_` | `item_id_` | `icon_asset_name_` | `8:0` → `Cmn_icnMedal_Rare` |
| `item_shard_` | `item_id_` | `icon_asset_name_` | `3:16` → `ZpIco_0016_GokuSS1_01` |
| `character_property_master_` | `character_id_` | `character_asset_name_` | `684` → `0684_ShalletSSG_684` |

Some item tables use `icon_asset_`, `asset_name_`, `plate_asset_name_` or
`card_asset_name_`; the index checks those fields after
`icon_asset_name_`. An absent reward item ID remains unknown. It is not
silently converted to item `0`.

## Observed dblegends.net schemas

These paths were observed in the site's rendered pages or page JavaScript:

| Kind | Observed schema | Evidence |
| --- | --- | --- |
| Compact character icon | `/assets/card_icons/BChaIco_{character_asset_name}.webp` | [character catalog](https://dblegends.net/characters) |
| Medium character icon | `/assets/card_m_icons/MChaIco_{character_asset_name}.webp` | [character detail](https://dblegends.net/character/737) |
| Base card-art layer | `/assets/card_arts/{character_asset_name}/{character_asset_name}_Chara.webp` | [character detail](https://dblegends.net/character/737) |
| Equipment | `/assets/equips/{icon_asset_name}.webp` | [equipment detail](https://dblegends.net/equip/1267) |
| Medal | `/assets/medals/{icon_asset_name}L.webp` | [mission rewards](https://dblegends.net/mission/2605131) |
| Common reward | `/assets/cmn_items/{icon_asset_name}[L].webp` | [mission rewards](https://dblegends.net/mission/2605131) |
| Summon banner | `/assets/gasha/gasha_{series_id}.webp`, then `.png` | [summon catalog](https://dblegends.net/summons) |
| Event banner | `/assets/events/story_event_{creative_image_id}.webp`, then `.png` | [event catalog](https://dblegends.net/events) |

Direct responses checked while establishing the resolver included:

- `Cmn_icnRsoul_RED1L.webp` (available; the non-`L` form was absent);
- `TrItm_icn001.webp` and `TrItm_icn001L.webp` (both available);
- `ZpIco_0000_Goku_01.webp` (available; the `L` form was absent);
- `Cmn_icnMedal_RareL.webp` (available; the non-`L` form was absent);
- `EqIco_1267.webp`;
- `MChaIco_0737_Android17_737.webp`;
- `BChaIco_0737_Android17_737.webp`.

This is why candidates are ordered by the observed family rather than by one
global suffix rule.

## Cache guarantees

`RemoteImageCache`:

- accepts HTTPS only and only `dblegends.net`/`www.dblegends.net` paths below
  `/assets/`;
- rejects credentials, custom ports, query strings and fragments;
- validates redirects against the same allow-list;
- enforces an 8 MiB default limit;
- accepts only PNG, WEBP or JPEG after checking the file signature;
- uses SHA-256 URL keys and atomic replacement;
- records URL, final URL, media type, byte size, digest, ETag and modification
  date in a JSON sidecar;
- verifies cached bytes before reuse.

No network request occurs when creating `DblegendsAssetResolver` or asking it
for candidates. The caller opts in by invoking `RemoteImageCache.fetch()` or
`resolve_first()`.

## Known limits

- Full animated card art is a composition of several layers. The resolver
  exposes the observed `_Chara.webp` base layer plus the two ready-to-display
  card icons; it does not attempt to reproduce the site's animation.
- An asset key can be valid in the game but absent from the community mirror.
  Ordered candidates and bundled fallbacks make that case non-fatal.
- Categories without a master-backed pixel key (notably Chrono Crystal and
  Zeni) are special cases. Chrono Crystal uses the separately sourced official
  local image; Zeni has an observed community candidate plus a local SVG.
