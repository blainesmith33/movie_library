# Current Task

- **Task ID:** TASK-0001A
- **Status:** in-progress-checkpointed-duplicate-analysis
- **Execution owner:** Local Codex
- **Review owners:** ChatGPT and Blaine
- **Project repository:** `blainesmith33/movie_library`
- **Expected starting branch:** `main`
- **Prior analysis baseline:** `ef5d863482e5ad83cb9e132e8b4fd6e8defb0ccf`
- **GACP repository:** `blainesmith33/governed_artifact_continuity_protocol`
- **Governing handoff:** `handoffs/chatgpt/2026-08-18/Movie_Library_Duplicate_Quarantine_Continuation_Authorization_2026-08-18.json`
- **Requested local checkout:** `/run/media/deck/WD5T_ARC/Repositories/movie_library`
- **Prior authoritative movie source:** `/run/media/deck/20_TB/media_library/movies/` (must be revalidated)
- **Owner-created quarantine root:** `/run/media/deck/20_TB/media_library/Quarantine/`
- **Recoverable quarantine authority:** Granted within the GACP handoff
- **Whole-library canonical rename authority:** Granted after duplicate quarantine and validation
- **Permanent deletion authority:** Not granted

## Required final active-library state

The active `movies/` tree must contain exactly one selected active movie unit per confirmed movie identity.

No additional encode, resolution, quality, cut, edition, container, source, audio configuration, or other alternate file for that same movie may remain in the active library. Byte-identical extra copies belong in the existing safe-to-delete quarantine class. Every other confirmed same-movie version belongs in the existing keep-for-later quarantine class.

Different movies, sequels, remakes, or releases with different verified identities remain separate entries. Multipart media that is genuinely required for one movie remains one movie unit rather than being misclassified as duplicate files.

After quarantine, normalize the entire surviving verified library using:

- Folder: `Official Title (Year)`
- File: `Official Title (Year) [Edition] [Resolution] [Video Codec].ext`

Bracketed qualifiers are optional and used only when reliably verified. Preserve the original media extension. Rename reliably associated subtitles and sidecars consistently with their surviving movie. Never overwrite or merge colliding paths.

Do not fabricate identities. Exhaust the authorized verification methods, but place genuinely ambiguous or unidentified cases into explicit manual review and report that the requested final invariant is not yet fully achieved until those cases are resolved.

## Codex instruction

Use GACP as the durable communication backend. Retrieve and read the governing handoff, GACP `AGENTS.md`, the current GACP workflow and execution-adapter instructions, and all referenced target-repository records before acting.

Resume from verified Git evidence instead of restarting blindly. Implement and test checkpointed duplicate analysis, revalidate the current source, prepare and validate the complete quarantine manifest, execute the authorized recoverable quarantine, verify the post-quarantine active inventory, then prepare, validate, and execute the complete canonical rename transaction.

Both quarantine and rename operations must be journaled, interruption-safe, collision-safe, reversible, and verified after execution. Do not permanently delete anything.

Write substantive results to both the target repository and the GACP result branch/path required by the handoff. Stop on every stated mismatch, ambiguity, validation failure, or scope boundary.
