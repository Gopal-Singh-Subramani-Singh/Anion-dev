# Frequently Asked Questions & Troubleshooting

This document addresses common technical issues and deep-dives into operational questions about the Anion environment.

## General Setup

### Q: Does Anion work completely offline?
**A:** Yes. If you configure Anion to use a local LLM via Ollama (`llm_backend: "local"`), and use local Whisper for STT, all processing (including ARIA and semantic search) happens strictly locally. Keep in mind that performance depends entirely on your local hardware (a dedicated GPU or Apple Silicon is highly recommended for this).

### Q: Why is the ARIA UI Orb just a black screen?
**A:** The `aria_face.html` orb is rendered using WebGL via `three.js`. If you see a black screen, it means your current browser or Electron environment is failing to acquire a WebGL context. 
**Fix:** Ensure Hardware Acceleration is enabled in your OS and graphics drivers are installed. On Linux, ensure `libgl1-mesa-glx` is installed.

### Q: Can I run Anion alongside my existing window manager?
**A:** Yes. The Anion Shell does not replace GNOME, KDE, or i3. It acts as a transparent, click-through overlay on top of your existing DE.

## Filesystem & Search

### Q: How do I clear the Semantic Index and force a rebuild?
**A:** If your search results are acting stale, you can clear the ChromaDB vectors and restart the indexer:
```bash
systemctl --user stop anion-core
rm -rf ~/.data/anion/chromadb
systemctl --user start anion-core
anion index --force
```

### Q: Why isn't the `~/semantic` directory showing my files?
**A:** The semantic mount relies on FUSE. If the daemon crashes, the directory might become an orphaned mountpoint. 
**Fix:** Unmount it manually using `fusermount -u ~/semantic`, then run `systemctl --user restart anion-fuse`.

## Voice & Audio

### Q: ARIA isn't responding to the wake word.
**A:** 
1. Check microphone permissions in the desktop environment.
2. Verify OpenWakeWord is loading by viewing the logs: `journalctl --user -u anion-aria -f`.
3. Try adjusting the `wake_sensitivity` in `config.yaml` from `0.65` down to `0.45`.
