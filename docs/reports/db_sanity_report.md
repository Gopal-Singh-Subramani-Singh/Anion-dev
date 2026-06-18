# Database Sanity Report

## Databases Discovered
- `/home/aniondev/.anion/memory_items.db` (Tables: 1, Size: 36864)
- `/home/aniondev/.anion/snapshots/2026-06-16_23-21-28_workspace_384ae0ed/anion/aria/data/aria.sqlite` (Tables: 11, Size: 57344)
- `/home/aniondev/.anion/audit.db` (Tables: 1, Size: 8192)
- `/home/aniondev/.anion/cross_device_timeline.db` (Tables: 2, Size: 24576)
- `/home/aniondev/.anion/aria.db` (Tables: 7, Size: 69632)
- `/home/aniondev/.anion/context/events.db` (Tables: 53, Size: 187043840)
- `/home/aniondev/.anion/anion.db` (Tables: 6, Size: 36864)

## Issues
- **CRITICAL** in `/home/aniondev/.anion/context/events.db`: quick_check failed: [('malformed inverted index for FTS5 table main.events_fts',)]
- **WARNING** in `/home/aniondev/.anion/anion.db`: WAL mode not enabled (current: delete)
  - Repair: `ENABLE_WAL`
- **WARNING** in `/home/aniondev/.anion/snapshots/2026-06-16_23-21-28_workspace_384ae0ed/anion/aria/data/aria.sqlite`: missing schema versioning (user_version=0, no schema_migrations)
  - Repair: `SET_SCHEMA_VERSION_1`
- **WARNING** in `/home/aniondev/.anion/anion.db`: missing schema versioning (user_version=0, no schema_migrations)
  - Repair: `SET_SCHEMA_VERSION_1`

## Prompt Leakage

## Repairs Applied
- `ENABLE_WAL` on `/home/aniondev/.anion/anion.db`: success
- `SET_SCHEMA_VERSION_1` on `/home/aniondev/.anion/snapshots/2026-06-16_23-21-28_workspace_384ae0ed/anion/aria/data/aria.sqlite`: success
- `SET_SCHEMA_VERSION_1` on `/home/aniondev/.anion/anion.db`: success
