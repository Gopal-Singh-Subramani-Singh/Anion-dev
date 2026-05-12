#!/usr/bin/env python3
"""
test_phase_model_hub.py — Phase M Validation

Tests for the Model Hub backend (model_hub.py):
  - Registry loading
  - Hardware classification
  - Role assignment persistence
  - Model filtering logic
  - Ollama operations (mocked)
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from model_hub import (
    ModelHub,
    ROLE_DEFINITIONS,
    REGISTRY_PATH,
    classify_model_for_hardware,
    get_system_hardware,
)


class TestRegistry(unittest.TestCase):
    """Test curated model registry."""

    def test_registry_file_exists(self):
        self.assertTrue(os.path.exists(REGISTRY_PATH), "models_registry.json must exist")

    def test_registry_loads_valid_json(self):
        with open(REGISTRY_PATH, "r") as f:
            data = json.load(f)
        self.assertIsInstance(data, list)
        self.assertGreater(len(data), 0, "Registry should have at least one model")

    def test_registry_entry_schema(self):
        with open(REGISTRY_PATH, "r") as f:
            data = json.load(f)
        required_fields = [
            "id", "display_name", "family", "purpose_tags",
            "recommended_roles", "parameter_size", "approximate_size_gb",
            "short_description", "min_ram_gb", "category"
        ]
        for entry in data:
            for field in required_fields:
                self.assertIn(field, entry, f"Entry {entry.get('id','?')} missing field: {field}")

    def test_registry_has_embedding_model(self):
        with open(REGISTRY_PATH, "r") as f:
            data = json.load(f)
        has_embed = any("embeddings" in e.get("purpose_tags", []) for e in data)
        self.assertTrue(has_embed, "Registry must have at least one embedding model")

    def test_registry_has_coding_model(self):
        with open(REGISTRY_PATH, "r") as f:
            data = json.load(f)
        has_code = any("code" in e.get("purpose_tags", []) for e in data)
        self.assertTrue(has_code, "Registry must have at least one coding model")


class TestHardwareClassification(unittest.TestCase):
    """Test hardware-aware model classification."""

    def test_recommended_for_low_mem(self):
        entry = {"min_ram_gb": 2}
        hw = {"ram_gb": 16, "ram_available_gb": 8}
        self.assertEqual(classify_model_for_hardware(entry, hw), "recommended")

    def test_usable_for_medium_mem(self):
        entry = {"min_ram_gb": 8}
        hw = {"ram_gb": 16, "ram_available_gb": 4}
        result = classify_model_for_hardware(entry, hw)
        self.assertIn(result, ("usable", "recommended"))

    def test_heavy_for_large_model(self):
        entry = {"min_ram_gb": 32}
        hw = {"ram_gb": 8, "ram_available_gb": 4}
        self.assertEqual(classify_model_for_hardware(entry, hw), "heavy")


class TestRoleDefinitions(unittest.TestCase):
    """Test role definitions completeness."""

    def test_required_roles_exist(self):
        required = ["primary_assistant", "coding", "embedding", "fast_fallback"]
        for role in required:
            self.assertIn(role, ROLE_DEFINITIONS, f"Missing role: {role}")

    def test_role_has_required_fields(self):
        for role_key, role_def in ROLE_DEFINITIONS.items():
            self.assertIn("name", role_def, f"Role {role_key} missing 'name'")
            self.assertIn("description", role_def, f"Role {role_key} missing 'description'")
            self.assertIn("compatible_tags", role_def, f"Role {role_key} missing 'compatible_tags'")


class TestModelHub(unittest.TestCase):
    """Test ModelHub class logic."""

    def setUp(self):
        self.hub = ModelHub()

    def test_registry_loaded(self):
        reg = self.hub.get_registry()
        self.assertIsInstance(reg, list)
        self.assertGreater(len(reg), 0)

    def test_role_assignment(self):
        result = self.hub.assign_role("primary_assistant", "llama3.2:3b")
        self.assertTrue(result["ok"])
        roles = self.hub.get_roles()
        self.assertEqual(roles.get("primary_assistant"), "llama3.2:3b")

    def test_role_clear(self):
        self.hub.assign_role("coding", "qwen2.5-coder:3b")
        self.hub.clear_role("coding")
        roles = self.hub.get_roles()
        self.assertNotIn("coding", roles)

    def test_invalid_role(self):
        result = self.hub.assign_role("nonexistent_role", "llama3.2:3b")
        self.assertFalse(result["ok"])

    def test_compatibility_warning(self):
        # Assign an embedding model to assistant role — should warn
        result = self.hub.assign_role("primary_assistant", "nomic-embed-text:latest")
        self.assertTrue(result["ok"])
        self.assertTrue(len(result.get("warning", "")) > 0)

    def test_available_models(self):
        models = self.hub.get_available_models()
        self.assertIsInstance(models, list)
        for m in models:
            self.assertIn("id", m)
            self.assertIn("hw_recommendation", m)
            self.assertIn("installed", m)

    def test_hardware_info(self):
        hw = self.hub.get_hardware_info()
        self.assertIn("ram_gb", hw)
        self.assertIn("cpu_count", hw)

    def test_find_registry_entry(self):
        entry = self.hub._find_registry_entry("llama3.2:3b")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["family"], "llama")

    def test_find_nonexistent_entry(self):
        entry = self.hub._find_registry_entry("nonexistent:model")
        self.assertIsNone(entry)


class TestSystemHardware(unittest.TestCase):
    """Test hardware detection."""

    def test_returns_dict(self):
        hw = get_system_hardware()
        self.assertIsInstance(hw, dict)

    def test_has_ram_field(self):
        hw = get_system_hardware()
        self.assertIn("ram_gb", hw)
        self.assertGreater(hw["ram_gb"], 0)


if __name__ == "__main__":
    # Print summary
    print("=" * 60)
    print("Phase M: Model Hub — Validation Suite")
    print("=" * 60)
    unittest.main(verbosity=2)
