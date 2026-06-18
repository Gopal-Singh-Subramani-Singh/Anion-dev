# Privacy & Security Architecture

Anion processes highly sensitive data: your personal files, your voice, and your active screen content. We designed the architecture to be uncompromisingly local-first.

## Data Classification & Routing

### 1. File Data & Semantic Indexes
**Strictly Local.** 
All files parsed by the background indexer are embedded using a local, lightweight embedding model (e.g., `all-MiniLM-L6-v2`) running via ONNX or PyTorch. The resulting vectors and SQLite databases live entirely in `~/.data/anion/`. Raw file contents are never transmitted to the cloud.

### 2. Microphone Data & Wake Word
**Strictly Local (by default).**
The wake word engine (OpenWakeWord) runs entirely on your CPU. It constantly overwrites a 3-second rolling buffer in RAM. Audio is never saved to disk. 
When triggered, the captured speech audio is sent to your configured STT (Speech-to-Text) provider. If configured to use local Whisper, no audio ever leaves the machine.

### 3. LLM Prompts & Context
**Configurable.**
Anion generates prompts containing terminal errors, UI states, and file snippets. 
- **Cloud Mode (Default)**: Sends prompts securely via HTTPS to providers like OpenAI or Anthropic. Only the specific context needed to answer the query is sent.
- **Local Mode**: If you install Ollama and configure a local model (e.g., `llama3` or `gemma`), the network interface is completely disabled for LLM queries. Anion becomes 100% air-gapped.

## Permissions & Safety Gates

Because Anion is agentic, it has the theoretical ability to modify files and run commands.

- **The Safety Gate**: `system/safety.py` evaluates every generated action. Any action classified as mutating (write, delete, execute) triggers an interactive prompt. Anion will *never* execute a mutating shell command or overwrite a file without explicit visual or vocal confirmation from the user.
- **Scoping**: Anion runs as your standard user. It does not require and will absolutely reject running under `sudo` privileges. It cannot bypass standard Unix file permissions.

## Telemetry Opt-Out
Anion collects anonymous crash logs to improve stability. This is completely transparent. You can disable it permanently by setting `telemetry: false` in `~/.config/anion/config.yaml`.
