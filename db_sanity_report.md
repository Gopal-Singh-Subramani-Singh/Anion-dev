# Database Sanity Report

## Databases Discovered
- `/home/aniondev/.anion/events.db` (Tables: 0, Size: 0)
- `/home/aniondev/.anion/memory_items.db` (Tables: 1, Size: 24576)
- `/home/aniondev/.anion/anion.db` (Tables: 18, Size: 147456)
- `/home/aniondev/.anion/aifs.db` (Tables: 8, Size: 45056)
- `/home/aniondev/.anion/context/events.snapshot.db` (Tables: 13, Size: 696320)
- `/home/aniondev/.anion/anion_ct.db` (Tables: 4, Size: 45056)
- `/home/aniondev/.anion/context/events.db` (Tables: 55, Size: 372027392)
- `/home/aniondev/.anion/aria.db` (Tables: 5, Size: 61440)

## Issues
- **CRITICAL** in `/home/aniondev/.anion/events.db`: zero-byte DB
  - Repair: `DELETE_ZERO_BYTE_DB`
- **CRITICAL** in `/home/aniondev/.anion/context/events.db`: quick_check failed: [('malformed inverted index for FTS5 table main.events_fts',)]
- **WARNING** in `/home/aniondev/.anion/aria.db`: missing schema versioning (user_version=0, no schema_migrations)
  - Repair: `SET_SCHEMA_VERSION_1`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 519
  - Repair: `HIDE_CORRUPT_SUMMARY_519`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 520
  - Repair: `HIDE_CORRUPT_SUMMARY_520`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 521
  - Repair: `HIDE_CORRUPT_SUMMARY_521`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 522
  - Repair: `HIDE_CORRUPT_SUMMARY_522`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 523
  - Repair: `HIDE_CORRUPT_SUMMARY_523`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 524
  - Repair: `HIDE_CORRUPT_SUMMARY_524`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 525
  - Repair: `HIDE_CORRUPT_SUMMARY_525`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 526
  - Repair: `HIDE_CORRUPT_SUMMARY_526`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 527
  - Repair: `HIDE_CORRUPT_SUMMARY_527`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 528
  - Repair: `HIDE_CORRUPT_SUMMARY_528`
- **WARNING** in `/home/aniondev/.anion/context/events.db`: prompt leakage in summaries row 529
  - Repair: `HIDE_CORRUPT_SUMMARY_529`

## Prompt Leakage
- Table `summaries` row `519`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `520`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `521`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `522`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `523`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `524`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `525`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `526`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `527`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `528`: `• You are a concise activity summarizer. Produce 3...`
- Table `summaries` row `529`: `• You are a concise activity summarizer. Produce 3...`

## Repairs Applied
- `DELETE_ZERO_BYTE_DB` on `/home/aniondev/.anion/events.db`: success
- `SET_SCHEMA_VERSION_1` on `/home/aniondev/.anion/aria.db`: success
- `HIDE_CORRUPT_SUMMARY_519` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_520` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_521` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_522` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_523` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_524` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_525` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_526` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_527` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_528` on `/home/aniondev/.anion/context/events.db`: success
- `HIDE_CORRUPT_SUMMARY_529` on `/home/aniondev/.anion/context/events.db`: success
