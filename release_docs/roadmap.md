# Product Roadmap

This document outlines the strategic vision and upcoming milestones for the Anion Operating Environment. Features and timelines are subject to change based on community feedback.

## Q3 2026: The "Awareness" Update

The immediate focus post-v1 is expanding Anion's multi-modal capabilities and reducing local resource overhead.

- **Vision Integration (Active Development)**
  - Replacing the static screenshot pipeline with dynamic, low-fps screen encoding.
  - Allowing ARIA to passively "see" your active window to provide unprompted, context-aware suggestions without needing explicitly copied text.
- **Native Wayland Support**
  - Moving away from legacy X11 hooks for window tracking.
  - Implementing wlroots protocols for seamless screen capture and secure keystroke injection.
- **Memory Engine Optimization**
  - Migrating the SQLite timeline database to a dedicated Time-Series schema to handle months of session data without query degradation.
  - Implementing an `HNSW` index for sub-10ms semantic searches over >1M files.

## Q4 2026: The "Swarm" Update

Focusing on cross-device collaboration and peer-to-peer autonomy.

- **P2P Cross-Device Sync**
  - Deprecating the central Relay Servers in favor of direct WebRTC data channels between your local devices.
  - Complete decentralized sync for true air-gapped environments.
- **Proactive Agentic Behaviors**
  - Implementing a "Background Planner" module. If you ask Anion to "Research the new Python 3.14 features and draft a summary", the system will detach the task from the ARIA thread, open a headless browser, browse the web, and surface an ambient notification when the document is ready.
- **Plugin Ecosystem**
  - Stable release of the Anion SDK.
  - Allow community developers to write Python plugins that hook directly into the Action Dispatcher and Semantic Index.

## 2027+: AnionOS

- **Full Custom OS Image**: Packaging the Anion environment directly onto an immutable Linux base (like Fedora Silverblue or NixOS), replacing the traditional desktop metaphor entirely with the Semantic Filesystem and Voice Core.
