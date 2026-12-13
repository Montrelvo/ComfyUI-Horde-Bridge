"""Offline unit tests (mock transport) + optional live read-only smoke tests.

Run:  python3 -m unittest discover -s tests -v     (or: pytest -v)
Live: HORDE_LIVE=1 python3 -m unittest discover -s tests -v   (GET-only, plus one dry_run submit if HORDE_LIVE_DRYRUN=1)
"""
import base64
import importlib.util
import io
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import horde_api as api  # noqa: E402
import horde_images as himg  # noqa: E402
import nodes  # noqa: E402

try:
    import numpy as np
    from PIL import Image
    HAVE_IMG = True
except ImportError:  # pragma: no cover
    HAVE_IMG = False

# Shape copied from a real GET /v2/workers?type=image entry (2026-12-13), trimmed.
WORKER_FIXTURE = [
    {"id": "w1", "name": "fast-4090", "type": "image", "online": True, "maintenance_mode": False, "trusted": True,
     "flagged": False, "nsfw": True, "models": ["Anima-Turbo-v1.1", "SDXL 1.0"], "threads": 1,
     "performance": "1.5 megapixelsteps per second", "uptime": 3493434, "requests_fulfilled": 783390,
     "kudos_rewards": 66357546, "max_pixels": 2097152, "img2img": True, "painting": True, "post-processing": True,
     "lora": True, "controlnet": True, "extended_controlnet": True, "sdxl_controlnet": True,
     "bridge_agent": "AI Horde Worker reGen:18.15.1:https://github.com/Haidra-Org/horde-worker-reGen",
     "team": {"name": None, "id": None}},
    {"id": "w2", "name": "slow-1060", "type": "image", "online": True, "maintenance_mode": False, "trusted": False,
     "flagged": False, "nsfw": False, "models": ["stable_diffusion"], "threads": 1,
     "performance": "0.2 megapixelsteps per second", "uptime": 100, "requests_fulfilled": 5, "kudos_rewards": 10,
     "max_pixels": 1048576, "img2img": True, "painting": False, "post-processing": False, "lora": False,
     "controlnet": False, "bridge_agent": "AI Horde Worker reGen:10.1.2:x", "team": {"name": "T"}},
    {"id": "w3", "name": "maint", "type": "image", "online": True, "maintenance_mode": True, "models": ["x"],
     "performance": "9 megapixelsteps per second", "max_pixels": 4194304, "img2img": True, "painting": True,
     "lora": True, "controlnet": True, "post-processing": True},
    {"id": "w4", "name": "offline", "type": "image", "online": False, "models": ["x"],
     "performance": "9 megapixelsteps per second", "max_pixels": 4194304},
]


def png_b64(w=8, h=6, color=(200, 30, 60), fmt="WEBP"):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format=fmt)
    return base64.b64encode(buf.getvalue()).decode()


class FakeHorde:
    """Scripted transport. Records (method, path, headers, body)."""

    def __init__(self, checks=None, status_img=None, faulted=False):
        self.calls = []
        self.checks = list(checks or [{"done": True, "finished": 1, "processing": 0, "waiting": 0}])
        self.status_img = status_img
        self.faulted = faulted

    def __call__(self, method, url, headers, body, timeout):
        path = url.split("/api", 1)[1] if "/api" in url else url
        self.calls.append((method, path, dict(headers), json.loads(body) if body else None))
        j = lambda s, o, h=None: (s, h or {}, json.dumps(o).encode())  # noqa: E731
        if path.startswith("/v2/workers"):
            return j(200, WORKER_FIXTURE)
        if path.startswith("/v2/status/models"):
            return j(200, [{"name": "SDXL 1.0", "count": 3, "performance": 5, "queued": 1, "eta": 4, "type": "image"},
                           {"name": "Deliberate", "count": 9, "performance": 7, "queued": 0, "eta": 1, "type": "image"}])
        if path.startswith("/v2/generate/async"):
            if body and json.loads(body).get("dry_run"):
                return j(200, {"kudos": 12.5})
            return j(202, {"id": "req-1", "kudos": 10, "message": None})
        if path.startswith("/v2/generate/check/"):
            return j(200, self.checks.pop(0) if len(self.checks) > 1 else self.checks[0])
        if path.startswith("/v2/generate/status/") and method == "GET":
            return j(200, {"done": True, "kudos": 11, "generations": [
                {"worker_id": "w1", "worker_name": "fast-4090", "model": "SDXL 1.0", "seed": "42", "censored": False,
                 "img": self.status_img or png_b64(), "gen_metadata": []}]})
        if method == "DELETE":
            return j(200, {"cancelled": True})
        if url.startswith("https://r2.example/"):
            return 200, {}, base64.b64decode(png_b64(fmt="PNG"))
        return j(404, {"message": "nope"})


def client(fake, **kw):
    sleeps = []
    c = api.HordeClient(api_key="k", client_agent="t:1:c", transport=fake, sleep=sleeps.append, **kw)
    c.sleeps = sleeps
    return c


class TestWorkerHelpers(unittest.TestCase):
    def test_client_agent_format(self):
        self.assertEqual(api.make_client_agent("me@x.org"), "comfyui-ai-horde-workers:0.1.0:me@x.org")
        self.assertEqual(api.make_client_agent("two words").count(":"), 2)

    def test_parse_performance(self):
        self.assertEqual(api.parse_performance("1.5 megapixelsteps per second"), 1.5)
        self.assertEqual(api.parse_performance(None), 0.0)

    def test_filter_and_sort(self):
        s = [api.summarize_worker(w) for w in WORKER_FIXTURE]
        ok = api.filter_workers(s)
        self.assertEqual([w["id"] for w in ok], ["w1", "w2"])  # offline + maintenance dropped
        self.assertEqual([w["id"] for w in api.filter_workers(s, require_lora=True)], ["w1"])
        self.assertEqual([w["id"] for w in api.filter_workers(s, require_inpainting=True, model_contains="sdxl")], ["w1"])
        self.assertEqual([w["id"] for w in api.filter_workers(s, trusted_only=True)], ["w1"])
        self.assertEqual(api.sort_workers(ok, "performance")[0]["id"], "w1")
        self.assertEqual(api.sort_workers(ok, "performance", descending=False)[0]["id"], "w2")
        self.assertEqual(api.union_models(ok), ["Anima-Turbo-v1.1", "SDXL 1.0", "stable_diffusion"])


class TestPayload(unittest.TestCase):
    def test_txt2img_omits_source_fields(self):
        p = api.build_payload("a cat", "blurry", models=["SDXL 1.0"], seed=7, width=500, height=700)
        self.assertEqual(p["prompt"], "a cat ### blurry")
        self.assertNotIn("source_processing", p)
        self.assertNotIn("source_image", p)
        self.assertEqual(p["params"]["seed"], "7")
        self.assertEqual((p["params"]["width"], p["params"]["height"]), (512, 704))
        self.assertEqual(p["models"], ["SDXL 1.0"])
        self.assertFalse(p["shared"])
        self.assertNotIn("workers", p)

    def test_img2img_and_targeting(self):
        p = api.build_payload("x", source_image_b64="AAAA", workers=["a", "b"], worker_blacklist=True,
                              denoising_strength=0.6, loras=[{"name": "1", "model": 1.0, "clip": 1.0}],
                              control_type="canny", control_strength=0.8, image_is_control=True)
        self.assertEqual(p["source_processing"], "img2img")
        self.assertEqual((p["workers"], p["worker_blacklist"]), (["a", "b"], True))
        self.assertEqual(p["params"]["denoising_strength"], 0.6)
        self.assertEqual(p["params"]["control_type"], "canny")
        self.assertTrue(p["params"]["image_is_control"])

    def test_validation(self):
        with self.assertRaises(ValueError):
            api.build_payload("x", workers=list("abcdef"))
        with self.assertRaises(ValueError):
            api.build_payload("x", source_processing="txt2img", source_image_b64="A")
        with self.assertRaises(ValueError):
            api.build_payload("x", source_processing="inpainting")
        with self.assertRaises(ValueError):
            api.build_payload("x", control_type="bogus")
        with self.assertRaises(ValueError):
            api.build_payload("x", post_processing=["nope"])


class TestClient(unittest.TestCase):
    def test_headers_and_urls(self):
        f = FakeHorde()
        c = client(f)
        c.list_workers("image")
        m, path, headers, _ = f.calls[0]
        self.assertEqual((m, path), ("GET", "/v2/workers?type=image"))
        self.assertEqual(headers["apikey"], "k")
        self.assertEqual(headers["Client-Agent"], "t:1:c")

    def test_anonymous_default_key(self):
        self.assertEqual(api.HordeClient(api_key="  ").api_key, api.ANON_KEY)

    def test_error_parsing(self):
        def t(*a):
            return 401, {}, json.dumps({"message": "bad key", "rc": "InvalidAPIKey"}).encode()
        with self.assertRaises(api.HordeAPIError) as cm:
            api.HordeClient(transport=t).find_user()
        self.assertEqual((cm.exception.status, cm.exception.rc), (401, "InvalidAPIKey"))

    def test_get_retries_on_429_but_post_does_not(self):
        n = {"c": 0}

        def t(method, url, h, b, to):
            n["c"] += 1
            if n["c"] == 1:
                return 429, {"retry-after": "1"}, b'{"message":"slow down"}'
            return 200, {}, b"[]"
        c = api.HordeClient(transport=t, sleep=lambda s: None)
        self.assertEqual(c.list_models(), [])
        self.assertEqual(n["c"], 2)
        n["c"] = 0
        with self.assertRaises(api.HordeAPIError):
            c.submit({"prompt": "x"})
        self.assertEqual(n["c"], 1)

    def test_wait_polls_then_fetches_status_once(self):
        f = FakeHorde(checks=[{"done": False, "waiting": 1}, {"done": False, "processing": 1}, {"done": True, "finished": 1}])
        c = client(f)
        seen = []
        res = c.wait_for_result("req-1", poll_interval=0.1, on_progress=seen.append)
        paths = [p for _, p, _, _ in f.calls]
        self.assertEqual(paths.count("/v2/generate/check/req-1"), 3)
        self.assertEqual(paths.count("/v2/generate/status/req-1"), 1)
        self.assertEqual(len(seen), 3)
        self.assertEqual(len(res["generations"]), 1)
        self.assertTrue(all(s >= 0 for s in c.sleeps))
        self.assertGreaterEqual(sum(c.sleeps), 2 * api.MIN_POLL_INTERVAL - 0.01)  # poll interval clamped to >= 1s

    def test_interrupt_cancels_remote_request(self):
        f = FakeHorde(checks=[{"done": False}])

        def boom():
            raise api.HordeInterrupted()
        with self.assertRaises(api.HordeInterrupted):
            client(f).wait_for_result("req-1", interrupt_check=boom)
        self.assertIn("DELETE", [m for m, *_ in f.calls])

    def test_faulted_and_impossible(self):
        with self.assertRaises(api.HordeAPIError):
            client(FakeHorde(checks=[{"faulted": True}])).wait_for_result("r")
        with self.assertRaises(api.HordeAPIError) as cm:
            client(FakeHorde(checks=[{"done": False, "is_possible": False}])).wait_for_result("r")
        self.assertIn("is_possible", str(cm.exception))

    def test_timeout(self):
        t = {"now": 0.0}
        c = api.HordeClient(transport=FakeHorde(checks=[{"done": False}]), sleep=lambda s: t.__setitem__("now", t["now"] + s),
                            monotonic=lambda: t["now"])
        with self.assertRaises(api.HordeTimeout):
            c.wait_for_result("r", timeout=5, poll_interval=1)

    @unittest.skipUnless(HAVE_IMG, "needs Pillow")
    def test_r2_download_sends_no_credentials(self):
        f = FakeHorde()
        c = client(f)
        data = c.fetch_generation_bytes({"img": "https://r2.example/abc.webp"})
        self.assertTrue(data.startswith(b"\x89PNG"))
        _, _, headers, _ = f.calls[-1]
        self.assertNotIn("apikey", headers)
        self.assertNotIn("Client-Agent", headers)


@unittest.skipUnless(HAVE_IMG, "needs numpy + Pillow")
class TestImages(unittest.TestCase):
    def test_decode_shape_dtype_range(self):
        arr = himg.decode_images_to_array([base64.b64decode(png_b64(8, 6, (255, 0, 0)))] * 2)
        self.assertEqual(arr.shape, (2, 6, 8, 3))
        self.assertEqual(arr.dtype, np.float32)
        self.assertAlmostEqual(float(arr[0, 0, 0, 0]), 1.0, places=1)
        self.assertLessEqual(float(arr.max()), 1.0)

    def test_mismatched_sizes_are_resized(self):
        arr = himg.decode_images_to_array([base64.b64decode(png_b64(8, 6)), base64.b64decode(png_b64(16, 12))])
        self.assertEqual(arr.shape, (2, 6, 8, 3))

    def test_encode_roundtrip_and_mask_alpha(self):
        img = np.zeros((1, 16, 16, 3), dtype=np.float32) + 0.5
        mask = np.zeros((1, 16, 16), dtype=np.float32)
        mask[:, :, :8] = 1.0  # left half (columns 0-7) = repaint
        src, mask_b64 = himg.encode_source_image(img, mask)
        self.assertIsNone(mask_b64)
        im = Image.open(io.BytesIO(base64.b64decode(src)))
        self.assertEqual(im.mode, "RGBA")
        a = np.asarray(im)[..., 3]
        self.assertEqual((int(a[0, 0]), int(a[0, 15])), (0, 255))  # transparent where repainting (assumed Horde polarity)
        src2, _ = himg.encode_source_image(img, mask, invert_alpha=True)
        self.assertEqual(int(np.asarray(Image.open(io.BytesIO(base64.b64decode(src2))))[0, 0, 3]), 255)
        _, sep = himg.encode_source_image(img, mask, mask_as_alpha=False)
        self.assertIsNotNone(sep)


@unittest.skipUnless(HAVE_IMG, "needs numpy + Pillow")
class TestNodes(unittest.TestCase):
    def cfg(self, fake):
        return {"api_key": "k", "client_agent": "t:1:c", "base_url": api.DEFAULT_BASE_URL, "timeout": 5, "transport": fake}

    def test_config_node_key_resolution(self):
        os.environ.pop(nodes.ENV_KEY, None)
        self.assertEqual(nodes.HordeConfig().build()[0]["api_key"], api.ANON_KEY)
        os.environ[nodes.ENV_KEY] = "envkey"
        try:
            self.assertEqual(nodes.HordeConfig().build()[0]["api_key"], "envkey")
            self.assertEqual(nodes.HordeConfig().build(api_key="typed")[0]["api_key"], "typed")
        finally:
            os.environ.pop(nodes.ENV_KEY)

    def test_discovery_and_select(self):
        f = FakeHorde()
        workers, report, ids, models = nodes.HordeWorkerDiscovery().run(self.cfg(f), require_lora=True)
        self.assertEqual([w["id"] for w in workers], ["w1"])
        self.assertEqual(ids, "w1")
        self.assertIn("SDXL 1.0", models)
        self.assertEqual(json.loads(report)["online_image_workers_total"], 4)
        sel, _ = nodes.HordeWorkerSelect().run("top_n", 2, 0, "", False, workers=workers)
        self.assertEqual(sel["ids"], ["w1"])
        sel2, _ = nodes.HordeWorkerSelect().run("top_n", 1, 0, "", True, manual_worker_ids="u1, u2")
        self.assertEqual((sel2["ids"], sel2["blacklist"]), (["u1", "u2"], True))
        with self.assertRaises(ValueError):
            nodes.HordeWorkerSelect().run("name_contains", 1, 0, "zzz", False, workers=workers)

    def test_model_list(self):
        names, _ = nodes.HordeModelList().run(self.cfg(FakeHorde()))
        self.assertEqual(names.splitlines(), ["Deliberate", "SDXL 1.0"])  # sorted by worker count

    def test_lora_chain_does_not_mutate(self):
        (a,) = nodes.HordeLoRA().run("111", 0.8, 1.0, False, "")
        (b,) = nodes.HordeLoRA().run("222", 1.0, 1.0, True, "trig", loras=a)
        self.assertEqual((len(a), len(b)), (1, 2))
        self.assertEqual(b[1]["inject_trigger"], "trig")

    def test_generate_txt2img_end_to_end(self):
        f = FakeHorde(checks=[{"done": False, "waiting": 1}, {"done": True, "finished": 1}])
        sel = {"ids": ["w1"], "names": ["fast-4090"], "models": ["SDXL 1.0"], "blacklist": False}
        out = nodes.HordeGenerate().generate(self.cfg(f), "a cat", "", 512, 512, 20, 7.5, "k_euler_a", 42, 1,
                                             selection=sel, poll_interval_s=1.0)
        img, info, rid = out
        arr = img.numpy() if hasattr(img, "numpy") else img
        self.assertEqual(arr.dtype, np.float32)
        self.assertEqual(arr.ndim, 4)
        self.assertEqual(arr.shape[-1], 3)
        self.assertEqual(rid, "req-1")
        self.assertEqual(json.loads(info)["generations"][0]["worker_name"], "fast-4090")
        submit = [c for c in f.calls if c[1].startswith("/v2/generate/async")][0][3]
        self.assertEqual((submit["workers"], submit["models"]), (["w1"], ["SDXL 1.0"]))
        self.assertNotIn("source_processing", submit)
        self.assertEqual(submit["params"]["seed"], "42")

    def test_generate_inpaint_payload(self):
        f = FakeHorde()
        image = np.full((1, 64, 64, 3), 0.5, dtype=np.float32)
        mask = np.zeros((1, 64, 64), dtype=np.float32)
        mask[:, 16:32, 16:32] = 1
        nodes.HordeGenerate().generate(self.cfg(f), "fix", "", 512, 512, 20, 7.5, "k_euler_a", -1, 1,
                                       image=image, mask=mask, control={"control_type": "canny", "control_strength": 1.0,
                                                                        "image_is_control": False, "return_control_map": False},
                                       poll_interval_s=1.0)
        body = [c for c in f.calls if c[1].startswith("/v2/generate/async")][0][3]
        self.assertEqual(body["source_processing"], "inpainting")
        self.assertIn("source_image", body)
        self.assertNotIn("source_mask", body)  # mask rides in the alpha channel
        self.assertEqual(body["params"]["control_type"], "canny")
        self.assertNotIn("seed", body["params"])

    def test_dry_run_queues_nothing(self):
        f = FakeHorde()
        img, info, rid = nodes.HordeGenerate().generate(self.cfg(f), "x", "", 512, 512, 20, 7.5, "k_euler_a", -1, 1, dry_run=True)
        self.assertEqual(json.loads(info)["estimated_kudos"], 12.5)
        self.assertEqual(rid, "")
        self.assertFalse(any("/check/" in c[1] for c in f.calls))

    def test_route_logic(self):
        c = client(FakeHorde())
        data = nodes.discover_for_route({"lora": "true", "limit": "5"}, client=c)
        self.assertEqual([w["id"] for w in data["workers"]], ["w1"])

    def test_node_contracts(self):
        for name, cls in nodes.NODE_CLASS_MAPPINGS.items():
            it = cls.INPUT_TYPES()
            self.assertIn("required", it, name)
            self.assertTrue(hasattr(cls, cls.FUNCTION), name)
            self.assertEqual(len(cls.RETURN_TYPES), len(cls.RETURN_NAMES), name)
            self.assertIn(name, nodes.NODE_DISPLAY_NAME_MAPPINGS)

    def test_package_imports_as_comfyui_would(self):
        spec = importlib.util.spec_from_file_location("horde_pkg", os.path.join(ROOT, "__init__.py"),
                                                      submodule_search_locations=[ROOT])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["horde_pkg"] = mod
        spec.loader.exec_module(mod)
        self.assertEqual(set(mod.NODE_CLASS_MAPPINGS), set(nodes.NODE_CLASS_MAPPINGS))


@unittest.skipUnless(os.environ.get("HORDE_LIVE") == "1", "set HORDE_LIVE=1 for live read-only smoke tests")
class TestLiveReadOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = api.HordeClient(client_agent=api.make_client_agent("telstar-smoke-test"))

    def test_heartbeat(self):
        self.assertEqual(self.c.heartbeat()["message"], "OK")

    def test_workers_live_schema(self):
        ws = self.c.list_workers("image")
        self.assertIsInstance(ws, list)
        summ = [api.summarize_worker(w) for w in ws]
        print(f"\n[live] {len(ws)} online image workers; "
              f"{sum(w['lora'] for w in summ)} lora, {sum(w['controlnet'] for w in summ)} controlnet, "
              f"{sum(w['inpainting'] for w in summ)} inpainting")
        for w in ws:
            for k in ("id", "name", "online", "models", "bridge_agent"):
                self.assertIn(k, w)

    def test_models_live(self):
        ms = self.c.list_models("image", min_count=1)
        self.assertTrue(ms and {"name", "count"} <= set(ms[0]))

    @unittest.skipUnless(os.environ.get("HORDE_LIVE_DRYRUN") == "1", "set HORDE_LIVE_DRYRUN=1 (dry_run POST, queues nothing)")
    def test_dry_run_price(self):
        r = self.c.submit(api.build_payload("a test prompt", width=512, height=512, steps=20, dry_run=True))
        print("\n[live] dry_run kudos:", r)
        self.assertIn("kudos", r)


class TestHandoffAdditions(unittest.TestCase):
    def test_web_directory_declared(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("horde_pkg_web", os.path.join(ROOT, "__init__.py"),
                                                      submodule_search_locations=[ROOT])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["horde_pkg_web"] = mod
        spec.loader.exec_module(mod)
        self.assertEqual(mod.WEB_DIRECTORY, "./web")
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "web", "horde_refresh.js")))

    def test_starter_workflow_wiring(self):
        with open(os.path.join(ROOT, "examples", "horde_hybrid_workflow.json")) as fh:
            wf = json.load(fh)
        byid = {n["id"]: n for n in wf["nodes"]}
        self.assertEqual({l[0] for l in wf["links"]}, set(range(1, len(wf["links"]) + 1)))
        for lid, src, sslot, dst, dslot, typ in wf["links"]:
            self.assertIn(lid, byid[src]["outputs"][sslot]["links"])
            self.assertEqual(byid[dst]["inputs"][dslot]["link"], lid)
        gen = next(n for n in wf["nodes"] if n["type"] == "HordeGenerate")
        self.assertTrue(gen["widgets_values"][21], "starter workflow must keep dry_run ON")
        cfg = next(n for n in wf["nodes"] if n["type"] == "HordeConfig")
        self.assertEqual(cfg["widgets_values"][0], "", "no API key may be stored in the workflow")
        self.assertTrue(any(n["type"] == "SaveImage" for n in wf["nodes"]))

    def test_community_acknowledgment_present(self):
        for rel in ("README.md", os.path.join("docs", "HANDOFF.md")):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("pulled together through community generosity", text, rel)


if __name__ == "__main__":
    unittest.main()
