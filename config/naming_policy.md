# Naming and identity policy

## Identity states

- `verified`: title and year agree with structured local metadata or an exact
  normalized match in a reputable movie database.
- `probable`: evidence strongly suggests a match but is not exact or complete.
- `ambiguous`: multiple credible matches remain.
- `unidentified`: no credible match was found.
- `mismatch suspected`: local title/year conflicts with stronger evidence.

No match is fabricated. Ambiguous and unverified cases require manual review.

## Canonical names

- Folder: `Official Title (Year)`
- File: `Official Title (Year) [Edition] [Resolution] [Video Codec].ext`

Brackets are emitted only for known values. Original extensions are preserved;
distinct cuts, qualities, and encodes remain distinct. Characters forbidden on
common filesystems are replaced consistently. Only verified movies enter the
proposal, associated sidecars enter only with reliable stem matching, existing
target collisions are reported, and overwrites are never proposed.

TASK-0001 never applies these names.

