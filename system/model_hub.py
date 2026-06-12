#!/usr/bin/env python3
"""
model_hub.py — Anion Model Hub Backend (Phase M, provider-aware)

Model control center for Anion:
  - Curated local + cloud model registries (Ollama local + Ollama Cloud)
  - Hardware-aware recommendations for local models
  - Role assignment persistence with provider awareness
  - Ollama install/delete/test operations
  - Cloud signin detection via the local Ollama daemon

Cloud model dispatch piggy-backs on the local Ollama daemon: once the user
runs ``ollama signin`` (or clicks the "Sign in to Ollama" button), the
daemon transparently routes ``*-cloud`` model names to ollama.com. We do
*not* ship Ollama API keys; auth lives entirely with the Ollama CLI.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any

# ═══════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════

OLLAMA_BASE_URL = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")
REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models_registry.json")
CLOUD_REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models_registry_cloud.json")
ROLES_PATH = os.path.expanduser("~/.anion/model_roles.json")
LIBRARY_CACHE_PATH = os.path.expanduser("~/.anion/ollama_library_cache.json")
CLOUD_CACHE_PATH = os.path.expanduser("~/.anion/ollama_cloud_cache.json")
CLOUD_STATUS_CACHE_PATH = os.path.expanduser("~/.anion/ollama_cloud_status.json")
LIBRARY_CACHE_TTL = 86400  # 24 hours
CLOUD_CACHE_TTL = 86400    # 24 hours
CLOUD_STATUS_TTL = 300     # 5 minutes — cheap probe, but avoid hammering

# Provider classes — must stay in sync with model_router.ProviderClass
PROVIDER_LOCAL = "local_ollama"
PROVIDER_OLLAMA_CLOUD = "ollama_cloud"
PROVIDER_EXTERNAL_CLOUD = "external_cloud"

VALID_PROVIDERS = {PROVIDER_LOCAL, PROVIDER_OLLAMA_CLOUD, PROVIDER_EXTERNAL_CLOUD}


def infer_provider(model_id: str) -> str:
    """Best-effort provider guess from a model id string.

    Used as a fallback when the registry doesn't list the model.
    """
    mid = (model_id or "").lower()
    if "gemini" in mid:
        return "google_gemini"
    if mid.endswith("-cloud") or ":cloud" in mid or "-cloud:" in mid:
        return PROVIDER_OLLAMA_CLOUD
    return PROVIDER_LOCAL


# Where the ``ollama`` CLI is commonly installed. Systemd user-services
# inherit a stripped PATH that often excludes ``/snap/bin`` and
# ``/usr/local/bin``, so plain ``shutil.which("ollama")`` fails even
# when the binary is right there. We probe a known-paths list before
# falling back to PATH lookup.
_OLLAMA_CANDIDATE_PATHS = (
    "/snap/bin/ollama",
    "/usr/local/bin/ollama",
    "/usr/bin/ollama",
    "/opt/homebrew/bin/ollama",
    "/home/linuxbrew/.linuxbrew/bin/ollama",
    os.path.expanduser("~/.local/bin/ollama"),
)


def _find_ollama_cli() -> str | None:
    """Return the path to the ``ollama`` binary or None.

    Searches PATH first (cheap), then probes well-known absolute paths
    so a stripped systemd-user PATH doesn't make the Sign-in button a
    silent no-op.
    """
    found = shutil.which("ollama")
    if found:
        return found
    for cand in _OLLAMA_CANDIDATE_PATHS:
        try:
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        except Exception:
            continue
    # Honour an explicit override from env.
    env_path = os.environ.get("ANION_OLLAMA_CLI", "")
    if env_path and os.path.isfile(env_path) and os.access(env_path, os.X_OK):
        return env_path
    return None

# Anion role definitions
ROLE_DEFINITIONS = {
    "primary_assistant": {
        "name": "Primary Assistant",
        "description": "Used for general conversation and reasoning.",
        "compatible_tags": ["chat", "reasoning", "general"],
        "icon": "💬",
    },
    "coding": {
        "name": "Coding Model",
        "description": "Used for code help, debugging, and developer workflows.",
        "compatible_tags": ["code"],
        "icon": "💻",
    },
    "embedding": {
        "name": "Embedding Model",
        "description": "Used for retrieval, memory, and semantic search.",
        "compatible_tags": ["embeddings"],
        "icon": "🧠",
    },
    "fast_fallback": {
        "name": "Fast Fallback",
        "description": "Used when speed matters more than depth.",
        "compatible_tags": ["fast", "chat"],
        "icon": "⚡",
    },
    "summary": {
        "name": "Summary Model",
        "description": "Used for condensing information and session summaries.",
        "compatible_tags": ["chat", "reasoning", "general"],
        "icon": "📝",
    },
    "vision": {
        "name": "Vision Model",
        "description": "Used for image understanding and visual analysis.",
        "compatible_tags": ["vision"],
        "icon": "👁",
    },
}

# ═══════════════════════════════════════════════════════════════
# Hardware Detection
# ═══════════════════════════════════════════════════════════════

def get_system_hardware() -> dict[str, Any]:
    """Get current system hardware info for recommendations."""
    info = {"ram_gb": 8, "cpu_count": 4, "ram_available_gb": 4}
    try:
        import psutil
        mem = psutil.virtual_memory()
        info["ram_gb"] = round(mem.total / (1024**3), 1)
        info["ram_available_gb"] = round(mem.available / (1024**3), 1)
        info["cpu_count"] = os.cpu_count() or 4
        info["ram_percent"] = mem.percent
    except ImportError:
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        info["ram_gb"] = round(int(line.split()[1]) / (1024**2), 1)
                    elif line.startswith("MemAvailable:"):
                        info["ram_available_gb"] = round(int(line.split()[1]) / (1024**2), 1)
            info["cpu_count"] = os.cpu_count() or 4
            if info["ram_gb"] > 0:
                info["ram_percent"] = round((1 - info["ram_available_gb"] / info["ram_gb"]) * 100, 1)
        except Exception:
            pass
    return info


def classify_model_for_hardware(model_entry: dict, hw: dict) -> str:
    """Classify model suitability: 'recommended', 'usable', or 'heavy'."""
    min_ram = model_entry.get("min_ram_gb", 4)
    total_ram = hw.get("ram_gb", 8)
    avail_ram = hw.get("ram_available_gb", 4)

    if min_ram <= avail_ram * 0.7:
        return "recommended"
    elif min_ram <= total_ram * 0.8:
        return "usable"
    else:
        return "heavy"


# ═══════════════════════════════════════════════════════════════
# Ollama Library Discovery (Remote, Cached)
# ═══════════════════════════════════════════════════════════════

class OllamaLibraryFetcher:
    """Fetches popular models from ollama.com/library with local caching."""

    LIBRARY_URL = "https://ollama.com/library"
    TAG_URL_TMPL = "https://ollama.com/library/{model}/tags"

    # Models to fetch detailed tag/size info for (top popular ones)
    TOP_N_DETAIL = 40

    @staticmethod
    def fetch_library(force: bool = False) -> list[dict]:
        """Fetch model list from Ollama library. Uses 24h cache."""
        # Check cache first
        if not force and os.path.exists(LIBRARY_CACHE_PATH):
            try:
                with open(LIBRARY_CACHE_PATH) as f:
                    cache = json.load(f)
                age = time.time() - cache.get("fetched_at", 0)
                if age < LIBRARY_CACHE_TTL and cache.get("models"):
                    return cache["models"]
            except Exception:
                pass

        # Fetch from ollama.com
        try:
            req = urllib.request.Request(
                OllamaLibraryFetcher.LIBRARY_URL,
                headers={"User-Agent": "Anion-ModelHub/1.0"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            print(f"[ModelHub] Library fetch failed: {e}")
            # Return stale cache if available
            if os.path.exists(LIBRARY_CACHE_PATH):
                try:
                    with open(LIBRARY_CACHE_PATH) as f:
                        return json.load(f).get("models", [])
                except Exception:
                    pass
            return []

        # Parse model names and descriptions
        models = []
        pairs = re.findall(
            r'href="/library/([^"]+)"[^>]*>.*?<p[^>]*>([^<]+)</p>',
            html, re.DOTALL,
        )
        seen = set()
        for name, desc in pairs:
            name = name.strip().split("/")[0]  # clean path fragments
            if name in seen or not name:
                continue
            seen.add(name)
            desc = desc.strip().replace("&#39;", "'").replace("&amp;", "&")
            models.append({
                "name": name,
                "description": desc[:120],
            })

        # Fetch tag/size details for top N popular models
        for entry in models[:OllamaLibraryFetcher.TOP_N_DETAIL]:
            try:
                tags_info = OllamaLibraryFetcher._fetch_tags(entry["name"])
                entry["tags"] = tags_info
            except Exception:
                entry["tags"] = []

        # Cache result
        try:
            os.makedirs(os.path.dirname(LIBRARY_CACHE_PATH), exist_ok=True)
            with open(LIBRARY_CACHE_PATH, "w") as f:
                json.dump({"fetched_at": time.time(), "models": models}, f)
        except Exception:
            pass

        return models

    @staticmethod
    def _fetch_tags(model_name: str) -> list[dict]:
        """Fetch available tags (variants) for a model."""
        url = OllamaLibraryFetcher.TAG_URL_TMPL.format(model=model_name)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Anion-ModelHub/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except Exception:
            return []

        # Extract tag names
        raw_tags = re.findall(
            rf'href="/library/{re.escape(model_name)}:([^"]+)"', html
        )
        # Extract sizes
        raw_sizes = re.findall(r'(\d+(?:\.\d+)?\s*(?:GB|MB))', html)

        # Deduplicate tags (they appear twice in the HTML)
        tags_seen = []
        sizes_seen = []
        for t in raw_tags:
            if t not in tags_seen:
                tags_seen.append(t)
        for s in raw_sizes:
            if s not in sizes_seen:
                sizes_seen.append(s)

        result = []
        for i, tag in enumerate(tags_seen):
            size_str = sizes_seen[i] if i < len(sizes_seen) else ""
            # Parse size to GB
            size_gb = 0.0
            if "GB" in size_str:
                size_gb = float(size_str.replace("GB", "").strip())
            elif "MB" in size_str:
                size_gb = float(size_str.replace("MB", "").strip()) / 1024

            # Guess parameter size from tag name
            param_match = re.search(r'(\d+(?:\.\d+)?[bB])', tag)
            param_size = param_match.group(0).upper() if param_match else ""

            result.append({
                "tag": tag,
                "size_str": size_str,
                "size_gb": round(size_gb, 1),
                "param_size": param_size,
            })
        return result

    @staticmethod
    def to_registry_entries(library_models: list[dict], hw: dict) -> list[dict]:
        """Convert library models to registry-compatible entries.

        Expands each model's tags into individual entries (e.g., qwen3:4b, qwen3:8b).
        Only includes small/medium variants that could reasonably run locally.
        """
        entries = []
        max_ram = hw.get("ram_gb", 8)
        avail_ram = hw.get("ram_available_gb", 4)

        for lm in library_models:
            name = lm["name"]
            desc = lm.get("description", "")
            tags = lm.get("tags", [])

            if not tags:
                # No tag detail — add a generic "latest" entry
                entries.append({
                    "id": f"{name}:latest",
                    "display_name": name.replace("-", " ").title(),
                    "family": name.split("-")[0] if "-" in name else name,
                    "purpose_tags": _guess_purpose_tags(name, desc),
                    "recommended_roles": [],
                    "parameter_size": "Unknown",
                    "approximate_size_gb": 0,
                    "short_description": desc,
                    "use_case_label": desc[:60],
                    "min_ram_gb": 4,
                    "category": "medium",
                    "official": False,
                    "source": "ollama_library",
                })
                continue

            # Filter to variants that can run on this hardware
            viable = []
            has_latest = False
            for tag_info in tags:
                tag = tag_info["tag"]
                size_gb = tag_info.get("size_gb", 0)
                param_size = tag_info.get("param_size", "")

                if tag == "latest":
                    has_latest = True

                # Skip variants too large for this system
                if size_gb > max_ram * 0.9 and size_gb > 0:
                    continue

                viable.append(tag_info)

            # Keep at most 2 best variants per model:
            # - "latest" (if it fits)
            # - the largest variant that fits comfortably in available RAM
            selected = []
            # Pick latest first
            for v in viable:
                if v["tag"] == "latest":
                    selected.append(v)
                    break

            # Pick the best-fit variant (largest that fits in available RAM)
            fitting = [v for v in viable if v.get("size_gb", 0) <= avail_ram and v["tag"] != "latest"]
            if fitting:
                fitting.sort(key=lambda x: x.get("size_gb", 0), reverse=True)
                if fitting[0] not in selected:
                    selected.append(fitting[0])

            # If nothing selected yet, just take smallest viable
            if not selected and viable:
                viable.sort(key=lambda x: x.get("size_gb", 99))
                selected.append(viable[0])

            # Convert selected variants to entries
            for tag_info in selected:
                tag = tag_info["tag"]
                size_gb = tag_info.get("size_gb", 0)
                param_size = tag_info.get("param_size", "")

                if size_gb <= 2:
                    category = "small"
                elif size_gb <= 8:
                    category = "medium"
                else:
                    category = "large"

                model_id = f"{name}:{tag}"
                display = f"{name.replace('-', ' ').title()} {param_size or tag}".strip()

                entries.append({
                    "id": model_id,
                    "display_name": display,
                    "family": name.split("-")[0] if "-" in name else name,
                    "purpose_tags": _guess_purpose_tags(name, desc),
                    "recommended_roles": [],
                    "parameter_size": param_size or tag,
                    "approximate_size_gb": size_gb,
                    "short_description": desc,
                    "use_case_label": desc[:60],
                    "min_ram_gb": max(1, size_gb * 1.2),
                    "category": category,
                    "official": False,
                    "source": "ollama_library",
                })

        return entries


def _guess_purpose_tags(name: str, desc: str) -> list[str]:
    """Infer purpose tags from model name and description."""
    tags = []
    lower = (name + " " + desc).lower()
    if any(k in lower for k in ["code", "coder", "programming", "developer"]):
        tags.append("code")
    if any(k in lower for k in ["embed", "embedding", "retrieval", "bge"]):
        tags.append("embeddings")
    if any(k in lower for k in ["vision", "image", "visual", "llava", "minicpm-v"]):
        tags.append("vision")
    if any(k in lower for k in ["tiny", "0.5b", "1b", "small", "mini", "fast"]):
        tags.append("fast")
    if not tags:
        tags.append("chat")
    return tags


# ═══════════════════════════════════════════════════════════════
# Ollama Cloud Discovery — scrape /search?c=cloud for live list
# ═══════════════════════════════════════════════════════════════

class OllamaCloudFetcher:
    """Scrapes the live cloud-models catalogue from ollama.com/search?c=cloud.

    Falls back to the curated ``models_registry_cloud.json`` when offline.
    Uses a 24h disk cache identical in spirit to ``OllamaLibraryFetcher``
    so we don't pummel ollama.com on every page open.
    """

    SEARCH_URL = "https://ollama.com/search?c=cloud"
    USER_AGENT = "Anion-ModelHub/1.0 (cloud-fetcher)"

    # A "size token" is anything that looks like a parameter-count tag in
    # the small chip on the model card: e2b, e4b, 4b, 26b, 31b, 80b, 122b…
    _SIZE_RE = re.compile(r"^[a-z]?\d+(?:\.\d+)?b$")

    @staticmethod
    def _build_id(name: str, size: str) -> str:
        """Construct an Ollama model id.

        Cloud models use the convention ``<name>:<size>-cloud`` for
        sized variants and ``<name>:cloud`` for catch-alls.
        """
        if not size or size == "cloud":
            return f"{name}:cloud"
        return f"{name}:{size}-cloud"

    @staticmethod
    def _display(name: str, size: str) -> str:
        clean = name.replace("-", " ").title()
        if size and size != "cloud":
            return f"{clean} {size.upper()} (Cloud)"
        return f"{clean} (Cloud)"

    @staticmethod
    def fetch_cloud_search(force: bool = False) -> list[dict]:
        """Return registry-shaped entries for every cloud model.

        Honours a 24h cache at :data:`CLOUD_CACHE_PATH`. On any network
        failure returns the cached payload if any, otherwise an empty
        list — the caller is responsible for falling back to the static
        ``models_registry_cloud.json``.
        """
        # Cache hit?
        if not force and os.path.exists(CLOUD_CACHE_PATH):
            try:
                with open(CLOUD_CACHE_PATH) as f:
                    cache = json.load(f)
                age = time.time() - cache.get("fetched_at", 0)
                if age < CLOUD_CACHE_TTL and cache.get("models"):
                    return cache["models"]
            except Exception:
                pass

        try:
            req = urllib.request.Request(
                OllamaCloudFetcher.SEARCH_URL,
                headers={"User-Agent": OllamaCloudFetcher.USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except Exception as exc:
            print(f"[ModelHub] cloud search fetch failed: {exc}")
            # Stale cache rather than nothing.
            if os.path.exists(CLOUD_CACHE_PATH):
                try:
                    with open(CLOUD_CACHE_PATH) as f:
                        return json.load(f).get("models", [])
                except Exception:
                    return []
            return []

        models = OllamaCloudFetcher._parse_search_html(html)

        # Persist cache (best-effort)
        try:
            os.makedirs(os.path.dirname(CLOUD_CACHE_PATH), exist_ok=True)
            with open(CLOUD_CACHE_PATH, "w") as f:
                json.dump({"fetched_at": time.time(), "models": models}, f)
        except Exception:
            pass
        return models

    @staticmethod
    def _parse_search_html(html: str) -> list[dict]:
        """Walk every ``href="/library/<name>"`` card and extract metadata.

        For each model we then hit ``/library/<name>/tags`` to discover
        the *real* cloud tag(s). The size chips on the search-result
        cards (``e2b``, ``e4b``, ``26b``, ``31b``…) are misleading —
        only specific tags are actually published as cloud models, e.g.
        ``gemma4:31b-cloud`` exists but ``gemma4:e4b-cloud`` does not.
        """
        out: list[dict] = []
        seen: set = set()

        anchors = [m for m in re.finditer(r'href="/library/([^/"#?]+)"', html)]
        for i, anchor in enumerate(anchors):
            name = anchor.group(1).strip().lower()
            if not name or name in seen:
                continue
            seen.add(name)
            start = anchor.start()
            end = anchors[i + 1].start() if i + 1 < len(anchors) else len(html)
            block = html[start:end]

            # Description.
            desc_m = re.search(
                r'<p class="max-w-lg[^"]*"[^>]*>([^<]+)</p>',
                block,
            )
            desc = ""
            if desc_m:
                desc = desc_m.group(1).strip()
                desc = (desc.replace("&amp;", "&")
                            .replace("&#39;", "'")
                            .replace("&quot;", '"')
                            .replace("&nbsp;", " "))

            # Capability tags (vision / tools / thinking / audio).
            caps = [
                m.group(1).strip().lower()
                for m in re.finditer(
                    r'x-test-capability[^>]*>([^<]+)</span>', block,
                )
            ]

            # Discover the model's REAL cloud tags from its /tags page.
            cloud_tags = OllamaCloudFetcher._cloud_tags_for(name)
            if not cloud_tags:
                # Defensive fallback — emit a single ``:cloud`` entry so
                # the model still surfaces, but we know we couldn't
                # confirm the exact tag.
                cloud_tags = ["cloud"]

            for tag in cloud_tags:
                purpose = list(caps)
                purpose += _guess_purpose_tags(name, desc)
                purpose = list(dict.fromkeys(purpose))
                # Pull a parameter-size hint from the tag itself.
                size_match = re.match(r"(\d+(?:\.\d+)?[a-z]?b)", tag)
                param_size = (size_match.group(1).upper()
                              if size_match else "Cloud")
                model_id = f"{name}:{tag}"
                display = OllamaCloudFetcher._display_for_tag(name, tag)

                out.append({
                    "id": model_id,
                    "provider": PROVIDER_OLLAMA_CLOUD,
                    "display_name": display,
                    "family": name.split("-")[0],
                    "purpose_tags": purpose,
                    "official": True,
                    "recommended_roles": OllamaCloudFetcher._guess_roles(purpose),
                    "parameter_size": param_size,
                    "approximate_size_gb": 0,
                    "short_description": desc[:240] or f"Ollama Cloud model: {name}.",
                    "use_case_label": (desc[:60] or name).strip(),
                    "min_ram_gb": 0,
                    "category": "cloud",
                    "source": "ollama_cloud_search",
                })

        return out

    @staticmethod
    def _display_for_tag(name: str, tag: str) -> str:
        clean = name.replace("-", " ").title()
        if tag in ("cloud", "latest"):
            return f"{clean} (Cloud)"
        # Tag like '31b-cloud' → display "Gemma4 31B (Cloud)"
        size_part = tag.split("-cloud")[0] if "-cloud" in tag else tag
        return f"{clean} {size_part.upper()} (Cloud)"

    @staticmethod
    def _cloud_tags_for(name: str) -> list[str]:
        """Fetch ``/library/<name>/tags`` and return the cloud tags."""
        url = f"https://ollama.com/library/{name}/tags"
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": OllamaCloudFetcher.USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except Exception:
            return []

        tags = re.findall(rf'/library/{re.escape(name)}:([^"#?]+?)"', html)
        # Deduplicate, preserve order.
        seen: list[str] = []
        for t in tags:
            t = t.strip()
            if not t or t in seen:
                continue
            seen.append(t)
        # Keep only tags that are explicitly cloud-marked.
        cloud_tags = [t for t in seen if "cloud" in t.lower()]
        return cloud_tags

    @staticmethod
    def _guess_roles(purpose_tags: list[str]) -> list[str]:
        roles: list[str] = []
        if "code" in purpose_tags:
            roles.append("coding")
        if "embeddings" in purpose_tags:
            roles.append("embedding")
        if "vision" in purpose_tags:
            roles.append("vision")
        if "fast" in purpose_tags:
            roles.append("fast_fallback")
        # Anything chat-y is a candidate for primary_assistant + summary.
        if any(t in purpose_tags for t in ("chat", "reasoning", "tools", "thinking")):
            if "primary_assistant" not in roles:
                roles.append("primary_assistant")
            if "summary" not in roles:
                roles.append("summary")
        return roles or ["primary_assistant"]


# ═══════════════════════════════════════════════════════════════
# Model Hub Engine
# ═══════════════════════════════════════════════════════════════

class ModelHub:
    """Core Model Hub logic: registry, roles, Ollama operations."""

    def __init__(self, on_progress=None, on_action_done=None):
        self._registry: list[dict] = []
        self._cloud_registry: list[dict] = []
        self._library_models: list[dict] = []  # from Ollama library
        self._installed: list[dict] = []
        self._roles: dict[str, str] = {}
        self._lock = threading.Lock()
        self._on_progress = on_progress
        self._on_action_done = on_action_done
        self._active_operations: dict[str, str] = {}  # model_id -> status
        self._cloud_status_cache: dict | None = None
        self._load_registry()
        self._load_cloud_registry()
        self._load_roles()
        self._load_library_cache()

    # ── Registry ──

    def _load_registry(self):
        """Load curated local model registry from JSON."""
        try:
            if os.path.exists(REGISTRY_PATH):
                with open(REGISTRY_PATH) as f:
                    raw = json.load(f)
                # Backfill provider for legacy entries.
                for entry in raw:
                    entry.setdefault("provider", PROVIDER_LOCAL)
                self._registry = raw
        except Exception as e:
            print(f"[ModelHub] Registry load error: {e}")
            self._registry = []

    def _load_cloud_registry(self):
        """Load the cloud model registry.

        Strategy: prefer the live ``ollama.com/search?c=cloud`` catalogue
        (cached for 24h on disk). The bundled
        ``models_registry_cloud.json`` is used only as an offline
        fallback — once we have a live fetch the seed is discarded
        entirely, because the seed may contain stale or invented tags
        that ollama.com no longer publishes.
        """
        # Live fetch (cached). Errors / offline → empty list.
        live: list[dict] = []
        try:
            live = OllamaCloudFetcher.fetch_cloud_search(force=False) or []
        except Exception as exc:
            print(f"[ModelHub] live cloud fetch error: {exc}")
            live = []

        if live:
            # Trust the live data. The seed's role is purely offline-fallback.
            self._cloud_registry = live
            return

        # No live data — use the bundled seed so the UI still has
        # something to render.
        seed: list[dict] = []
        try:
            if os.path.exists(CLOUD_REGISTRY_PATH):
                with open(CLOUD_REGISTRY_PATH) as f:
                    raw = json.load(f)
                for entry in raw:
                    entry.setdefault("provider", PROVIDER_OLLAMA_CLOUD)
                    entry.setdefault("approximate_size_gb", 0)
                    entry.setdefault("min_ram_gb", 0)
                    entry.setdefault("category", "cloud")
                    entry.setdefault("source", "static_seed")
                seed = raw
        except Exception as exc:
            print(f"[ModelHub] static cloud registry load error: {exc}")
            seed = []
        self._cloud_registry = seed

    def get_registry(self) -> list[dict]:
        """Return the curated *local* model registry."""
        return list(self._registry)

    def get_cloud_registry(self) -> list[dict]:
        """Return the curated cloud model registry."""
        return list(self._cloud_registry)

    def get_combined_registry(self) -> list[dict]:
        """Return local + cloud entries merged into one list."""
        return list(self._registry) + list(self._cloud_registry)

    def find_registry_entry(self, model_id: str) -> dict | None:
        """Public lookup across local + cloud registries (and the library cache)."""
        for entry in self._registry:
            if entry.get("id") == model_id:
                return entry
        for entry in self._cloud_registry:
            if entry.get("id") == model_id:
                return entry
        return None

    def get_provider_for(self, model_id: str) -> str:
        """Resolve the provider for a model id. Falls back to a name-based guess."""
        entry = self.find_registry_entry(model_id)
        if entry and entry.get("provider") in VALID_PROVIDERS:
            return entry["provider"]
        return infer_provider(model_id)

    def _load_library_cache(self):
        """Load cached Ollama library models (non-blocking)."""
        try:
            if os.path.exists(LIBRARY_CACHE_PATH):
                with open(LIBRARY_CACHE_PATH) as f:
                    cache = json.load(f)
                self._library_models = cache.get("models", [])
        except Exception:
            self._library_models = []

    def refresh_library(self, force: bool = False) -> int:
        """Fetch/refresh the Ollama library AND the cloud catalogue.

        Returns the count of discovered library models (cloud refresh is
        opportunistic — see :meth:`refresh_cloud` for a typed result).
        """
        try:
            self._library_models = OllamaLibraryFetcher.fetch_library(force=force)
        except Exception as e:
            print(f"[ModelHub] Library refresh error: {e}")
        # Always pair the local-library refresh with a cloud refresh —
        # they share the same 24h cadence and one button in the UI.
        try:
            self.refresh_cloud(force=force)
        except Exception as e:
            print(f"[ModelHub] Cloud refresh error: {e}")
        return len(self._library_models)

    def refresh_cloud(self, force: bool = True) -> dict:
        """Re-scrape ``ollama.com/search?c=cloud`` and rebuild the cloud registry.

        Returns ``{ok, count, source}`` so the UI can surface a useful
        message when the user clicks Refresh.
        """
        try:
            live = OllamaCloudFetcher.fetch_cloud_search(force=force) or []
        except Exception as exc:
            return {"ok": False, "error": str(exc), "count": 0}
        # Re-merge with the static seed.
        self._load_cloud_registry()
        return {
            "ok": True,
            "count": len(self._cloud_registry),
            "live_count": len(live),
            "source": "ollama.com/search?c=cloud",
        }

    def get_library_age_hours(self) -> float:
        """How old is the cached library data (in hours)."""
        try:
            if os.path.exists(LIBRARY_CACHE_PATH):
                with open(LIBRARY_CACHE_PATH) as f:
                    cache = json.load(f)
                age_s = time.time() - cache.get("fetched_at", 0)
                return round(age_s / 3600, 1)
        except Exception:
            pass
        return -1  # never fetched

    # ── Roles ──

    def _load_roles(self):
        """Load role assignments from disk.

        The on-disk schema is ``{role: model_id_string}``. Be defensive:
        if a maintenance script has written the alternate
        ``{role: {"model_id": "...", "provider": "..."}}`` shape (which
        only ``get_roles_with_providers`` returns), normalize it back to
        the canonical string form. Mixing the two crashes the UI's Roles
        tab and the model_router's hub-roles overlay because both expect
        plain strings.
        """
        try:
            if os.path.exists(ROLES_PATH):
                with open(ROLES_PATH) as f:
                    raw = json.load(f)
            else:
                raw = {}
        except Exception:
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        normalized: dict[str, str] = {}
        rewritten = False
        for role, val in raw.items():
            if isinstance(val, str):
                normalized[role] = val
            elif isinstance(val, dict):
                mid = val.get("model_id") or val.get("id") or ""
                if mid:
                    normalized[role] = mid
                    rewritten = True
                # else: drop empty/malformed entry silently
            elif val is not None:
                # Anything else (list, int, etc.) is malformed — skip.
                rewritten = True
        self._roles = normalized
        # If we had to repair anything, persist the canonical form so the
        # next reader sees clean data.
        if rewritten:
            try:
                self._save_roles()
            except Exception:
                pass

    def _save_roles(self):
        """Persist role assignments to disk."""
        try:
            os.makedirs(os.path.dirname(ROLES_PATH), exist_ok=True)
            with open(ROLES_PATH, "w") as f:
                json.dump(self._roles, f, indent=2)
        except Exception as e:
            print(f"[ModelHub] Role save error: {e}")

    def get_roles(self) -> dict[str, str]:
        """Return current role -> model_id mapping."""
        return dict(self._roles)

    def assign_role(self, role: str, model_id: str) -> dict:
        """Assign a model to a role. Returns status dict."""
        if role not in ROLE_DEFINITIONS:
            return {"ok": False, "error": f"Unknown role: {role}"}

        # Compatibility warning
        warning = ""
        entry = self.find_registry_entry(model_id)
        if entry:
            role_def = ROLE_DEFINITIONS[role]
            tags = set(entry.get("purpose_tags", []))
            compat = set(role_def.get("compatible_tags", []))
            if not tags.intersection(compat):
                warning = (
                    f"'{entry.get('display_name', model_id)}' may not be ideal for "
                    f"{role_def['name']}. It's designed for: {', '.join(tags)}"
                )

        provider = self.get_provider_for(model_id)
        # Cloud models are usable immediately if Ollama is signed in. We
        # warn but don't refuse — assignment is still a valid intent.
        if provider == PROVIDER_OLLAMA_CLOUD:
            status = self.get_cloud_status(force_refresh=False)
            if not status.get("signed_in"):
                pre = warning + " · " if warning else ""
                warning = (
                    pre
                    + "Cloud model assigned, but Ollama is not signed in. "
                    + "Click 'Sign in to Ollama' to enable cloud calls."
                )

        self._roles[role] = model_id
        self._save_roles()
        return {"ok": True, "warning": warning, "provider": provider}

    def clear_role(self, role: str) -> dict:
        """Clear a role assignment."""
        self._roles.pop(role, None)
        self._save_roles()
        return {"ok": True}

    def restore_defaults(self) -> dict:
        """Restore recommended default role assignments.

        Prefers locally-installed models; falls back to recommended cloud
        models if a role has no matching local model and the user is signed
        in to Ollama Cloud.
        """
        installed_ids = {m.get("name", "") for m in self._installed}
        cloud_signed_in = self.get_cloud_status(force_refresh=False).get("signed_in", False)
        defaults = {}
        for role_key, role_def in ROLE_DEFINITIONS.items():
            picked = ""
            # 1) Prefer a local model that is installed AND recommends this role.
            for entry in self._registry:
                eid = entry.get("id", "")
                if eid in installed_ids and role_key in entry.get("recommended_roles", []):
                    picked = eid
                    break
            # 2) Fall back to a cloud model that recommends this role.
            if not picked and cloud_signed_in:
                for entry in self._cloud_registry:
                    if role_key in entry.get("recommended_roles", []):
                        picked = entry.get("id", "")
                        break
            if picked:
                defaults[role_key] = picked
        self._roles = defaults
        self._save_roles()
        return {"ok": True, "roles": defaults}

    def get_roles_with_models_assigned(self, role: str) -> list[str]:
        """Get list of roles that use a specific model."""
        return [r for r, m in self._roles.items() if m == role]

    # ── Installed Models ──

    def fetch_installed_models(self) -> list[dict]:
        """Query Ollama for installed models."""
        try:
            req = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/tags")
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = data.get("models", [])
            self._installed = models
            return models
        except Exception as e:
            print(f"[ModelHub] Fetch installed error: {e}")
            return list(self._installed)

    def is_installed(self, model_id: str) -> bool:
        """Check if a model is installed (exact match only)."""
        for m in self._installed:
            name = m.get("name", "")
            if name == model_id:
                return True
        return False

    # ── Available Models (registry + installed merge) ──

    def get_available_models(self) -> list[dict]:
        """Merge registry with installed state and hardware recommendations."""
        hw = get_system_hardware()
        installed_names = set()
        installed_sizes = {}
        for m in self._installed:
            name = m.get("name", "")
            installed_names.add(name)
            installed_sizes[name] = m.get("size", 0)

        result = []
        handled_ids = set()

        # 1. First, process curated registry models
        for entry in self._registry:
            eid = entry.get("id", "")
            is_inst = eid in installed_names
            handled_ids.add(eid)

            hw_class = classify_model_for_hardware(entry, hw)
            assigned_roles = [r for r, mid in self._roles.items() if mid == eid]

            model = {
                **entry,
                "installed": is_inst,
                "available": is_inst,
                "hw_recommendation": hw_class,
                "assigned_roles": assigned_roles,
                "installed_size_bytes": installed_sizes.get(eid, 0),
                "is_active": len(assigned_roles) > 0,
                "operation_status": self._active_operations.get(eid, ""),
                "official": True,
                "provider": entry.get("provider", PROVIDER_LOCAL),
            }
            result.append(model)

        # 2. Add any other models found in Ollama that aren't in the registry
        for name in installed_names:
            if name in handled_ids:
                continue
            handled_ids.add(name)

            # Cloud-shaped names (foo:31b-cloud, bar:cloud …) the user
            # has pulled but that don't appear in our cloud registry —
            # surface them as cloud cards rather than generic locals
            # so the UI shows the right CLOUD badge and Test / Assign
            # actions instead of a misleading "~0 GB" pill.
            if infer_provider(name) == PROVIDER_OLLAMA_CLOUD:
                size_bytes = installed_sizes.get(name, 0)
                assigned_roles = [r for r, mid in self._roles.items() if mid == name]
                result.append({
                    "id": name,
                    "display_name": name,
                    "family": name.split(":")[0].split("-")[0],
                    "purpose_tags": ["chat"],
                    "recommended_roles": [],
                    "parameter_size": "Cloud",
                    "approximate_size_gb": 0,
                    "short_description": "Custom Ollama Cloud model pulled locally.",
                    "use_case_label": "Custom cloud model",
                    "category": "cloud",
                    "installed": True,
                    "available": True,
                    "hw_recommendation": "recommended",
                    "assigned_roles": assigned_roles,
                    "installed_size_bytes": size_bytes,
                    "is_active": len(assigned_roles) > 0,
                    "operation_status": self._active_operations.get(name, ""),
                    "official": False,
                    "provider": PROVIDER_OLLAMA_CLOUD,
                    "requires_signin": False,
                })
                continue

            # Create a generic entry for unlisted models
            size_bytes = installed_sizes.get(name, 0)
            ram_estimate = (size_bytes / (1024**3)) * 1.2 # Rough estimate for RAM usage

            # Basic classification for generic models
            hw_class = "usable"
            if ram_estimate > hw.get("ram_available_gb", 4):
                hw_class = "heavy"
            elif ram_estimate < 2:
                hw_class = "recommended"

            assigned_roles = [r for r, mid in self._roles.items() if mid == name]

            generic_entry = {
                "id": name,
                "display_name": name,
                "family": "other",
                "purpose_tags": ["custom"],
                "recommended_roles": [],
                "parameter_size": "Unknown",
                "approximate_size_gb": round(size_bytes / (1024**3), 1),
                "short_description": "Manually installed local model.",
                "use_case_label": "Custom Model",
                "category": "medium",
                "installed": True,
                "hw_recommendation": hw_class,
                "assigned_roles": assigned_roles,
                "installed_size_bytes": size_bytes,
                "is_active": len(assigned_roles) > 0,
                "operation_status": self._active_operations.get(name, ""),
                "official": False,
                "provider": infer_provider(name),
            }
            result.append(generic_entry)

        # 3. Merge curated cloud registry entries (always present, no install)
        cloud_signed_in = self.get_cloud_status(force_refresh=False).get("signed_in", False)
        for entry in self._cloud_registry:
            cid = entry.get("id", "")
            if cid in handled_ids:
                continue
            handled_ids.add(cid)
            # Cloud models can also be locally "pulled" via ``ollama pull``
            # — that just registers them in the local daemon for use by
            # name. Reflect that state so the Discover tab can show a
            # "Pulled · Ready" badge and the Installed tab shows them
            # with a Delete button.
            is_pulled = cid in installed_names
            assigned_roles = [r for r, mid in self._roles.items() if mid == cid]
            model = {
                **entry,
                # ``installed`` now means "registered with local Ollama"
                # — true for cloud models the user pulled. Weights still
                # live on ollama.com.
                "installed": is_pulled,
                # Available right now? Either we pulled it (works
                # offline-cached metadata + cloud weights), or we're
                # signed in to Ollama Cloud.
                "available": is_pulled or cloud_signed_in,
                "hw_recommendation": "recommended",
                "assigned_roles": assigned_roles,
                "installed_size_bytes": installed_sizes.get(cid, 0),
                "is_active": len(assigned_roles) > 0,
                "operation_status": self._active_operations.get(cid, ""),
                "official": entry.get("official", True),
                "provider": entry.get("provider", PROVIDER_OLLAMA_CLOUD),
                # Sign-in is only required when nothing is pulled and
                # the user isn't signed in to Ollama Cloud.
                "requires_signin": (not is_pulled) and (not cloud_signed_in),
            }
            result.append(model)

        # 4. Merge Ollama library models (cached, not in registry or local)
        if self._library_models:
            lib_entries = OllamaLibraryFetcher.to_registry_entries(
                self._library_models, hw
            )
            for le in lib_entries:
                lid = le.get("id", "")
                if lid in handled_ids:
                    continue
                handled_ids.add(lid)

                is_inst = lid in installed_names
                hw_class = classify_model_for_hardware(le, hw)
                assigned_roles = [r for r, mid in self._roles.items() if mid == lid]

                model = {
                    **le,
                    "installed": is_inst,
                    "hw_recommendation": hw_class,
                    "assigned_roles": assigned_roles,
                    "installed_size_bytes": installed_sizes.get(lid, 0),
                    "is_active": len(assigned_roles) > 0,
                    "operation_status": self._active_operations.get(lid, ""),
                }
                result.append(model)

        # 5. Inject Google Gemini Models
        gemini_id = "gemini-1.5-flash"
        if gemini_id not in handled_ids:
            handled_ids.add(gemini_id)
            assigned_roles = [r for r, mid in self._roles.items() if mid == gemini_id]
            result.append({
                "id": gemini_id,
                "display_name": "gemini-1.5-flash",
                "family": "gemini",
                "purpose_tags": ["chat", "vision", "fast", "reasoning"],
                "recommended_roles": [],
                "parameter_size": "Cloud",
                "approximate_size_gb": 0,
                "short_description": "Extremely fast and capable vision-enabled model by Google.",
                "use_case_label": "Google Gemini API",
                "category": "cloud",
                "installed": True,
                "available": True,
                "hw_recommendation": "recommended",
                "assigned_roles": assigned_roles,
                "installed_size_bytes": 0,
                "is_active": len(assigned_roles) > 0,
                "operation_status": "",
                "official": True,
                "provider": "google_gemini",
                "requires_signin": False,
            })

        return result

    # ── Install / Delete ──

    def install_model(self, model_id: str) -> dict:
        """Start async model pull from Ollama."""
        with self._lock:
            if model_id in self._active_operations:
                return {"ok": False, "error": "Operation already in progress"}
            self._active_operations[model_id] = "installing"

        def _do_install():
            try:
                body = json.dumps({"name": model_id, "stream": False}).encode("utf-8")
                req = urllib.request.Request(
                    f"{OLLAMA_BASE_URL}/api/pull",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                if self._on_progress:
                    self._on_progress(model_id, "Downloading...")

                with urllib.request.urlopen(req, timeout=1800) as resp:
                    resp.read()

                with self._lock:
                    self._active_operations.pop(model_id, None)
                self.fetch_installed_models()
                if self._on_action_done:
                    self._on_action_done(model_id, "install", True, "Model installed successfully")
            except Exception as e:
                with self._lock:
                    self._active_operations.pop(model_id, None)
                if self._on_action_done:
                    self._on_action_done(model_id, "install", False, str(e))

        t = threading.Thread(target=_do_install, daemon=True)
        t.start()
        return {"ok": True, "message": "Install started"}

    def delete_model(self, model_id: str) -> dict:
        """Delete a model from Ollama."""
        # Check role warnings
        attached_roles = [r for r, mid in self._roles.items() if mid == model_id]

        with self._lock:
            if model_id in self._active_operations:
                return {"ok": False, "error": "Operation already in progress"}
            self._active_operations[model_id] = "deleting"

        def _do_delete():
            try:
                body = json.dumps({"name": model_id}).encode("utf-8")
                req = urllib.request.Request(
                    f"{OLLAMA_BASE_URL}/api/delete",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="DELETE",
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp.read()

                # Clear roles that used this model
                for role in attached_roles:
                    self._roles.pop(role, None)
                if attached_roles:
                    self._save_roles()

                with self._lock:
                    self._active_operations.pop(model_id, None)
                self.fetch_installed_models()
                if self._on_action_done:
                    self._on_action_done(model_id, "delete", True, "Model deleted")
            except Exception as e:
                with self._lock:
                    self._active_operations.pop(model_id, None)
                if self._on_action_done:
                    self._on_action_done(model_id, "delete", False, str(e))

        t = threading.Thread(target=_do_delete, daemon=True)
        t.start()
        return {"ok": True, "warning_roles": attached_roles}

    # ── Test Model ──

    def test_model(self, model_id: str, prompt: str) -> dict:
        """Run a test prompt against a model. Returns result dict."""
        entry = self._find_registry_entry(model_id)
        is_embedding = entry and "embeddings" in entry.get("purpose_tags", []) if entry else False

        if is_embedding:
            return self._test_embedding(model_id, prompt)
        else:
            return self._test_generate(model_id, prompt)

    def _test_generate(self, model_id: str, prompt: str) -> dict:
        """Test a generative model."""
        try:
            t0 = time.time()
            body = json.dumps({
                "model": model_id,
                "prompt": prompt or "Hello! Briefly introduce yourself in 2 sentences.",
                "stream": False,
                "options": {"num_predict": 150},
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{OLLAMA_BASE_URL}/api/generate",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))

            latency_ms = int((time.time() - t0) * 1000)
            return {
                "ok": True,
                "type": "generate",
                "output": (data.get("response") or "").strip(),
                "latency_ms": latency_ms,
                "model": model_id,
            }
        except Exception as e:
            return {"ok": False, "type": "generate", "error": str(e), "model": model_id}

    def _test_embedding(self, model_id: str, text: str) -> dict:
        """Test an embedding model."""
        try:
            t0 = time.time()
            body = json.dumps({
                "model": model_id,
                "prompt": text or "Test embedding generation for Anion model hub.",
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{OLLAMA_BASE_URL}/api/embeddings",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))

            latency_ms = int((time.time() - t0) * 1000)
            embedding = data.get("embedding", [])
            return {
                "ok": True,
                "type": "embedding",
                "output": f"✓ Generated {len(embedding)}-dimensional embedding vector",
                "dimensions": len(embedding),
                "latency_ms": latency_ms,
                "model": model_id,
            }
        except Exception as e:
            return {"ok": False, "type": "embedding", "error": str(e), "model": model_id}

    # ── Helpers ──

    def _find_registry_entry(self, model_id: str) -> dict | None:
        """(Legacy) lookup across the local registry only.

        Kept for backward compatibility with callers that imported
        ``_find_registry_entry`` directly. New code should use
        :meth:`find_registry_entry`.
        """
        return self.find_registry_entry(model_id)

    def get_hardware_info(self) -> dict:
        """Return hardware info for UI display."""
        return get_system_hardware()

    def get_role_definitions(self) -> dict:
        """Return role definitions for UI."""
        return dict(ROLE_DEFINITIONS)

    def get_operation_status(self, model_id: str) -> str:
        """Get current operation status for a model."""
        return self._active_operations.get(model_id, "")

    # ── Roles with provider (used by model_router) ──

    def get_roles_with_providers(self) -> dict[str, dict]:
        """Return ``{role: {model_id, provider}}`` for every assigned role."""
        out: dict[str, dict] = {}
        for role, model_id in self._roles.items():
            out[role] = {
                "model_id": model_id,
                "provider": self.get_provider_for(model_id),
            }
        return out

    # ── Ollama Cloud signin / status ──

    def get_cloud_status(self, force_refresh: bool = False) -> dict:
        """Probe whether the Ollama daemon is signed in for cloud models.

        Strategy: hit the local Ollama HTTP API with a tiny ``generate`` call
        against a known cloud model. If we get a 200 (or even a 404 for
        "model not present") we know the daemon accepted us; the only way
        to fail for "not signed in" is a 401/403 or a body containing the
        words "sign in"/"unauthorized". The result is cached for 5 minutes
        so the UI can poll cheaply.
        """
        # Check cache
        if not force_refresh and self._cloud_status_cache is not None:
            age = time.time() - self._cloud_status_cache.get("checked_at", 0)
            if age < CLOUD_STATUS_TTL:
                return dict(self._cloud_status_cache)

        # Try filesystem cache as a warm start (survives process restarts)
        if not force_refresh and self._cloud_status_cache is None:
            try:
                if os.path.exists(CLOUD_STATUS_CACHE_PATH):
                    with open(CLOUD_STATUS_CACHE_PATH) as f:
                        cached = json.load(f)
                    age = time.time() - cached.get("checked_at", 0)
                    if age < CLOUD_STATUS_TTL:
                        self._cloud_status_cache = cached
                        return dict(cached)
            except Exception:
                pass

        result = {
            "signed_in": False,
            "ollama_reachable": False,
            "checked_at": time.time(),
            "user": "",
            "error": "",
        }

        # First — is the local Ollama daemon even reachable?
        try:
            req = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/version")
            with urllib.request.urlopen(req, timeout=2) as resp:
                resp.read()
            result["ollama_reachable"] = True
        except Exception as exc:
            result["error"] = f"ollama daemon unreachable: {exc}"
            self._cloud_status_cache = result
            return dict(result)

        # Probe a cloud model. We use ``num_predict=1`` to keep the request
        # tiny and fast. Errors that mean "not signed in" come back as 401
        # or with an error body that says so.
        probe_model = ""
        for entry in self._cloud_registry:
            probe_model = entry.get("id", "")
            if probe_model:
                break
        if not probe_model:
            probe_model = "gemma4:31b-cloud"

        try:
            body = json.dumps({
                "model": probe_model,
                "prompt": "ping",
                "stream": False,
                "options": {"num_predict": 1},
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{OLLAMA_BASE_URL}/api/generate",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                resp.read()
            result["signed_in"] = True
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read().decode("utf-8", errors="replace").lower()
            except Exception:
                err_body = ""
            if exc.code in (401, 403) or "sign in" in err_body or "unauthorized" in err_body:
                result["signed_in"] = False
                result["error"] = "ollama not signed in for cloud models"
            elif exc.code == 404:
                # Model unknown to the daemon's local catalog but the API
                # accepted us — treat as reachable but unsigned. Most cloud
                # models 404 until first use; we still need a real signin
                # check, so we look at the body for "sign in".
                if "sign in" in err_body:
                    result["signed_in"] = False
                    result["error"] = "ollama not signed in for cloud models"
                else:
                    # Daemon talks back fine; assume signed in.
                    result["signed_in"] = True
            else:
                result["signed_in"] = False
                result["error"] = f"probe failed: HTTP {exc.code}"
        except Exception as exc:
            result["signed_in"] = False
            result["error"] = f"probe failed: {exc}"

        # Pull the username and confirm signin state from `ollama signin`.
        # It's the only command that reliably reports both:
        #   * "You are already signed in as user 'X'"  → signed in, get user
        #   * "Sign in to ollama.com..."               → not signed in
        # ``ollama whoami`` does not exist in current releases.
        ollama_bin = _find_ollama_cli()
        if ollama_bin:
            try:
                # No `signin --check` flag exists — but when already signed
                # in the command exits in <100ms so this is cheap.
                out = subprocess.run(
                    [ollama_bin, "signin"],
                    capture_output=True, text=True, timeout=2.5,
                )
                combined = ((out.stdout or "") + "\n" + (out.stderr or "")).strip()
                m = re.search(r"signed in as user [\"']?([^\"'\n]+)[\"']?", combined, re.I)
                if m:
                    result["signed_in"] = True
                    result["user"] = m.group(1).strip()
                # If the CLI didn't recognise the user, the output usually
                # contains a URL or "Open the following link…". That is
                # the un-signed-in state.
                elif "open" in combined.lower() and "http" in combined.lower():
                    result["signed_in"] = False
                    result["error"] = "ollama not signed in (CLI emitted signin URL)"
            except subprocess.TimeoutExpired:
                # Long-running signin in progress (browser-prompt mode) —
                # we know it's interactive, leave the probe-based result.
                pass
            except Exception:
                pass

        self._cloud_status_cache = result
        try:
            os.makedirs(os.path.dirname(CLOUD_STATUS_CACHE_PATH), exist_ok=True)
            with open(CLOUD_STATUS_CACHE_PATH, "w") as f:
                json.dump(result, f)
        except Exception:
            pass
        return dict(result)

    def trigger_ollama_signin(self) -> dict:
        """Run ``ollama signin`` and surface what the CLI actually said.

        Three outcomes the caller cares about:
          * ``already_signed_in`` — exits in milliseconds; we report the
            username so the UI can stop pretending the user needs to act.
          * ``browser_opened`` — the CLI printed a URL and is waiting; we
            return that URL so the UI can ``window.open`` it explicitly
            (the systemd user PATH may not include a browser launcher).
          * ``error`` — anything else.
        """
        ollama_bin = _find_ollama_cli()
        if not ollama_bin:
            return {
                "ok": False,
                "error": (
                    "ollama CLI not found. Install Ollama or set "
                    "ANION_OLLAMA_CLI to its absolute path."
                ),
                "manual_url": "https://ollama.com/signin",
            }

        # Inherit a sane PATH so any helper binaries the CLI calls
        # (xdg-open, gnome-open, open) are reachable even when this
        # process started under a stripped systemd PATH.
        env = dict(os.environ)
        extra = "/snap/bin:/usr/local/bin:/usr/bin:/bin"
        env["PATH"] = (env.get("PATH", "") + ":" + extra).strip(":")

        # Bust the status cache regardless of what we find — the UI
        # will repoll once we return.
        self._cloud_status_cache = None
        try:
            if os.path.exists(CLOUD_STATUS_CACHE_PATH):
                os.remove(CLOUD_STATUS_CACHE_PATH)
        except Exception:
            pass

        # Try a short, captured run first so we can inspect the output
        # and detect "already signed in" without leaving a zombie process.
        try:
            quick = subprocess.run(
                [ollama_bin, "signin"],
                capture_output=True, text=True, timeout=3.0, env=env,
            )
            combined = ((quick.stdout or "") + "\n" + (quick.stderr or "")).strip()
            user_match = re.search(
                r"signed in as user [\"']?([^\"'\n]+)[\"']?", combined, re.I,
            )
            url_match = re.search(r"https?://\S+", combined)

            if user_match:
                return {
                    "ok": True,
                    "state": "already_signed_in",
                    "user": user_match.group(1).strip(),
                    "message": f"Already signed in as {user_match.group(1).strip()}.",
                    "binary": ollama_bin,
                }

            if url_match:
                # CLI printed a URL but exited (or was about to). Surface
                # it so the UI can open it; the user can complete the
                # flow there even if the daemon's xdg-open path failed.
                return {
                    "ok": True,
                    "state": "browser_required",
                    "auth_url": url_match.group(0),
                    "message": "Open the URL to finish signing in.",
                    "manual_url": url_match.group(0),
                    "binary": ollama_bin,
                    "raw": combined[:240],
                }

            # No clear marker but the call succeeded → assume signed-in
            # state has been refreshed and let the UI repoll.
            if quick.returncode == 0:
                return {
                    "ok": True,
                    "state": "completed",
                    "message": (combined or "Signin completed.")[:240],
                    "binary": ollama_bin,
                }

            return {
                "ok": False,
                "state": "error",
                "error": (combined or "ollama signin failed")[:240],
                "manual_url": "https://ollama.com/signin",
            }

        except subprocess.TimeoutExpired:
            # CLI is still running — typical of the interactive
            # browser-prompt case. Spawn a detached one so it can
            # complete in the background, and let the UI poll.
            try:
                subprocess.Popen(
                    [ollama_bin, "signin"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                    env=env,
                )
            except Exception:
                pass
            return {
                "ok": True,
                "state": "browser_opened",
                "message": "Ollama is opening the browser. Complete sign-in there.",
                "manual_url": "https://ollama.com/signin",
                "binary": ollama_bin,
            }
        except Exception as exc:
            return {
                "ok": False,
                "state": "error",
                "error": f"failed to run ollama signin: {exc}",
                "manual_url": "https://ollama.com/signin",
            }

    def trigger_ollama_signout(self) -> dict:
        """Run ``ollama signout`` if the CLI is present."""
        ollama_bin = _find_ollama_cli()
        if not ollama_bin:
            return {
                "ok": False,
                "error": (
                    "ollama CLI not found. Install Ollama or set "
                    "ANION_OLLAMA_CLI to its absolute path."
                ),
            }
        try:
            out = subprocess.run(
                [ollama_bin, "signout"],
                capture_output=True, text=True, timeout=8,
            )
            self._cloud_status_cache = None
            try:
                if os.path.exists(CLOUD_STATUS_CACHE_PATH):
                    os.remove(CLOUD_STATUS_CACHE_PATH)
            except Exception:
                pass
            return {
                "ok": out.returncode == 0,
                "message": (out.stdout or "").strip() or "Signed out of Ollama.",
                "error": (out.stderr or "").strip() if out.returncode != 0 else "",
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
