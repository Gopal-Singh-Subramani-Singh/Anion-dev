"""Regression tests for ModelHub._load_roles tolerating bad on-disk shapes.

Bug: a maintenance script wrote `~/.anion/model_roles.json` entries in
the form ``{role: {"model_id": "X", "provider": "Y"}}`` (the shape only
``get_roles_with_providers`` should return). The raw `_load_roles`
accepted whatever was there, then `get_roles()` returned dicts to the
UI's Roles tab — which expects strings — and to the model_router's
hub-roles overlay (which calls ``model_id.lower()``). Both crashed.

Fix: `_load_roles` normalizes any dict entries back to plain `model_id`
strings and persists the canonical form.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = ROOT / "system"
if str(SYSTEM) not in sys.path:
    sys.path.insert(0, str(SYSTEM))


@pytest.fixture
def isolated_roles(tmp_path, monkeypatch):
    """Point ROLES_PATH at a tmp file so we don't touch the real one."""
    import model_hub
    fake = tmp_path / "model_roles.json"
    monkeypatch.setattr(model_hub, "ROLES_PATH", str(fake))
    return fake


def _read(path: Path):
    return json.loads(path.read_text())


def test_load_roles_with_string_values_passes_through(isolated_roles):
    isolated_roles.write_text(json.dumps({
        "primary_assistant": "llama3.2:3b",
        "coding": "qwen2.5-coder:3b",
    }))
    from model_hub import ModelHub
    hub = ModelHub()
    roles = hub.get_roles()
    assert roles["primary_assistant"] == "llama3.2:3b"
    assert roles["coding"] == "qwen2.5-coder:3b"
    assert all(isinstance(v, str) for v in roles.values())


def test_load_roles_normalizes_dict_entries(isolated_roles):
    """Dict-shaped entries (legacy shape from get_roles_with_providers) get
    flattened back to plain string `model_id`."""
    isolated_roles.write_text(json.dumps({
        "primary_assistant": {"model_id": "llama3.2:3b", "provider": "local_ollama"},
        "fast_fallback": {"model_id": "phi3:mini", "provider": "local_ollama"},
        "coding": "qwen2.5-coder:3b",
    }))
    from model_hub import ModelHub
    hub = ModelHub()
    roles = hub.get_roles()
    assert roles == {
        "primary_assistant": "llama3.2:3b",
        "fast_fallback": "phi3:mini",
        "coding": "qwen2.5-coder:3b",
    }
    # The file should have been rewritten in canonical form.
    on_disk = _read(isolated_roles)
    assert on_disk == roles


def test_load_roles_drops_malformed_entries(isolated_roles):
    """Entries with no model_id or non-string/dict values are dropped silently."""
    isolated_roles.write_text(json.dumps({
        "primary_assistant": "llama3.2:3b",
        "broken_dict": {"provider": "x"},      # no model_id
        "wrong_type": [1, 2, 3],               # list — invalid
        "empty_dict": {},                       # empty
        "ok": "phi3:mini",
    }))
    from model_hub import ModelHub
    hub = ModelHub()
    roles = hub.get_roles()
    assert "primary_assistant" in roles
    assert "ok" in roles
    assert "broken_dict" not in roles
    assert "wrong_type" not in roles
    assert "empty_dict" not in roles
    # Persist normalized form.
    on_disk = _read(isolated_roles)
    assert on_disk == {"primary_assistant": "llama3.2:3b", "ok": "phi3:mini"}


def test_load_roles_handles_corrupt_file(isolated_roles):
    """A non-JSON / non-dict roles file should not crash; just empty."""
    isolated_roles.write_text("this is not json")
    from model_hub import ModelHub
    hub = ModelHub()
    assert hub.get_roles() == {}


def test_load_roles_handles_top_level_array(isolated_roles):
    """If someone wrote a list at the top level, treat as empty."""
    isolated_roles.write_text("[1, 2, 3]")
    from model_hub import ModelHub
    hub = ModelHub()
    assert hub.get_roles() == {}


def test_load_roles_handles_missing_file(isolated_roles):
    # File doesn't exist yet
    assert not isolated_roles.exists()
    from model_hub import ModelHub
    hub = ModelHub()
    assert hub.get_roles() == {}


def test_get_roles_with_providers_after_dict_normalization(isolated_roles):
    """The new-shape getter should still produce the right output even
    after we normalized a previously dict-shaped file."""
    isolated_roles.write_text(json.dumps({
        "primary_assistant": {"model_id": "llama3.2:3b", "provider": "local_ollama"},
    }))
    from model_hub import ModelHub
    hub = ModelHub()
    pairs = hub.get_roles_with_providers()
    assert "primary_assistant" in pairs
    # Provider may be re-derived from get_provider_for(model_id), so we
    # only assert model_id round-trips correctly.
    assert pairs["primary_assistant"]["model_id"] == "llama3.2:3b"
    assert "provider" in pairs["primary_assistant"]
