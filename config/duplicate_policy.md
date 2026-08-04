# Exact-duplicate policy

Only byte-for-byte duplicates qualify. The reproducible sequence is:

1. Group primary media by exact logical byte size.
2. Ignore size-unique files for hashing.
3. SHA-256 only files in repeated-size groups.
4. Group equal digests.
5. Confirm every proposed duplicate against its survivor with `cmp`.
6. Report matching device/inode identities separately as hard links.

The proposed survivor is the readable path with the clearest movie folder and
filename, then the most useful associated sidecars, with lexical relative path
as a deterministic tie-breaker. Different hashes are always retained.

Potential recovery is physical allocation recoverable after accounting for
hard links. This task only writes a review proposal. It does not quarantine,
delete, move, or otherwise change media.

