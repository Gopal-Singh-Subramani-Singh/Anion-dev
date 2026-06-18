# Cross-Device Data Plane (Sync)

The Anion Cross-Device Data Plane ensures that your intelligent context follows you seamlessly from your desktop to your laptop.

## The Challenge
Traditional sync tools (like Dropbox or Google Drive) sync *files*. Anion syncs *context*. If you are debugging a complex networking issue on your desktop and move to your laptop, ARIA on the laptop needs to know exactly what you were doing, what commands you ran, and what files you were looking at.

## Architecture & Transport

Sync is managed by the `anion_cross_device_dataplane.py` module, bypassing cloud relay servers entirely.

1. **Local LAN Discovery**: Anion broadcasts `HELLO` packets via UDP on port 5354 to discover peers on your local network.
2. **Pairing**: Devices agree to pair via a 6-digit PIN verification.
3. **Encryption & Transport**: A custom E2E encrypted peer-to-peer payload system is established using **NaCl Curve25519**. The encrypted state diffs are transferred over this channel.
4. **Resolution**: The receiving device applies the state using Last-Write-Wins logic, and timeline events are pushed directly to the UI via Server-Sent Events (SSE) from the `127.0.0.1:9120` core daemon bridge.

## Handoff Mechanics

When you sit down at a new synced device, the UI Shell triggers a **Continuity Banner**.
It prompts: *"You were just looking at `system/anion_planner.py`. Resume session?"*

Clicking "Resume" automatically:
- Opens the file in your default IDE.
- Pre-fills the terminal with your last working directory.
- Restores ARIA's conversational memory so you can immediately say, "Actually, let's try a different approach to that bug."

## Offline Queuing
If you are working offline, state changes are stored in a local SQLite queue (`~/.data/sync_queue.db`). Upon reconnection, the daemon batches the encrypted payloads and synchronizes them with the relay, ensuring no context is permanently lost.
