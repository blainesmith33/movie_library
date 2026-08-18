# Duplicate and single-active-copy policy

## Exact byte duplicates

Only files or logical multipart units that pass every exactness check qualify
as exact byte duplicates. The reproducible sequence is:

1. Group primary media by exact logical byte size.
2. Ignore size-unique files for hashing.
3. SHA-256 only files in repeated-size groups.
4. Group equal digests.
5. Confirm every proposed duplicate against its survivor with deterministic,
   checkpointed, chunk-by-chunk comparison.
6. Report matching device/inode identities separately as hard links.

The proposed survivor is the readable path with the clearest movie folder and
filename, then the most useful associated sidecars, with lexical relative path
as a deterministic tie-breaker. Different hashes are always retained.

Extra exact copies are assigned to `Safe_To_Delete` quarantine after their
source identity is revalidated. This classification never authorizes deletion.

## Byte-different versions of the same movie

A stable verified provider ID is the preferred proof that byte-different units
represent the same movie. Strong title/year/runtime/edition evidence may be
used only when it is documented and unambiguous. Different movies, sequels,
remakes, and releases with different verified identities remain distinct.

Exactly one complete preferred unit remains active for each confirmed movie
identity. Every other encode, resolution, quality, cut, edition, container,
source, language, or audio configuration of that same movie is assigned to
`Keep_For_Later` quarantine. Survivor selection is deterministic: readability
and completeness, resolution, codec, useful associated sidecars, bitrate proxy,
canonical path quality, then lexical path. Ambiguous identities or survivor
choices stay active and enter manual review.

All quarantine moves must follow `config/quarantine_policy.md`. Permanent
deletion is outside this policy and requires separate owner authorization.
