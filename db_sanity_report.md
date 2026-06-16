# Database Sanity Report

## Databases Discovered
- `/home/aniondev/.anion/memory_items.db` (Tables: 1, Size: 36864)
- `/home/aniondev/.anion/cross_device_timeline.db` (Tables: 2, Size: 24576)
- `/home/aniondev/.anion/aria.db` (Tables: 7, Size: 69632)
- `/home/aniondev/.anion/audit.db` (Tables: 1, Size: 8192)
- `/home/aniondev/.anion/anion_semantic.db` (Tables: 0, Size: 0)
- `/home/aniondev/.anion/context/events.db` (Tables: 53, Size: 35229696)

## Issues
- **CRITICAL** in `/home/aniondev/.anion/anion_semantic.db`: zero-byte DB
  - Repair: `DELETE_ZERO_BYTE_DB`

## Prompt Leakage

## Repairs Applied
- `DELETE_ZERO_BYTE_DB` on `/home/aniondev/.anion/anion_semantic.db`: success
