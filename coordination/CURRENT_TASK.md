# Current Task

- **Task ID:** TASK-0001A
- **Status:** authorized-ready-to-resume-via-gacp
- **Execution owner:** Local Codex
- **Review owners:** ChatGPT and Blaine
- **Project repository:** `blainesmith33/movie_library`
- **Expected starting branch:** `main`
- **Last known durable baseline:** `ef5d863482e5ad83cb9e132e8b4fd6e8defb0ccf`
- **GACP repository:** `blainesmith33/governed_artifact_continuity_protocol`
- **Governing handoff:** `handoffs/chatgpt/2026-08-18/Movie_Library_Duplicate_Quarantine_Continuation_Authorization_2026-08-18.json`
- **Requested local checkout:** `/run/media/deck/WD5T_ARC/Repositories/movie_library`
- **Prior authoritative movie source:** `/run/media/deck/20_TB/media_library/movies/` (must be revalidated)
- **Owner-created quarantine root:** `/run/media/deck/20_TB/media_library/Quarantine/`
- **Recoverable quarantine authority:** Granted within the GACP handoff
- **Permanent deletion authority:** Not granted
- **Active-library bulk rename authority:** Not granted

## Codex instruction

Use GACP as the durable communication backend. Retrieve and read the governing handoff, GACP `AGENTS.md`, the current GACP workflow and execution-adapter instructions, and all referenced target-repository records before acting.

Resume from verified Git evidence instead of restarting blindly. Implement and test checkpointed duplicate analysis, revalidate the current source, prepare and validate the complete quarantine manifest, then execute only the recoverable quarantine authorized by the handoff.

Retain one selected survivor in the active library. Quarantine confirmed byte-identical extra copies into the existing safe-to-delete class directory and confirmed byte-different same-movie extra copies into the existing keep-for-later class directory. Do not permanently delete anything.

Write substantive results to both the target repository and the GACP result branch/path required by the handoff. Stop on every stated mismatch, ambiguity, validation failure, or scope boundary.
