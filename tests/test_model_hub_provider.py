"""Tests for the provider-aware Model Hub additions.

These cover the new behaviour added when the Model Hub gained a
cloud-models segment:

  * Cloud registry loads alongside the local registry.
  * ``infer_provider`` and ``get_provider_for`` resolve correctly.
  * ``get_available_models`` merges cloud entries and tags them with the
    right provider/installed flags.
  * Role assignment to a cloud model surfaces a warning when Ollama is
    not signed in.
  * ``get_roles_with_providers`` exposes provider info for the router.
  * The model router overlays hub roles onto its routing table.

The tests run against fully isolated paths so the user's real
``~/.anion/model_roles.json`` is never touched.
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock

# Make the system package importable when tests are run from repo root.
SYSTEM_DIR = Path(__file__).resolve().parents[1] / "system"
if str(SYSTEM_DIR) not in sys.path:
    sys.path.insert(0, str(SYSTEM_DIR))


def _reload_module_with_paths(roles_path: str, status_path: str, library_path: str):
    """Reload model_hub with patched config paths for isolation."""
    import model_hub  # type: ignore
    importlib.reload(model_hub)
    model_hub.ROLES_PATH = roles_path
    model_hub.CLOUD_STATUS_CACHE_PATH = status_path
    model_hub.LIBRARY_CACHE_PATH = library_path
    return model_hub


class ProviderResolution(unittest.TestCase):
    def test_infer_provider_cloud_suffix(self):
        import model_hub
        self.assertEqual(
            model_hub.infer_provider("gemma4:31b-cloud"),
            model_hub.PROVIDER_OLLAMA_CLOUD,
        )
        self.assertEqual(
            model_hub.infer_provider("qwen3-coder-next:cloud"),
            model_hub.PROVIDER_OLLAMA_CLOUD,
        )

    def test_infer_provider_local_default(self):
        import model_hub
        self.assertEqual(
            model_hub.infer_provider("llama3.2:3b"),
            model_hub.PROVIDER_LOCAL,
        )
        self.assertEqual(
            model_hub.infer_provider("nomic-embed-text:latest"),
            model_hub.PROVIDER_LOCAL,
        )


class CloudRegistryShape(unittest.TestCase):
    def setUp(self):
        import model_hub
        self.hub = model_hub.ModelHub()

    def test_cloud_registry_is_nonempty(self):
        cloud = self.hub.get_cloud_registry()
        self.assertGreater(len(cloud), 0, "cloud registry should ship populated")

    def test_every_cloud_entry_has_provider_and_id(self):
        for entry in self.hub.get_cloud_registry():
            self.assertEqual(entry.get("provider"), "ollama_cloud", entry.get("id"))
            self.assertTrue(entry.get("id"), "cloud entry missing id")
            self.assertIn("display_name", entry)
            self.assertEqual(entry.get("category"), "cloud")

    def test_combined_registry_includes_both(self):
        local = self.hub.get_registry()
        cloud = self.hub.get_cloud_registry()
        combined = self.hub.get_combined_registry()
        self.assertEqual(len(combined), len(local) + len(cloud))


class FindAndProvider(unittest.TestCase):
    def setUp(self):
        import model_hub
        self.hub = model_hub.ModelHub()

    def test_find_returns_local_entry(self):
        e = self.hub.find_registry_entry("llama3.2:3b")
        self.assertIsNotNone(e)
        self.assertEqual(e["provider"], "local_ollama")

    def test_find_returns_cloud_entry(self):
        e = self.hub.find_registry_entry("gemma4:31b-cloud")
        self.assertIsNotNone(e)
        self.assertEqual(e["provider"], "ollama_cloud")

    def test_get_provider_for_unknown_falls_back(self):
        self.assertEqual(self.hub.get_provider_for("totally-unknown:42b"), "local_ollama")
        self.assertEqual(self.hub.get_provider_for("totally-unknown:42b-cloud"), "ollama_cloud")


class AvailableModelsMerge(unittest.TestCase):
    """``get_available_models`` should expose cloud entries with the right flags."""

    def setUp(self):
        import model_hub
        self.hub = model_hub.ModelHub()

    def test_cloud_entries_marked_when_signed_in(self):
        # Pretend signed in. We patch the cache directly so no probe runs.
        self.hub._cloud_status_cache = {
            "signed_in": True, "ollama_reachable": True,
            "checked_at": 99999999999, "user": "test",
        }
        with mock.patch.object(self.hub, "fetch_installed_models", return_value=[]):
            models = self.hub.get_available_models()
        cloud = [m for m in models if m.get("provider") == "ollama_cloud"]
        self.assertGreater(len(cloud), 0)
        for m in cloud:
            # Cloud models never live on disk → installed must stay False.
            self.assertFalse(m["installed"], f"cloud {m['id']} must not report installed=True")
            # But they should be 'available' to use right now.
            self.assertTrue(m.get("available"), f"cloud {m['id']} should be available when signed in")
            self.assertFalse(m.get("requires_signin"))

    def test_cloud_entries_require_signin_when_signed_out(self):
        self.hub._cloud_status_cache = {
            "signed_in": False, "ollama_reachable": True,
            "checked_at": 99999999999, "user": "",
        }
        with mock.patch.object(self.hub, "fetch_installed_models", return_value=[]):
            models = self.hub.get_available_models()
        cloud = [m for m in models if m.get("provider") == "ollama_cloud"]
        self.assertGreater(len(cloud), 0)
        for m in cloud:
            self.assertFalse(m["installed"])
            self.assertFalse(m.get("available"))
            self.assertTrue(m.get("requires_signin"))

    def test_local_entries_keep_provider_field(self):
        self.hub._cloud_status_cache = {
            "signed_in": False, "ollama_reachable": True,
            "checked_at": 99999999999, "user": "",
        }
        with mock.patch.object(self.hub, "fetch_installed_models", return_value=[]):
            models = self.hub.get_available_models()
        locals_ = [m for m in models if m.get("provider") == "local_ollama"]
        self.assertGreater(len(locals_), 0)


class RoleAssignmentWithProvider(unittest.TestCase):
    """Role assignment + provider-warning behaviour."""

    def setUp(self):
        # Re-import the module with isolated paths so we don't trash the
        # user's real model_roles.json.
        tmpdir = Path(self.id().replace(".", "_") + ".tmp")
        tmpdir.mkdir(exist_ok=True)
        self.tmpdir = tmpdir
        self.hub_module = _reload_module_with_paths(
            roles_path=str(tmpdir / "roles.json"),
            status_path=str(tmpdir / "cloud_status.json"),
            library_path=str(tmpdir / "library.json"),
        )
        self.hub = self.hub_module.ModelHub()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_assign_local_role_sets_provider(self):
        import time
        self.hub._cloud_status_cache = {"signed_in": True, "ollama_reachable": True, "checked_at": time.time()}
        r = self.hub.assign_role("primary_assistant", "llama3.2:3b")
        self.assertTrue(r["ok"])
        self.assertEqual(r["provider"], "local_ollama")
        roles = self.hub.get_roles_with_providers()
        self.assertEqual(roles["primary_assistant"]["model_id"], "llama3.2:3b")
        self.assertEqual(roles["primary_assistant"]["provider"], "local_ollama")

    def test_assign_cloud_role_signed_out_warns(self):
        import time
        self.hub._cloud_status_cache = {"signed_in": False, "ollama_reachable": True, "checked_at": time.time()}
        r = self.hub.assign_role("primary_assistant", "gemma4:31b-cloud")
        self.assertTrue(r["ok"])
        self.assertEqual(r["provider"], "ollama_cloud")
        self.assertIn("not signed in", (r.get("warning") or "").lower())

    def test_assign_cloud_role_signed_in_no_signin_warning(self):
        import time
        self.hub._cloud_status_cache = {"signed_in": True, "ollama_reachable": True, "checked_at": time.time()}
        r = self.hub.assign_role("primary_assistant", "gemma4:31b-cloud")
        self.assertTrue(r["ok"])
        self.assertEqual(r["provider"], "ollama_cloud")
        self.assertNotIn("not signed in", (r.get("warning") or "").lower())

    def test_assign_unknown_role_fails(self):
        r = self.hub.assign_role("does_not_exist", "llama3.2:3b")
        self.assertFalse(r["ok"])

    def test_clear_role_removes_assignment(self):
        import time
        self.hub._cloud_status_cache = {"signed_in": True, "ollama_reachable": True, "checked_at": time.time()}
        self.hub.assign_role("coding", "qwen2.5-coder:3b")
        self.hub.clear_role("coding")
        self.assertNotIn("coding", self.hub.get_roles())


class ModelRouterReadsHub(unittest.TestCase):
    """The model router should overlay hub role assignments onto its table."""

    def setUp(self):
        tmpdir = Path(self.id().replace(".", "_") + ".tmp")
        tmpdir.mkdir(exist_ok=True)
        self.tmpdir = tmpdir
        self.hub_module = _reload_module_with_paths(
            roles_path=str(tmpdir / "roles.json"),
            status_path=str(tmpdir / "cloud_status.json"),
            library_path=str(tmpdir / "library.json"),
        )
        self.hub = self.hub_module.ModelHub()
        # Pretend signed in so cloud assignment doesn't warn.
        import time
        self.hub._cloud_status_cache = {"signed_in": True, "ollama_reachable": True, "checked_at": time.time()}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_router_picks_up_local_primary_assignment(self):
        self.hub.assign_role("primary_assistant", "llama3.2:3b")
        self.hub.assign_role("coding", "qwen2.5-coder:3b")

        from assistant.model_router import ModelRouter
        router = ModelRouter()  # __init__ calls refresh_from_model_hub()

        self.assertEqual(router.routing["live_assistant_primary"], "llama3.2:3b")
        self.assertEqual(router.routing["live_assistant_provider"], "local_ollama")
        self.assertEqual(router.routing["coding_local"], "qwen2.5-coder:3b")
        self.assertTrue(router._hub_roles_loaded)

    def test_router_picks_up_cloud_primary_assignment(self):
        self.hub.assign_role("primary_assistant", "gemma4:31b-cloud")

        from assistant.model_router import ModelRouter
        router = ModelRouter()
        self.assertEqual(router.routing["live_assistant_primary"], "gemma4:31b-cloud")
        self.assertEqual(router.routing["live_assistant_provider"], "ollama_cloud")

    def test_route_falls_back_to_local_when_primary_is_local(self):
        from assistant.model_router import ModelRouter, ProviderClass
        self.hub.assign_role("primary_assistant", "llama3.2:3b")
        router = ModelRouter()
        # 'conversation' would normally route to OLLAMA_CLOUD.
        route = router.route("conversation", cloud_allowed=True)
        self.assertEqual(route.provider, ProviderClass.LOCAL_OLLAMA)
        self.assertEqual(route.model, "llama3.2:3b")


class CloudFetcherParser(unittest.TestCase):
    """Pure-function tests for the cloud-search HTML parser."""

    def _fixture(self) -> str:
        return """
        <a href="/library/gemma4">
          <span x-test-search-response-title>gemma4</span>
          <p class="max-w-lg break-words text-md">Frontier multimodal model.</p>
          <span x-test-capability>vision</span>
          <span x-test-capability>tools</span>
          <span x-test-capability>thinking</span>
          <span class="bg-cyan-50">cloud</span>
          <span>e2b</span>
          <span>e4b</span>
          <span>26b</span>
          <span>31b</span>
        </a>
        <a href="/library/qwen3-coder-next">
          <p class="max-w-lg break-words text-md">Coding-focused Qwen 3.</p>
          <span x-test-capability>tools</span>
          <span class="bg-cyan-50">cloud</span>
        </a>
        """

    def _patched_tags(self, name: str):
        # Return only real cloud-marked tags, mirroring the live data.
        mapping = {
            "gemma4": ["31b-cloud"],
            "qwen3-coder-next": ["cloud"],
        }
        return mapping.get(name, [])

    def test_parser_uses_real_cloud_tags(self):
        import model_hub
        with mock.patch.object(
            model_hub.OllamaCloudFetcher, "_cloud_tags_for",
            side_effect=self._patched_tags,
        ):
            entries = model_hub.OllamaCloudFetcher._parse_search_html(self._fixture())
        ids = [e["id"] for e in entries]
        self.assertEqual(set(ids), {"gemma4:31b-cloud", "qwen3-coder-next:cloud"})
        # No fabricated size variants.
        self.assertNotIn("gemma4:e4b-cloud", ids)
        self.assertNotIn("gemma4:e2b-cloud", ids)

    def test_parser_keeps_capabilities(self):
        import model_hub
        with mock.patch.object(
            model_hub.OllamaCloudFetcher, "_cloud_tags_for",
            side_effect=self._patched_tags,
        ):
            entries = model_hub.OllamaCloudFetcher._parse_search_html(self._fixture())
        gemma = next(e for e in entries if e["id"] == "gemma4:31b-cloud")
        for cap in ("vision", "tools", "thinking"):
            self.assertIn(cap, gemma["purpose_tags"])
        coder = next(e for e in entries if e["id"] == "qwen3-coder-next:cloud")
        self.assertIn("code", coder["purpose_tags"])  # inferred from name

    def test_parser_marks_provider_and_source(self):
        import model_hub
        with mock.patch.object(
            model_hub.OllamaCloudFetcher, "_cloud_tags_for",
            side_effect=self._patched_tags,
        ):
            entries = model_hub.OllamaCloudFetcher._parse_search_html(self._fixture())
        for e in entries:
            self.assertEqual(e["provider"], "ollama_cloud")
            self.assertEqual(e["source"], "ollama_cloud_search")
            self.assertEqual(e["category"], "cloud")


class CloudFetcherOfflineFallback(unittest.TestCase):
    """When the network is dead the static seed must still surface."""

    def setUp(self):
        tmpdir = Path(self.id().replace(".", "_") + ".tmp")
        tmpdir.mkdir(exist_ok=True)
        self.tmpdir = tmpdir
        self.hub_module = _reload_module_with_paths(
            roles_path=str(tmpdir / "roles.json"),
            status_path=str(tmpdir / "cloud_status.json"),
            library_path=str(tmpdir / "library.json"),
        )
        # Re-point the cloud cache too.
        self.hub_module.CLOUD_CACHE_PATH = str(tmpdir / "cloud.json")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_static_seed_survives_when_fetch_blows_up(self):
        with mock.patch.object(
            self.hub_module.OllamaCloudFetcher,
            "fetch_cloud_search",
            side_effect=RuntimeError("network down"),
        ):
            hub = self.hub_module.ModelHub()
            cloud = hub.get_cloud_registry()
        self.assertGreater(len(cloud), 0, "static seed must back the cloud list when offline")
        # Every entry should still have a provider.
        for e in cloud:
            self.assertEqual(e["provider"], "ollama_cloud")

    def test_refresh_cloud_reports_error_gracefully(self):
        with mock.patch.object(
            self.hub_module.OllamaCloudFetcher,
            "fetch_cloud_search",
            side_effect=RuntimeError("offline"),
        ):
            hub = self.hub_module.ModelHub()
            r = hub.refresh_cloud(force=True)
        self.assertFalse(r["ok"])
        self.assertIn("offline", r.get("error", ""))


if __name__ == "__main__":
    unittest.main()
