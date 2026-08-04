# Movie library scan report

## Source validation

- Configured source: `${MOVIE_LIBRARY_ROOT}` (absolute value retained only in ignored `.env`)
- Source type: directly attached filesystem mount, verified before scanning
- Access used: read-only
- Filesystem device number: `2050`
- Filesystem block size: `262144` bytes
- Output repository: current `movie_library` repository

## Inventory results

- Probable primary media records: **2,536**
- Primary logical bytes: **6,731,019,618,952**
- Pre-probe candidate files: **2,551** (6,731,019,618,952 bytes)
- Multipart/disc sets consolidated: **12**
- Companion media paths within those sets: **15**
- Header inspection successes: **2,526**
- Header inspection errors: **25**
- Explicit extras excluded: **0**

### Primary records by extension

| Extension | Count |
|---|---:|
| .avi | 214 |
| .flv | 2 |
| .iso | 1 |
| .m4v | 45 |
| .mkv | 1,356 |
| .mp4 | 915 |
| .mpg | 3 |

## Exclusions and limitations

Trash/system directories were pruned. Artwork, subtitles, playlists, and metadata sidecars were not counted as movies. Header failures remain in the inventory with extension-derived format and are logged in `logs/scan_errors.log`.
