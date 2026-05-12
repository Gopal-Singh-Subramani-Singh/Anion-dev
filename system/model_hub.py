#!/usr/bin/env python3
"""
model_hub.py — Anion Model Hub Backend (Phase M)

Local model control center for Anion:
  - Curated model registry with metadata
  - Hardware-aware recommendations  
  - Role assignment persistence
  - Ollama install/delete/test operations
  - Installed model tracking

All local-only. No cloud dependencies. No user accounts.
"""

import json
import os
import re
import threading
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional

# ═══════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════

OLLAMA_BASE_URL = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")
REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models_registry.json")
ROLES_PATH = os.path.expanduser("~/.anion/model_roles.json")
LIBRARY_CACHE_PATH = os.path.expanduser("~/.anion/ollama_library_cache.json")
LIBRARY_CACHE_TTL = 86400  # 24 hours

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

def get_system_hardware() -> Dict[str, Any]:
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
            with open("/proc/meminfo", "r") as f:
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
    def fetch_library(force: bool = False) -> List[dict]:
        """Fetch model list from Ollama library. Uses 24h cache."""
        # Check cache first
        if not force and os.path.exists(LIBRARY_CACHE_PATH):
            try:
                with open(LIBRARY_CACHE_PATH, "r") as f:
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
                    with open(LIBRARY_CACHE_PATH, "r") as f:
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
    def _fetch_tags(model_name: str) -> List[dict]:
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
    def to_registry_entries(library_models: List[dict], hw: dict) -> List[dict]:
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


def _guess_purpose_tags(name: str, desc: str) -> List[str]:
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
# Model Hub Engine  
# ═══════════════════════════════════════════════════════════════

class ModelHub:
    """Core Model Hub logic: registry, roles, Ollama operations."""

    def __init__(self, on_progress=None, on_action_done=None):
        self._registry: List[dict] = []
        self._library_models: List[dict] = []  # from Ollama library
        self._installed: List[dict] = []
        self._roles: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._on_progress = on_progress
        self._on_action_done = on_action_done
        self._active_operations: Dict[str, str] = {}  # model_id -> status
        self._load_registry()
        self._load_roles()
        self._load_library_cache()

    # ── Registry ──

    def _load_registry(self):
        """Load curated model registry from JSON."""
        try:
            if os.path.exists(REGISTRY_PATH):
                with open(REGISTRY_PATH, "r") as f:
                    self._registry = json.load(f)
        except Exception as e:
            print(f"[ModelHub] Registry load error: {e}")
            self._registry = []

    def get_registry(self) -> List[dict]:
        """Return the curated model registry."""
        return list(self._registry)

    def _load_library_cache(self):
        """Load cached Ollama library models (non-blocking)."""
        try:
            if os.path.exists(LIBRARY_CACHE_PATH):
                with open(LIBRARY_CACHE_PATH, "r") as f:
                    cache = json.load(f)
                self._library_models = cache.get("models", [])
        except Exception:
            self._library_models = []

    def refresh_library(self, force: bool = False) -> int:
        """Fetch/refresh the Ollama library. Returns count of discovered models."""
        try:
            self._library_models = OllamaLibraryFetcher.fetch_library(force=force)
            return len(self._library_models)
        except Exception as e:
            print(f"[ModelHub] Library refresh error: {e}")
            return 0

    def get_library_age_hours(self) -> float:
        """How old is the cached library data (in hours)."""
        try:
            if os.path.exists(LIBRARY_CACHE_PATH):
                with open(LIBRARY_CACHE_PATH, "r") as f:
                    cache = json.load(f)
                age_s = time.time() - cache.get("fetched_at", 0)
                return round(age_s / 3600, 1)
        except Exception:
            pass
        return -1  # never fetched

    # ── Roles ──

    def _load_roles(self):
        """Load role assignments from disk."""
        try:
            if os.path.exists(ROLES_PATH):
                with open(ROLES_PATH, "r") as f:
                    self._roles = json.load(f)
        except Exception:
            self._roles = {}

    def _save_roles(self):
        """Persist role assignments to disk."""
        try:
            os.makedirs(os.path.dirname(ROLES_PATH), exist_ok=True)
            with open(ROLES_PATH, "w") as f:
                json.dump(self._roles, f, indent=2)
        except Exception as e:
            print(f"[ModelHub] Role save error: {e}")

    def get_roles(self) -> Dict[str, str]:
        """Return current role -> model_id mapping."""
        return dict(self._roles)

    def assign_role(self, role: str, model_id: str) -> dict:
        """Assign a model to a role. Returns status dict."""
        if role not in ROLE_DEFINITIONS:
            return {"ok": False, "error": f"Unknown role: {role}"}

        # Compatibility warning
        warning = ""
        entry = self._find_registry_entry(model_id)
        if entry:
            role_def = ROLE_DEFINITIONS[role]
            tags = set(entry.get("purpose_tags", []))
            compat = set(role_def.get("compatible_tags", []))
            if not tags.intersection(compat):
                warning = f"'{entry.get('display_name', model_id)}' may not be ideal for {role_def['name']}. It's designed for: {', '.join(tags)}"

        self._roles[role] = model_id
        self._save_roles()
        return {"ok": True, "warning": warning}

    def clear_role(self, role: str) -> dict:
        """Clear a role assignment."""
        self._roles.pop(role, None)
        self._save_roles()
        return {"ok": True}

    def restore_defaults(self) -> dict:
        """Restore recommended default role assignments."""
        installed_ids = {m.get("name", "") for m in self._installed}
        defaults = {}
        for role_key, role_def in ROLE_DEFINITIONS.items():
            compat_tags = set(role_def.get("compatible_tags", []))
            for entry in self._registry:
                eid = entry.get("id", "")
                if eid in installed_ids and role_key in entry.get("recommended_roles", []):
                    defaults[role_key] = eid
                    break
        self._roles = defaults
        self._save_roles()
        return {"ok": True, "roles": defaults}

    def get_roles_with_models_assigned(self, role: str) -> List[str]:
        """Get list of roles that use a specific model."""
        return [r for r, m in self._roles.items() if m == role]

    # ── Installed Models ──

    def fetch_installed_models(self) -> List[dict]:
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

    def get_available_models(self) -> List[dict]:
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
                "hw_recommendation": hw_class,
                "assigned_roles": assigned_roles,
                "installed_size_bytes": installed_sizes.get(eid, 0),
                "is_active": len(assigned_roles) > 0,
                "operation_status": self._active_operations.get(eid, ""),
                "official": True
            }
            result.append(model)

        # 2. Add any other models found in Ollama that aren't in the registry
        for name in installed_names:
            if name in handled_ids:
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
                "official": False
            }
            result.append(generic_entry)

        # 3. Merge Ollama library models (cached, not in registry or local)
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

    def _find_registry_entry(self, model_id: str) -> Optional[dict]:
        """Find a registry entry by model ID."""
        for entry in self._registry:
            if entry.get("id") == model_id:
                return entry
        return None

    def get_hardware_info(self) -> dict:
        """Return hardware info for UI display."""
        return get_system_hardware()

    def get_role_definitions(self) -> dict:
        """Return role definitions for UI."""
        return dict(ROLE_DEFINITIONS)

    def get_operation_status(self, model_id: str) -> str:
        """Get current operation status for a model."""
        return self._active_operations.get(model_id, "")
