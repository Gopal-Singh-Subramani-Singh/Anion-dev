# Phase 4 AI Layer Hardening Summary

This document outlines the architecture, data flows, and fallback rules implemented to harden Anion OS's core AI inference layer.

## Architecture Overview

All interactions with Ollama (or other local models) now pass strictly through the `anion_ollama.py` Centralized Gateway. Direct API bindings (like `urllib.request`) have been removed from individual subsystems (Intent, Context, Semantic File System, Memory, and Planners).

```mermaid
graph TD
    subgraph Subsystems
        I[anion_intent.py]
        P[anion_planner.py]
        C[anion_ct.py]
        F[anion_fs.py]
        M[anion_memory_engine.py]
    end

    subgraph Phase 4 Gateway [anion_ollama.py]
        OG[OllamaGateway Singleton]
        MM[ModelManager State Engine]
        CC[LRU TTL Cache]
        Fallback[Deterministic Fallback Generator]
    end
    
    subgraph Local Provider
        OL[Ollama API :11434]
    end

    I --> OG
    P --> OG
    C --> OG
    F --> OG
    M --> OG

    OG -->|Load/Unload| MM
    OG -->|Cache Check/Miss| CC
    OG -->|Timeout/Error| Fallback
    
    OG -->|HTTP POST| OL
```

## Strict Fallback Rules

If the local AI API fails to load or drops a request, the Gateway intercepts the error and returns a predefined, 100% deterministic fallback to guarantee the subsystem never fully crashes.

### Embedding Fallback
- **Condition:** Occurs if `anion_memory_engine.py` or `anion_fs.py` request a vector for chunk search, but the embed model times out or doesn't exist.
- **Rule:** Texts route to `deterministic_fallback_embed(text)`.
- **Output:** Returns an L2-normalized `64-dim` vector generated sequentially from words via a fixed un-salted `md5` loop. Similar chunks will still hash-match closely enough that vector math doesn't break, though semantic value is lost.

### Generation Fallback
- **Condition:** Generating conversational responses, planners, or command diff summaries.
- **Rule:** Uses `deterministic_fallback_generate(text)`.
- **Output:** Disregards system prompts entirely and outputs a valid JSON frame:
  ```json
  {
      "status": "fallback",
      "message": "AI model unavailable. Returning deterministic fallback response.",
      "input_preview": "[first 200 chars]",
      "source": "deterministic"
  }
  ```

## Model Lifecycle & Operations

Model execution now strictly adheres to a state machine, which guarantees a single-active-model policy to prevent exhausting the GPU/RAM.

```mermaid
stateDiagram-v2
    [*] --> UNLOADED : Gateway Initialization
    
    UNLOADED --> LOADING : ensure_loaded()
    LOADING --> READY : Ollama replies True
    LOADING --> FAILED : Timeout / Connection Refused
    
    READY --> BUSY : Gateway active processing
    BUSY --> READY : Success or Graceful Fail
    
    READY --> UNLOADED : Idle Timeout (300s)
    FAILED --> LOADING : Manual Retry
```

### Resource Constraints
- **Concurrency**: Hard cap of `MAX_CONCURRENT_INFERENCE = 2`. Any request exceeding this limit falls into a wait-queue. If it isn't serviced in 30 seconds, it invokes deterministic fallback.
- **Timeouts**: `30s` for generations, `10s` for fast embeddings.
- **Network**: All URLs must perfectly match `http://127.0.0.1` or `localhost`. External internet connections are rigorously explicitly banned at the base gateway configuration.
