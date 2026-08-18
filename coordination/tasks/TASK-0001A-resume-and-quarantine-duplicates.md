# TASK-0001A — Resume, quarantine duplicates, and canonicalize survivors

## Authority

This task is governed by the GACP handoff
`handoffs/chatgpt/2026-08-18/Movie_Library_Duplicate_Quarantine_Continuation_Authorization_2026-08-18.json`
in `blainesmith33/governed_artifact_continuity_protocol`.

## Objective

Resume from the committed TASK-0001 inventory and identity evidence. Revalidate
the directly attached movie source, complete checkpointed exact-byte analysis,
retain one deterministic survivor for each confirmed identity, and move every
confirmed extra into the existing recoverable quarantine classes. Then
transactionally rename every verified surviving movie and reliably associated
sidecar to the canonical convention.

The active tree target is one movie unit per confirmed identity. Exact extra
copies go to `Safe_To_Delete`; byte-different same-movie versions go to
`Keep_For_Later`. Ambiguous and unidentified cases remain active for manual
review. Permanent deletion is not authorized.

## Required order and gates

1. Verify Git identities and synchronization, source mount, quarantine root,
   class names, and same-filesystem identity.
2. Implement and pass checkpoint, interruption/resume, collision, journaling,
   and rollback fixture tests.
3. Revalidate the committed inventory and identities against the live source.
4. Hash same-size candidates and byte-compare equal hashes with durable resume.
5. Produce and validate a complete quarantine manifest before any move.
6. Execute only collision-free, revalidated, atomic moves; journal and verify.
7. Reinventory the active tree and prove the one-active-copy invariant for all
   confirmed identities.
8. Produce and validate the complete canonical rename manifest.
9. Execute, journal, and verify canonical renames and their rollback contract.
10. Publish scoped repository evidence and the required GACP result artifact.

Stop on any source change, ambiguity, missing survivor, mount or filesystem
mismatch, collision, failed test, validation failure, unexpected content, or
scope expansion. Never overwrite, copy-and-delete, convert media, write
sidecars, configure Jellyfin, force-push, rewrite history, or delete media.
