# Changelog

All notable changes to the Anion project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0-beta] - 2026-06-18

### Added
- **Core Platform**: Initial private beta release of the Anion Operating Environment.
- **ARIA Voice Engine**: 
  - Integrated OpenWakeWord for 100% offline, local wake-word detection.
  - Asynchronous TTS streaming pipeline (audio plays while the LLM generates).
  - 3D WebGL Holographic UI Orb (`aria_face.html`) with reactive amplitude scaling.
- **Semantic Engine**:
  - Implementation of `system/anion_memory_engine.py` using ChromaDB for dense vector embeddings.
  - FUSE-based virtual filesystem mounted at `~/semantic`.
- **Terminal Intelligence**:
  - `anion_ct.py` shell hooks for bash/zsh.
  - Automated stderr interception and `anion fix` resolution pipeline.
- **Cross-Device Sync**:
  - Local state delta computation and AES-256-GCM encryption.
  - WebSocket handoff mechanics via `anion_cross_device_dataplane`.
- **Documentation**:
  - Full suite of release documentation added to `release_docs/`.
  - Professional GitHub repository templates (`ISSUE_TEMPLATE`, `PULL_REQUEST_TEMPLATE`).

### Fixed
- Stabilized Electron WebGL context loss errors causing black screens on multi-monitor setups.
- Resolved race condition in the LLM context summarizer where extremely long terminal outputs caused token limit exceptions.
- Hardened `anion_paths.py` to prevent indexing of massive node_modules/venv directories by default.

### Security
- Introduced the `safety.py` execution gate. The system will now interactively prompt for `Y/n` confirmation before passing mutating shell commands to `subprocess.run()`.
