# Movie Library Inventory

This repository contains a reproducible inventory and governed transaction
tooling for a movie library. It never stores media. Media moves and renames are
available only through validated TASK-0001A manifests, no-overwrite atomic
renames, fsynced journals, resume reconciliation, and tested rollback commands.

## Safety model

- `MOVIE_LIBRARY_ROOT` selects the only source tree.
- Every stored media path is relative to that root.
- Scanner state and provider data live under ignored `.work/`.
- Duplicate and rename analysis is checkpointed under ignored `.runtime/`.
- TASK-0001A permits only the recoverable quarantine and canonical rename
  transactions named by its GACP handoff.
- Permanent deletion, copy-and-delete, overwrite, transcoding, metadata
  embedding, and unverified automatic identity decisions remain prohibited.

## Reproduce TASK-0001

```sh
cp .env.example .env
# Edit only MOVIE_LIBRARY_ROOT in .env.
python3 scripts/scan_inventory.py
python3 scripts/analyze_duplicates.py --resume
python3 scripts/analyze_identity.py \
  --imdb-basics .work/imdb/title.basics.tsv.gz \
  --imdb-ratings .work/imdb/title.ratings.tsv.gz
```

The previously listed `build_drama_shortlist.py` is not tracked in this branch and is not part of the reproducible commands above.

All long operations use `.work/task0001.sqlite` and can be restarted. The
scanner skips unchanged, successfully probed files; hashing skips stored
same-size candidate hashes. See [`config/`](config/) for governing policy.

TASK-0001A execution additionally uses:

```sh
python3 scripts/build_quarantine_manifest.py
python3 scripts/quarantine_duplicates.py --manifest plans/duplicate_quarantine_manifest.json --journal logs/duplicate_quarantine_journal.jsonl --dry-run
python3 scripts/build_canonical_rename_manifest.py
python3 scripts/apply_canonical_renames.py --manifest plans/canonical_rename_manifest.json --journal logs/canonical_rename_journal.jsonl --dry-run
```

Real `--execute` use is allowed only after all governed preconditions and tests
pass. Corresponding rollback scripts must remain available before execution.
