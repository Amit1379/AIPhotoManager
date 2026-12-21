# How AI Photo Manager compares to professional tools

This review benchmarks the app against established photo managers —
**Adobe Lightroom Classic**, **digiKam**, **Immich**, **PhotoPrism** and
**Apple/Google Photos** — and records what was fixed or added in v1.2.0 to
close the gaps that matter for a local, private photo library.

Legend: ✅ comparable · 🟡 partial · ❌ missing

## Library integrity (the non-negotiables)

| Capability | Pro-tool behaviour | Before 1.2 | Now |
|---|---|---|---|
| Never overwrite an original | Name clashes get a suffix; identity checked by content | ❌ "same size" treated as identical — move mode could delete a different photo | ✅ SHA-256 comparison; `_2` suffix on clash; copies opened with exclusive-create |
| Safe move | Rename on same volume; copy→verify→delete across volumes | 🟡 `shutil.move`, no verification | ✅ rename or verified copy; source removed only after hash match |
| Exact-duplicate import guard | Content hash (Lightroom "don't import suspected duplicates", Immich checksum) | ❌ pHash *equality* — silently dropped distinct burst shots | ✅ content hash; near-duplicates only *suggested* |
| Deletes are recoverable | Recycle Bin / app trash | ❌ `os.remove` | ✅ Windows Recycle Bin, else app `.trash/` |
| Sidecars follow files | XMP moves with the image | ❌ | ✅ `.xmp` sidecars travel on copy/move |
| Referential integrity | Cascading deletes | ❌ FK enforcement off; orphan rows | ✅ `PRAGMA foreign_keys=ON` + cascade |

## Metadata

| Capability | Pro tools | Before | Now |
|---|---|---|---|
| Capture time | Full timestamp from `DateTimeOriginal` | ❌ year+month only, `Image DateTime` (edit time) preferred | ✅ full timestamp, correct tag priority, junk dates rejected |
| Video dates | Container `creation_time` | ❌ file mtime | ✅ MP4/MOV `mvhd` parser → filename → mtime |
| Filename dates | Phone/camera patterns | 🟡 date only | ✅ incl. time and Pixel milliseconds |
| Camera / lens / dimensions | Shown and filterable | ❌ | ✅ stored, shown in viewer, camera filter |
| Orientation | Thumbnails and exports upright | ❌ sideways thumbnails | ✅ EXIF orientation applied |
| GPS | Hemisphere-correct, invalid fixes ignored | 🟡 malformed GPS became (0,0) | ✅ validated; "Null Island" rejected |
| Keywords | Hierarchical keywords, XMP `dc:subject` | ❌ column existed, no UI | ✅ keywords edit/filter/bulk-add, written to XMP |
| XMP interoperability | Rating, people, keywords, dates | 🟡 tags/date/location | ✅ adds `xmp:Rating`, `Iptc4xmpExt:PersonInImage`; atomic writes |
| Sidecars on import | Opt-in (Lightroom default off) | ❌ always written into source folders | ✅ opt-in checkbox |
| RAW / HEIC | Native | ❌ | 🟡 indexed; previews/AI with optional `rawpy` / `pillow-heif` |

## AI features

| Capability | Pro tools (Immich, PhotoPrism, Photos) | Before | Now |
|---|---|---|---|
| Natural-language search | CLIP-style | ❌ **broken** — 0 embeddings stored (transformers 5 API change) | ✅ fixed, vectorised index, query cache, regression test |
| Offline AI | Models cached locally | 🟡 contacted huggingface.co on every start | ✅ local cache first, network only on first download |
| Stable people across imports | New faces matched to known people | ❌ every scan restarted at `Person_0` — labels collided | ✅ embeddings stored; match known centroids; fresh unique numbers |
| Naming a person | Rename/merge | 🟡 | ✅ rename merges if the name exists; editing keeps face data |
| Near-duplicate review | Grouped, best shot suggested | 🟡 O(n²) Python loop, order-dependent groups | ✅ numpy XOR/popcount + union-find, "suggested keep", trash option |
| Smart albums | Events by time/place | 🟡 re-running duplicated every album | ✅ idempotent regeneration; custom albums untouched |

## Organising & viewing

| Capability | Before | Now |
|---|---|---|
| Full-size viewer with info panel | ❌ | ✅ |
| Manual albums (create / add / remove) | ❌ smart only | ✅ |
| Album export (ZIP, optional metadata strip) | ❌ | ✅ |
| Sort (newest, oldest, rating, name, recently added) | ❌ | ✅ |
| Rating filter, camera filter | ❌ | ✅ |
| Bulk rating / keywords / album / trash | 🟡 person/location/description | ✅ |

## Security & privacy

| Capability | Before | Now |
|---|---|---|
| Lock bypass | ❌ **"Reset lock" on the lock screen let anyone remove the passphrase**; desktop dialog accepted on Enter without checking | ✅ reset only by deleting the credential file on disk; Enter verifies |
| KDF strength | PBKDF2-SHA256 240k | ✅ 600k (OWASP 2023), transparent upgrade on login |
| Credential writes | race between sessions | ✅ locked, fsync'd, created 0600 |
| Turning the lock off | session flag | ✅ requires current passphrase |
| Privacy export | ❌ on failure copied the **original with GPS**; videos copied with GPS | ✅ never falls back to the original; videos skipped and reported |
| Error details in UI | stack traces shown | ✅ hidden (`showErrorDetails=false`) |

## Requirements checklist (v1.3.0)

What reviewers, vendor feature lists and user forums expect from a photo
manager, and whether this app does it. "Tested" means exercised by the
automated UI/flow tests (`tests/test_app_flows.py`, `tests/test_library_ops.py`)
and checked in the browser on a copy of a 5,456-item library.

| Requirement | Status |
|---|---|
| Import folders; keep originals; copy or move into date/place/people folders | Yes — tested |
| Skip exact duplicates on import; review near-duplicates / bursts | Yes — tested |
| Read EXIF date, camera, lens, GPS; reconstruct dates from filenames | Yes — tested |
| Edit keywords, rating, favourite, people, place, date, description | Yes — tested |
| Write metadata to XMP sidecars (interoperable with Lightroom/digiKam) | Yes — tested |
| Batch edit: keywords, people, place, rating, favourite, albums | Yes — tested |
| Batch date/time correction (wrong camera clock or time zone) | **New in 1.3.0** — tested |
| Batch rename from a pattern ({date}_{time}_{name} …) with preview | **New in 1.3.0** — tested |
| Find missing files and reconnect a moved folder/drive | **New in 1.3.0** — tested |
| Paths stored relative to library folders; relocate a folder in one step | **New in 1.4.0** — tested |
| Automatic catalog backups with restore | **New in 1.4.0** — tested |
| Undo for every change (multi-step) | **New in 1.5.0** — tested |
| Face review: crops, confirm/reject, name groups, merge suggestions, unknown-face queue | **New in 1.5.0** — tested |
| Re-read metadata from files; approximate dates labelled | **New in 1.5.0** — tested |
| Continuous scrolling, select all results, keyboard navigation | **New in 1.5.0** — tested |
| Face recognition, naming, merging | Yes — tested |
| Map of geotagged photos; browse by place | Yes — tested |
| Natural-language search, works with originals offline (via previews) | Yes — preview fallback new in 1.3.0 |
| Albums (manual) and automatic event/people albums | Yes — tested |
| Viewer with previous/next | **New in 1.3.0** — checked in browser |
| Share without location/camera data; ZIP export | Yes — tested |
| Watch folder / auto-import | Yes |
| Local-only, private, passphrase lock | Yes — tested |
| RAW / HEIC | With optional `rawpy` / `pillow-heif` |
| RAW+JPEG pairing (stacks), slideshow, hierarchical keywords, saved searches, shift-click range select | Not yet |
| Backup / sync | Out of scope — keep a separate backup |

Sources consulted: digiKam feature list (digikam.org/about/features),
Adobe "Locate missing photos" (helpx.adobe.com), Wikipedia "Image organizer",
Mapivi features, ExpertPhotography / CyberLink / SLR Lounge 2026 roundups,
Immich vs PhotoPrism discussions (r/selfhosted, privacyguides, empty.coffee).

## Remaining gaps (roadmap)

- Non-destructive editing (crop/exposure) — out of scope; use XMP + an editor.
- Native RAW decoding without optional packages.
- Hierarchical keywords and saved searches ("smart collections").
- RAW+JPEG pairing/stacking and a full-screen slideshow.
- Multi-user / mobile sync (Immich-style) — intentionally out of scope for a
  local-only app.
- At-rest encryption of the index — rely on BitLocker/FileVault/LUKS.
