# Installed Build Parity Report

| Feature | Dev Status | Installed Status | Missing Asset/Service/Path | Fix |
|---|---|---|---|---|
| Focus | Works | Works | None | N/A |
| Continue | Works | Works | None | N/A |
| Explore | Works | Works | None | N/A |
| Models | Works | Works | None | N/A |
| Control | Works | Works | None | N/A |
| Brain | Works | Works | None | N/A |
| Companion | Works | Works | None | N/A |
| ARIA actions | Works | Works | None | N/A |
| Smart Hub | Works | Works | None | N/A |
| Super Terminal | Works | Works | None | N/A |
| Semantic FS | Works | Degraded / Works | `~/.local/bin/anion-fuse` | Ensured manifest and bin paths. |
| Cross-device | Works | Works | None | N/A |
| Model Hub | Works | Works | None | N/A |
| Doctor | Works | Works | None | `anion package gate` added. |
| Voice/TTS | Works | Works | None | N/A |
| Reminders/timers/todos | Works | Works | None | N/A |
| Pinned files | Works | Works | None | N/A |
| Local AI workers | Works | Works | None | N/A |

All required fixes from Phase PACK-FIX have been incorporated:
- `anion_paths.py` creates robust fallback paths.
- `anion_manifest.py` verifies asset inclusion.
- User services (`aniond`, `anion-http-bridge`) dynamically configured via `install_services.sh` to use `%h/.local/bin`.
- `anion_bootstrap.py` created.
- `package gate` added to `anion` CLI.
