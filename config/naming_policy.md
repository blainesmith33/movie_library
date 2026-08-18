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
characters forbidden on common filesystems are replaced consistently. Only
verified movies enter an automatic transaction, associated sidecars enter only
with reliable association, existing target collisions are reported, and
overwrites are never permitted.

## Single-active-copy rule

The active tree contains exactly one selected complete unit per confirmed movie
identity. Alternate cuts, qualities, resolutions, encodes, editions,
containers, sources, languages, and audio configurations are preserved under
recoverable `Keep_For_Later` quarantine rather than kept active. Byte-identical
extras are preserved under `Safe_To_Delete` quarantine. Different verified
movies, sequels, remakes, and releases remain separate.

Genuine multipart/disc components remain one movie unit and receive a reliable
part qualifier when needed to avoid collapsing required files. Ambiguous,
unidentified, probable-only, and mismatch-suspected identities are not renamed
automatically and remain explicit manual-review exceptions.

TASK-0001A applies names only through a complete collision-free manifest,
two-phase atomic rename, fsynced journal, immediate source revalidation, resume
reconciliation, and tested rollback. Media bytes and original extensions are
unchanged.
