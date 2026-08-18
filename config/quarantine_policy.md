# Recoverable quarantine policy

The authoritative quarantine root is the existing owner-created
`/run/media/deck/20_TB/media_library/Quarantine/`. Its exact existing class
names are `Safe_To_Delete` and `Keep_For_Later`; tooling must discover and
validate those names rather than create variants.

Every real move requires a complete validated manifest. The source and
quarantine must share a filesystem, and execution uses atomic rename only.
Copy-and-delete, overwrite, destination merging, permanent deletion, media-byte
changes, and implicit collision suffixes are forbidden.

Immediately before each move, tooling revalidates the expected source type,
size, device, inode, modification time, and digest where the manifest supplies
one. It also verifies the selected survivor. Whole folders may move only when
they contain one confirmed movie unit and no unrelated content. Reliably
associated sidecars move with their unit; ambiguous sidecars remain and are
reported.

Each completed rename is appended to a flushed and fsynced JSON-lines journal.
Resume reconciles source, destination, and journal state and never repeats a
completed move. Rollback runs in reverse journal order, refuses collisions, and
uses the same source-identity and atomic-rename rules. An operation is not
complete until every manifest row, active survivor, count, and byte total has
been reconciled.

Nothing in quarantine may be permanently deleted under TASK-0001A.
