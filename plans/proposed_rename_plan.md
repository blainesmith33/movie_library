# Proposed movie naming plan

> Evidence-only proposal. TASK-0001 does not authorize applying any rename.

## Identity verification

- Evidence source: IMDb non-commercial datasets (title.basics.tsv.gz and title.ratings.tsv.gz), retrieved 2026-08-04
- verified: **2,317**
- probable: **25**
- ambiguous: **101**
- unidentified: **74**
- mismatch suspected: **19**

## Rename proposal

- Verified media/sidecar rows assessed: **2,327**
- Clear proposals: **1,856**
- Already canonical: **12**
- Blocked by collision: **459**
- Unverified inventory records held for manual review: **219**

The detailed proposal is `plans/proposed_rename_plan.csv`. Collision rows are never overwrite instructions. Review `analysis/naming_collisions.csv` and `analysis/manual_title_review.csv` before any future approval.

## Approval gate

No rename, folder move, sidecar rename, or reorganization may occur until a later task explicitly approves a reviewed subset. TASK-0001 stops here.
