# Database Sanity Report

## Databases Discovered
- `/home/aniondev/.anion/anion_ct.db` (Tables: 4, Size: 45056)
- `/home/aniondev/.anion/context/events.snapshot.db` (Tables: 13, Size: 696320)
- `/home/aniondev/.anion/context/events.db` (Tables: 51, Size: 253001728)
- `/home/aniondev/.anion/anion.db` (Tables: 13, Size: 118784)
- `/home/aniondev/anion/system/anion.db` (Tables: 0, Size: 0)
- `/home/aniondev/.anion/events.db` (Tables: 0, Size: 0)
- `/home/aniondev/.anion/aifs.db` (Tables: 8, Size: 45056)
- `/home/aniondev/.anion/memory_items.db` (Tables: 1, Size: 24576)
- `/home/aniondev/.anion/cross_device.db` (Tables: 0, Size: 0)

## Issues
- **CRITICAL** in `/home/aniondev/anion/system/anion.db`: zero-byte DB
  - Repair: `DELETE_ZERO_BYTE_DB`
- **CRITICAL** in `/home/aniondev/.anion/events.db`: zero-byte DB
  - Repair: `DELETE_ZERO_BYTE_DB`
- **CRITICAL** in `/home/aniondev/.anion/cross_device.db`: zero-byte DB
  - Repair: `DELETE_ZERO_BYTE_DB`

## Prompt Leakage

## Repairs Applied
- `DELETE_ZERO_BYTE_DB` on `/home/aniondev/anion/system/anion.db`: success
- `DELETE_ZERO_BYTE_DB` on `/home/aniondev/.anion/events.db`: success
- `DELETE_ZERO_BYTE_DB` on `/home/aniondev/.anion/cross_device.db`: success
