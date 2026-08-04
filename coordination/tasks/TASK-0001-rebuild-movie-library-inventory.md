# TASK-0001 — Rebuild the Movie Library Inventory and Analysis

## Status

Ready for local Codex execution.

## Objective

Start the movie-library project again from the beginning and produce a governed, reproducible inventory of the entire movie library.

This task covers every movie in the library. Drama is the primary preference only for the recommendation layer; it does not limit inventorying, duplicate analysis, title verification, or naming normalization.

## Source resolution

Use this authoritative source root:

`/run/media/deck/20_TB/media_library/movies/`

The 20 TB movie drive is directly attached to the Steam Deck for this task. Do not substitute the former XPS path or SSHFS mount, and do not scan any second location as another copy of the library.

Before scanning, record:

- the exact selected source path;
- confirmation that it is a directly attached mount;
- readability;
- filesystem identity when available;
- rough candidate-file count;
- output repository path.

If this exact source is unavailable, do not invent results or substitute another directory. Complete safe repository scaffolding, mark the task `blocked-source-unavailable`, and report the blocker.

## Authority boundary

This task authorizes:

- read-only filesystem inventory;
- read-only media-header inspection;
- local metadata inspection;
- exact-duplicate hashing and byte comparison;
- reputable read-only metadata lookup;
- creation of scripts, catalogs, reports, and proposed action plans;
- Git commits and pushes containing project artifacts.

This task does not authorize:

- deleting, moving, quarantining, renaming, reorganizing, converting, or modifying media;
- changing permissions, ownership, timestamps, or embedded metadata;
- writing sidecars into the movie library;
- emptying trash;
- downloading artwork into the movie library;
- applying any proposed duplicate-removal or rename plan.

Stop at every state-changing media-library boundary.

## Inventory scope

Inventory all probable movies and recognize at least:

- MKV, MP4, M4V, AVI, MOV, MPG/MPEG, WMV;
- TS/M2TS;
- VOB and DVD/Blu-ray disc structures.

Exclude from the primary movie count:

- `.Trash-1000` and other trash/recycle directories;
- `System Volume Information`;
- `lost+found`;
- samples, trailers, featurettes, interviews, behind-the-scenes content, and obvious extras;
- artwork, subtitles, NFO files, and sidecars as independent movies.

Associate useful subtitles and metadata with their parent movie when the relationship is reliable. Handle multipart and disc structures without automatically counting one movie multiple times.

For every probable movie, preserve the original relative path and record, when reliably available:

- normalized title and release year;
- original folder and filename;
- primary media path;
- size;
- format;
- runtime;
- resolution;
- video codec;
- edition indicators;
- multipart/disc indicators;
- subtitle and local metadata availability;
- identification confidence;
- unresolved ambiguity.

## Exact-duplicate analysis

The goal is to identify pure byte-for-byte duplicates across the entire library while retaining all nonidentical versions.

Use this efficient sequence:

1. Group media files by exact byte size.
2. Do not hash size-unique files.
3. Calculate SHA-256 only for same-size candidate groups.
4. Group matching SHA-256 values.
5. Confirm each proposed pure-duplicate group with a byte-for-byte comparison such as `cmp`.
6. Detect device/inode hard links and report them separately.

A pure duplicate requires:

- identical size;
- identical SHA-256;
- successful byte-for-byte comparison.

Retain anything with a different hash, including alternative qualities, resolutions, encodes, cuts, editions, audio configurations, or otherwise nonidentical copies.

Select a proposed survivor conservatively, prioritizing:

1. a readable copy inside the active library;
2. a clearly identified movie folder;
3. a folder with useful unique subtitles or metadata;
4. the clearest filename;
5. a stable deterministic tie-breaker.

Do not remove anything. Produce a reviewed removal proposal and calculate physical space that could actually be recovered.

Future approved removal must use recoverable quarantine first and require a separate approval before permanent deletion.

### Mandatory checkpoint and resume behavior

All long-running inventory, hashing, byte-comparison, metadata, and verification operations must be resumable. Do not run a monolithic multi-hour operation that loses all in-process progress when interrupted.

For duplicate confirmation specifically:

- replace monolithic whole-file `cmp` execution with a deterministic chunked byte-comparison implementation, or wrap comparison work so a durable completed-pair boundary is saved after every comparison;
- support resuming within a large file pair by storing the last fully verified byte offset;
- save an atomic checkpoint after every completed pair or duplicate group, and additionally after at most 60 seconds or 1 GiB of verified comparison work, whichever occurs first;
- write checkpoints using temporary-file, flush/fsync, and atomic-rename semantics so interruption cannot leave a valid-looking partial checkpoint;
- handle SIGINT and SIGTERM by saving the last fully verified boundary before exiting;
- never mark the currently in-progress chunk, pair, or group complete until its result is durably recorded;
- prevent concurrent analyzer instances from writing the same checkpoint;
- expose clear `--resume`, checkpoint-path, checkpoint-interval, and checkpoint-byte-threshold options.

The local checkpoint must include, at minimum:

- checkpoint schema and analyzer version;
- logical source-root identifier;
- inventory/candidate-set fingerprint;
- deterministic group and pair identifiers;
- source-relative paths;
- expected file sizes;
- expected modification timestamps and other available identity fields;
- expected SHA-256 values when already calculated;
- last fully verified byte offset for an in-progress pair;
- completed pair/group results;
- cumulative verified bytes;
- checkpoint timestamp;
- errors and retry state.

Store high-frequency machine-local checkpoint state under an ignored repository-local runtime directory such as `.runtime/duplicate-analysis/`. Do not commit high-frequency checkpoint churn or absolute machine-specific paths. Commit durable scripts, schemas, tests, policies, phase summaries, and final verified results.

On resume:

1. validate the source root and candidate-set fingerprint;
2. revalidate file identities before skipping completed work;
3. invalidate and repeat only comparisons whose inputs changed or whose state is incomplete;
4. continue from the last fully verified byte boundary;
5. preserve a corrupt or incompatible checkpoint for diagnosis and safely rebuild state rather than silently skipping work.

Add automated fixture tests that intentionally interrupt and resume the analyzer, proving that completed work is not repeated, partial work is not marked complete, changed inputs are detected, and final results match an uninterrupted run.

This checkpointing implementation is required before restarting the interrupted long-running duplicate-confirmation pass.

## Movie identity and naming normalization

Verify and normalize the identity of every movie in the entire library, not only dramas.

Use the strongest available evidence:

1. existing IMDb/TMDb IDs or structured local metadata;
2. title and year;
3. runtime;
4. edition information;
5. reputable movie-database matches;
6. a secondary source for ambiguous matches.

Do not fabricate matches or search for credentials.

Classify each movie:

- `verified`;
- `probable`;
- `ambiguous`;
- `unidentified`;
- `mismatch suspected`.

The canonical naming convention is:

- Folder: `Official Title (Year)`
- File: `Official Title (Year) [Edition] [Resolution] [Video Codec].ext`

Title and year are mandatory for verified movies. Bracketed qualifiers are conditional and must be reliably known. Preserve the original extension. Preserve distinct qualities and editions. Use filesystem-safe punctuation consistently.

Only verified movies may enter the automatic rename proposal. Put every other case into manual review. Include corresponding sidecar rename proposals only when association is reliable. Detect collisions and never propose overwriting an existing path.

Do not apply renames during TASK-0001.

## Rich metadata enrichment

Collect verified, source-attributed metadata for every reliably identified movie in the entire library.

When available, record:

- canonical and original titles;
- release date and year;
- synopsis and shorter plot summary;
- genres;
- directors;
- writers;
- ordered cast with character names;
- runtime;
- content/certification rating;
- audience or critic ratings with provider and retrieval date;
- countries of origin;
- original language and available spoken languages;
- studios or production companies;
- collection, series, or franchise membership;
- keywords or themes;
- TMDb, IMDb, and other stable provider identifiers;
- metadata provider, retrieval time, and match confidence.

Keep factual local media properties separate from externally sourced descriptive metadata. Do not fabricate unavailable fields, and do not search for, expose, or commit provider credentials.

Store normalized metadata in the Git repository during TASK-0001. Also produce a proposed sidecar-generation plan for later review.

Do not embed metadata into MKV, MP4, or other media containers during TASK-0001. Do not write NFO, JSON, artwork, or other sidecars into the movie library during TASK-0001. Exact-duplicate analysis and the approved rename phase must precede any metadata-writing phase so original hashes remain authoritative and sidecar names match final movie paths.

The later metadata-writing phase should prefer portable sidecars over modifying video containers unless a separate decision explicitly chooses embedded container metadata. The precise sidecar format must be documented against the playback or media-management system selected by the user.

### Provisional Jellyfin target

Jellyfin is the user's probable future local media-server and browsing layer, but it is not yet a locked deployment decision.

During TASK-0001:

- keep the normalized catalog portable and provider-attributed;
- evaluate the proposed naming and sidecar plan for Jellyfin compatibility;
- include a Jellyfin-compatible `movie.nfo` mapping proposal where the metadata is verified;
- preserve stable TMDb/IMDb identifiers needed for Jellyfin matching;
- assume the initial intended use is local, offline-capable LAN browsing and streaming;
- assume any future Jellyfin media mount should begin read-only;
- do not install, configure, expose, or remotely publish a Jellyfin server;
- do not write NFO files or artwork into the movie library;
- do not make an irreversible choice solely for Jellyfin until the user confirms it as the final target.

## Drama-first discovery

Create a recommendation layer using only movies confirmed to exist in the library.

Classify:

- drama clearly primary;
- drama strong co-primary;
- drama secondary;
- not principally drama.

Produce an initial shortlist of approximately 15 drama-first candidates spanning useful secondary genres and tones. Include title, year, genres, runtime, reliable rating/source, spoiler-free description, tone, confirmed inventory identifier, and duplicate/edition information.

## Required repository artifacts

Create and maintain:

- `README.md`
- `.gitignore`
- `.env.example`
- `config/inventory_policy.md`
- `config/duplicate_policy.md`
- `config/naming_policy.md`
- `config/metadata_policy.md`
- `inventory/movie_inventory.csv`
- `inventory/movie_inventory.json`
- `inventory/movie_identity_verification.csv`
- `inventory/movie_metadata.csv`
- `inventory/movie_metadata.json`
- `inventory/drama_catalog.csv`
- `analysis/duplicate_candidates.csv`
- `analysis/exact_duplicate_hashes.csv`
- `analysis/exact_duplicate_groups.json`
- `analysis/title_mismatches.csv`
- `analysis/manual_title_review.csv`
- `analysis/naming_collisions.csv`
- `plans/exact_duplicate_removal_plan.md`
- `plans/proposed_rename_plan.csv`
- `plans/proposed_rename_plan.md`
- `plans/proposed_metadata_sidecars.csv`
- `plans/proposed_metadata_sidecars.md`
- `reports/scan_report.md`
- `reports/drama_shortlist.md`
- `logs/scan_errors.log`
- `logs/hash_errors.log`
- `coordination/runs/TASK-0001-report.md`
- reusable scripts and schemas needed to reproduce the work.

Do not create fake empty result files. Record unavailable or incomplete deliverables in the task report.

Use `MOVIE_LIBRARY_ROOT` plus source-relative paths in committed artifacts. Keep the actual machine-specific root in an ignored local `.env`. Do not commit media, sidecars copied from the library, secrets, credentials, provider caches, virtual environments, package caches, quarantine data, or large temporary files.

## Git workflow

Repository: `blainesmith33/movie_library`

Before working:

1. fetch and fast-forward safely;
2. inspect existing state;
3. preserve unrelated work;
4. never force-push or rewrite history.

Use intentional phase commits for scaffolding, inventory, duplicate analysis, identity/naming analysis, recommendations, and the final run report.

At completion:

- update `coordination/CURRENT_TASK.md`;
- write `coordination/runs/TASK-0001-report.md`;
- record completed, incomplete, and blocked deliverables;
- report important counts and potential recoverable space;
- report commit hashes and push status;
- confirm that no movie files were deleted, moved, renamed, or modified.

## Completion gate

TASK-0001 ends with evidence and proposed plans only. Wait for ChatGPT review and explicit human approval before any duplicate removal, quarantine, permanent deletion, or library-wide rename operation.
