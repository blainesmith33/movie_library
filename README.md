# Movie Library Inventory

This repository contains a reproducible, evidence-only inventory of a movie
library. It never stores media and its tools do not rename, move, delete, or
write beside media files.

## Safety model

- `MOVIE_LIBRARY_ROOT` selects the only source tree.
- Every stored media path is relative to that root.
- Scanner state and provider data live under ignored `.work/`.
- Duplicate and rename outputs are proposals, not executable operations.
- Any media-library state change requires a later task and explicit approval.

## Reproduce TASK-0001

```sh
cp .env.example .env
# Edit only MOVIE_LIBRARY_ROOT in .env.
python3 scripts/scan_inventory.py
python3 scripts/analyze_duplicates.py
python3 scripts/analyze_identity.py \
  --imdb-basics .work/imdb/title.basics.tsv.gz \
  --imdb-ratings .work/imdb/title.ratings.tsv.gz
python3 scripts/build_drama_shortlist.py
```

All long operations use `.work/task0001.sqlite` and can be restarted. The
scanner skips unchanged, successfully probed files; hashing skips stored
same-size candidate hashes. See [`config/`](config/) for governing policy.

