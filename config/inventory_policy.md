# Inventory policy

## Source and authority

The scanner reads exactly one directory supplied by `MOVIE_LIBRARY_ROOT`. It
does not follow directory symlinks, alter source metadata, create sidecars, or
write anywhere under that root. Paths in durable outputs are source-relative.

## Included media

Primary formats are MKV, MP4, M4V, AVI, MOV, MPG/MPEG, WMV, TS/M2TS, VOB,
ISO, and FLV. DVD `VIDEO_TS` content and multipart files are grouped when a
relationship is unambiguous. A media file remains inventoried when header
inspection fails; the failure is logged.

Trash/recycle trees, `System Volume Information`, and `lost+found` are pruned.
Files in clearly labelled extras directories and filenames explicitly labelled
sample, trailer, featurette, interview, deleted scene, or behind-the-scenes are
excluded from the primary movie count. Artwork, subtitles, playlists, NFOs,
and other sidecars are associated where reliable and never counted as movies.

## Evidence

The inventory preserves original folder, filename, relative primary-media
path, byte size, container, runtime, resolution, codec, edition/multipart
signals, sidecar signals, identification confidence, and ambiguity notes.
Failed or unavailable evidence stays visibly blank and is never invented.

