"""Stage A gate A05: refresh route / UI filters match HordeWorkerDiscovery.

Offline fixture tests only. No live Horde calls, no generation, stdlib-only.
"""
from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import horde_api as api  # noqa: E402
import nodes  # noqa: E402

# Distinct capability / trust / name / pixel combinations so each discovery filter changes the result.
WORKER_FIXTURE = [
    {"id": "w1", "name": "fast-4090", "type": "image", "online": True, "maintenance_mode": False, "trusted": True,
     "flagged": False, "nsfw": True, "models": ["Anima-Turbo-v1.1", "SDXL 1.0"], "threads": 4,
     "performance": "1.5 megapixelsteps per second", "uptime": 3493434, "requests_fulfilled": 783390,
     "kudos_rewards": 66357546, "max_pixels": 2097152, "img2img": True, "painting": True, "post-processing": True,
     "lora": True, "controlnet": True, "bridge_agent": "reGen:18"},
    {"id": "w2", "name": "slow-1060", "type": "image", "online": True, "maintenance_mode": False, "trusted": False,
     "flagged": False, "nsfw": False, "models": ["stable_diffusion"], "threads": 1,
     "performance": "0.2 megapixelsteps per second", "uptime": 100, "requests_fulfilled": 5, "kudos_rewards": 10,
     "max_pixels": 1048576, "img2img": True, "painting": False, "post-processing": False, "lora": False,
     "controlnet": False, "bridge_agent": "reGen:10"},
    {"id": "w3", "name": "rev-sd15-cn", "type": "image", "online": True, "maintenance_mode": False, "trusted": True,
     "flagged": False, "nsfw": False, "models": ["Rev Animated"], "threads": 2,
     "performance": "0.8 megapixelsteps per second", "uptime": 5000, "requests_fulfilled": 200, "kudos_rewards": 900,
     "max_pixels": 1048576, "img2img": True, "painting": True, "post-processing": True, "lora": True,
     "controlnet": True, "bridge_agent": "reGen:16"},
    {"id": "w4", "name": "pp-untrusted", "type": "image", "online": True, "maintenance_mode": False, "trusted": False,
     "flagged": False, "nsfw": False, "models": ["Deliberate", "Rev Animated"], "threads": 1,
     "performance": "0.4 megapixelsteps per second", "uptime": 800, "requests_fulfilled": 40, "kudos_rewards": 80,
     "max_pixels": 1572864, "img2img": True, "painting": False, "post-processing": True, "lora": True,
     "controlnet": False, "bridge_agent": "reGen:12"},
    {"id": "w5", "name": "hires-box", "type": "image", "online": True, "maintenance_mode": False, "trusted": True,
     "flagged": False, "nsfw": False, "models": ["SDXL 1.0"], "threads": 3,
     "performance": "1.1 megapixelsteps per second", "uptime": 9000, "requests_fulfilled": 300, "kudos_rewards": 1200,
     "max_pixels": 4194304, "img2img": False, "painting": False, "post-processing": False, "lora": False,
     "controlnet": False, "bridge_agent": "reGen:17"},
    {"id": "maint", "name": "maint", "type": "image", "online": True, "maintenance_mode": True, "trusted": True,
     "models": ["Rev Animated"], "performance": "9 megapixelsteps per second", "max_pixels": 4194304,
     "img2img": True, "painting": True, "lora": True, "controlnet": True, "post-processing": True},
    {"id": "offline", "name": "offline", "type": "image", "online": False, "models": ["Rev Animated"],
     "performance": "9 megapixelsteps per second", "max_pixels": 4194304, "controlnet": True},
]


class FakeHorde:
    def __init__(self, workers=None):
        self.calls = []
        self.workers = list(workers if workers is not None else WORKER_FIXTURE)

    def __call__(self, method, url, headers, body, timeout):
        path = url.split("/api", 1)[1] if "/api" in url else url
        self.calls.append((method, path, dict(headers), json.loads(body) if body else None))
        if path.startswith("/v2/workers"):
            return 200, {}, json.dumps(self.workers).encode()
        return 404, {}, json.dumps({"message": "nope"}).encode()


def _client(fake):
    return api.HordeClient(api_key="k", client_agent="t:1:c", transport=fake, sleep=lambda s: None)


def _cfg(fake):
    return {"api_key": "k", "client_agent": "t:1:c", "base_url": api.DEFAULT_BASE_URL, "timeout": 5, "transport": fake}


# Node kwargs -> refresh-route query, using the same names web/horde_refresh.js sends.
_BOOL_QUERY = (
    ("require_img2img", "img2img"),
    ("require_inpainting", "inpainting"),
    ("require_lora", "lora"),
    ("require_controlnet", "controlnet"),
    ("require_post_processing", "require_post_processing"),
    ("trusted_only", "trusted_only"),
)


def query_from_node_filters(filters):
    q = {}
    for widget, param in _BOOL_QUERY:
        if filters.get(widget):
            q[param] = "true"
    for key in ("model_contains", "name_contains"):
        val = str(filters.get(key, "")).strip()
        if val:
            q[key] = val
    min_px = int(filters.get("min_max_pixels", 0) or 0)
    if min_px > 0:
        q["min_max_pixels"] = str(min_px)
    q["sort"] = str(filters.get("sort_by", "performance"))
    q["limit"] = str(filters.get("limit", nodes.DISCOVERY_LIMIT_DEFAULT))
    return q


FILTER_CASES = [
    {},
    {"require_img2img": True},
    {"require_inpainting": True},
    {"require_lora": True},
    {"require_controlnet": True},
    {"require_post_processing": True},
    {"trusted_only": True},
    {"model_contains": "sdxl"},
    {"model_contains": "Rev Animated"},
    {"name_contains": "4090"},
    {"name_contains": "REV"},
    {"min_max_pixels": 1572864},
    {"min_max_pixels": 2097152},
    {"require_post_processing": True, "trusted_only": True},
    {"require_controlnet": True, "model_contains": "Rev Animated"},
    {"require_lora": True, "name_contains": "rev", "min_max_pixels": 1048576},
    {"trusted_only": True, "require_post_processing": True, "min_max_pixels": 2000000},
    {"require_img2img": True, "require_inpainting": True, "require_lora": True, "require_controlnet": True,
     "require_post_processing": True, "trusted_only": True, "model_contains": "Rev", "name_contains": "sd15",
     "min_max_pixels": 1048576, "sort_by": "name", "limit": 5},
    {"sort_by": "kudos_rewards", "limit": 3},
    {"sort_by": "name", "limit": 2},
    {"sort_by": "max_pixels", "limit": 4},
    {"sort_by": "threads"},
    {"limit": 1},
    {"limit": 25},
]


class TestA05RefreshFilterParity(unittest.TestCase):
    def setUp(self):
        self.fake = FakeHorde()
        self.client = _client(self.fake)
        self.cfg = _cfg(self.fake)

    def _node_ids(self, **filters):
        workers, _report, ids, _models = nodes.HordeWorkerDiscovery().run(self.cfg, **filters)
        return [w["id"] for w in workers], ids

    def _route_ids(self, query):
        data = nodes.discover_for_route(query, client=self.client)
        return [w["id"] for w in data["workers"]]

    def test_refresh_route_matches_discovery_across_all_filters(self):
        for filters in FILTER_CASES:
            with self.subTest(filters=filters):
                node_ids, joined = self._node_ids(**filters)
                route_ids = self._route_ids(query_from_node_filters(filters))
                self.assertEqual(route_ids, node_ids, filters)
                self.assertEqual(joined, "\n".join(node_ids))

    def test_widget_name_aliases_match_short_query_names(self):
        short = {"img2img": "true", "controlnet": "true", "require_post_processing": "true",
                 "trusted_only": "true", "name_contains": "rev", "min_max_pixels": "1048576",
                 "sort": "performance", "limit": "10"}
        widgets = {"require_img2img": "true", "require_controlnet": "true", "post_processing": "true",
                   "trusted": "true", "name_contains": "rev", "min_max_pixels": "1048576",
                   "sort_by": "performance", "limit": "10"}
        self.assertEqual(self._route_ids(short), self._route_ids(widgets))
        node_ids, _ = self._node_ids(require_img2img=True, require_controlnet=True, require_post_processing=True,
                                     trusted_only=True, name_contains="rev", min_max_pixels=1048576, limit=10)
        self.assertEqual(self._route_ids(short), node_ids)

    def test_four_previously_omitted_filters_change_results(self):
        baseline = self._route_ids({"limit": "25"})
        self.assertEqual(baseline, ["w1", "w5", "w3", "w4", "w2"])  # performance order, online only
        self.assertEqual(self._route_ids({"require_post_processing": "true", "limit": "25"}), ["w1", "w3", "w4"])
        self.assertEqual(self._route_ids({"trusted_only": "true", "limit": "25"}), ["w1", "w5", "w3"])
        self.assertEqual(self._route_ids({"name_contains": "rev", "limit": "25"}), ["w3"])
        self.assertEqual(self._route_ids({"min_max_pixels": "2000000", "limit": "25"}), ["w1", "w5"])
        node_pp, _ = self._node_ids(require_post_processing=True)
        self.assertEqual(node_pp, ["w1", "w3", "w4"])

    def test_controlnet_rev_animated_filter_stays_fail_closed(self):
        empty = FakeHorde([w for w in WORKER_FIXTURE if w["id"] != "w3"])
        cfg, client = _cfg(empty), _client(empty)
        workers, _r, ids, _m = nodes.HordeWorkerDiscovery().run(
            cfg, require_controlnet=True, model_contains="Rev Animated")
        self.assertEqual(workers, [])
        self.assertEqual(ids, "")
        route = nodes.discover_for_route(
            {"controlnet": "true", "model_contains": "Rev Animated", "limit": "25"}, client=client)
        self.assertEqual(route["workers"], [])
        with self.assertRaises(ValueError):
            nodes.HordeWorkerSelect().run("top_n", 2, 0, "", False, workers=workers)

    def test_hybrid_example_keeps_controlnet_and_rev_animated(self):
        with open(os.path.join(ROOT, "examples", "horde_hybrid_workflow.json"), encoding="utf-8") as fh:
            wf = json.load(fh)
        disc = next(n for n in wf["nodes"] if n["type"] == "HordeWorkerDiscovery")
        # widgets: img2img, inpainting, lora, controlnet, post_processing, trusted, model, name, min_px, sort, limit
        self.assertIs(disc["widgets_values"][3], True)
        self.assertEqual(disc["widgets_values"][6], "Rev Animated")
        gen = next(n for n in wf["nodes"] if n["type"] == "HordeGenerate")
        self.assertIs(gen["widgets_values"][21], True)

    def test_refresh_js_sends_every_discovery_filter(self):
        with open(os.path.join(ROOT, "web", "horde_refresh.js"), encoding="utf-8") as fh:
            src = fh.read()
        for widget in ("require_img2img", "require_inpainting", "require_lora", "require_controlnet",
                       "require_post_processing", "trusted_only", "model_contains", "name_contains",
                       "min_max_pixels", "sort_by", "limit"):
            self.assertIn(widget, src, widget)
        self.assertIn('["require_post_processing", "require_post_processing"]', src)
        self.assertIn('["trusted_only", "trusted_only"]', src)
        self.assertIn('q.set("name_contains"', src)
        self.assertIn('q.set("min_max_pixels"', src)
        self.assertNotIn("api_key", src)

    def test_route_never_reads_a_query_api_key(self):
        data = nodes.discover_for_route({"limit": "5", "apikey": "should-not-be-used", "api_key": "nope"},
                                        client=self.client)
        self.assertTrue(data["workers"])
        for _m, _p, headers, _b in self.fake.calls:
            self.assertEqual(headers.get("apikey"), "k")


class TestA05RouteLimitValidation(unittest.TestCase):
    def setUp(self):
        # More online workers than the default limit so default/limit caps are observable.
        extra = []
        for i in range(30):
            extra.append({
                "id": f"n{i}", "name": f"worker-{i}", "type": "image", "online": True, "maintenance_mode": False,
                "trusted": True, "flagged": False, "models": ["stable_diffusion"], "threads": 1,
                "performance": f"{2.0 - i * 0.05} megapixelsteps per second", "max_pixels": 1048576,
                "img2img": True, "kudos_rewards": 100 - i, "uptime": 10, "requests_fulfilled": 1,
            })
        self.fake = FakeHorde(extra)
        self.client = _client(self.fake)

    def _ids(self, query):
        return [w["id"] for w in nodes.discover_for_route(query, client=self.client)["workers"]]

    def test_default_limit_matches_discovery_node(self):
        self.assertEqual(len(self._ids({})), nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(nodes.HordeWorkerDiscovery.INPUT_TYPES()["optional"]["limit"][1]["default"],
                         nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(nodes.HordeWorkerDiscovery.INPUT_TYPES()["optional"]["limit"][1]["min"],
                         nodes.DISCOVERY_LIMIT_MIN)
        self.assertEqual(nodes.HordeWorkerDiscovery.INPUT_TYPES()["optional"]["limit"][1]["max"],
                         nodes.DISCOVERY_LIMIT_MAX)

    def test_in_range_limits(self):
        self.assertEqual(self._ids({"limit": "1"}), ["n0"])
        self.assertEqual(len(self._ids({"limit": "3"})), 3)
        self.assertEqual(len(self._ids({"limit": "8"})), 8)
        self.assertEqual(len(self._ids({"limit": "30"})), 30)
        self.assertEqual(len(self._ids({"limit": "500"})), 30)

    def test_out_of_range_zero_negative_and_malformed_are_safe(self):
        self.assertEqual(nodes.parse_route_limit("0"), nodes.DISCOVERY_LIMIT_MIN)
        self.assertEqual(nodes.parse_route_limit("-3"), nodes.DISCOVERY_LIMIT_MIN)
        self.assertEqual(nodes.parse_route_limit("501"), nodes.DISCOVERY_LIMIT_MAX)
        self.assertEqual(nodes.parse_route_limit("9999"), nodes.DISCOVERY_LIMIT_MAX)
        self.assertEqual(nodes.parse_route_limit("abc"), nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(nodes.parse_route_limit(""), nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(nodes.parse_route_limit("1.5"), nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(nodes.parse_route_limit(None), nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(nodes.parse_route_limit("  7  "), 7)

        self.assertEqual(self._ids({"limit": "0"}), ["n0"])  # clamped to 1, never a Python negative/zero slice surprise
        self.assertEqual(self._ids({"limit": "-2"}), ["n0"])
        self.assertEqual(len(self._ids({"limit": "501"})), 30)  # clamped to 500, fixture has 30
        self.assertEqual(len(self._ids({"limit": "abc"})), nodes.DISCOVERY_LIMIT_DEFAULT)
        self.assertEqual(len(self._ids({"limit": ""})), nodes.DISCOVERY_LIMIT_DEFAULT)
        # malformed must not raise
        nodes.discover_for_route({"limit": "not-a-number"}, client=self.client)

    def test_malformed_min_max_pixels_does_not_raise(self):
        self.assertEqual(nodes.parse_route_min_max_pixels("nope"), 0)
        self.assertEqual(nodes.parse_route_min_max_pixels("-10"), 0)
        self.assertEqual(nodes.parse_route_min_max_pixels(str(nodes.DISCOVERY_MIN_MAX_PIXELS_MAX + 5)),
                         nodes.DISCOVERY_MIN_MAX_PIXELS_MAX)
        ids = self._ids({"min_max_pixels": "bogus", "limit": "8"})
        self.assertEqual(len(ids), 8)
        self.assertEqual(len(self._ids({"min_max_pixels": "bogus", "limit": "30"})), 30)


if __name__ == "__main__":
    unittest.main()
