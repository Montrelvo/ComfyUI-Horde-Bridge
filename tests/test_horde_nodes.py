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


def _stdlib_png(w, h, color):
    """Minimal valid RGB PNG built with the standard library only (zlib + struct), so the fake Horde can
    return canned image bytes even when Pillow is not installed (clean CI)."""
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(color) * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def png_b64(w=8, h=6, color=(200, 30, 60), fmt="WEBP"):
    if HAVE_IMG:
        buf = io.BytesIO()
        Image.new("RGB", (w, h), color).save(buf, format=fmt)
        return base64.b64encode(buf.getvalue()).decode()
    return base64.b64encode(_stdlib_png(w, h, color)).decode()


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
        self.assertNotIn("control_strength", p["params"])

    def test_build_payload_never_emits_control_strength(self):
        for strength in (0.01, 0.5, 0.8, 1.0, 3.0):
            p = api.build_payload("x", source_image_b64="AAAA", control_type="canny",
                                  control_strength=strength, image_is_control=True)
            self.assertEqual(p["params"]["control_type"], "canny")
            self.assertNotIn("control_strength", p["params"], strength)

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
    def setUp(self):
        # Tests that exercise the (mocked) real-generation path opt in explicitly; nothing leaves the process.
        self._prev_real = os.environ.get(nodes.REAL_GEN_ENV)
        os.environ[nodes.REAL_GEN_ENV] = "1"

    def tearDown(self):
        if self._prev_real is None:
            os.environ.pop(nodes.REAL_GEN_ENV, None)
        else:
            os.environ[nodes.REAL_GEN_ENV] = self._prev_real

    def cfg(self, fake):
        return {"api_key": "k", "client_agent": "t:1:c", "base_url": api.DEFAULT_BASE_URL, "timeout": 5, "transport": fake}

    def test_config_node_key_resolution(self):
        os.environ.pop(nodes.ENV_KEY, None)
        self.assertEqual(nodes.HordeConfig().build()[0]["api_key"], api.ANON_KEY)
        os.environ[nodes.ENV_KEY] = "envkey"
        try:
            self.assertEqual(nodes.HordeConfig().build()[0]["api_key"], "envkey")
            # legacy api_key argument (older saved prompts) is ignored: keys never come from the workflow
            self.assertEqual(nodes.HordeConfig().build(api_key="typed")[0]["api_key"], "envkey")
        finally:
            os.environ.pop(nodes.ENV_KEY)
        self.assertNotIn("api_key", nodes.HordeConfig.INPUT_TYPES().get("optional", {}))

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
                                             selection=sel, poll_interval_s=1.0, dry_run=False)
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
                                       poll_interval_s=1.0, dry_run=False)
        body = [c for c in f.calls if c[1].startswith("/v2/generate/async")][0][3]
        self.assertEqual(body["source_processing"], "inpainting")
        self.assertIn("source_image", body)
        self.assertNotIn("source_mask", body)  # mask rides in the alpha channel
        self.assertEqual(body["params"]["control_type"], "canny")
        self.assertNotIn("control_strength", body["params"])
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
        self.assertEqual(len(cfg["widgets_values"]), 3, "HordeConfig has no api_key widget any more")
        self.assertEqual(cfg["widgets_values"][1], api.DEFAULT_BASE_URL)
        self.assertTrue(any(n["type"] == "SaveImage" for n in wf["nodes"]))

    def test_community_acknowledgment_present(self):
        for rel in ("README.md", os.path.join("docs", "HANDOFF.md")):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("pulled together through community generosity", text, rel)


# ------------------------------------------------------------------ Stage A gates (docs/ACCEPTANCE.md)
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402


class _RecordingHandler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def _handle(self):
        type(self).seen.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}))
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.other_port}/leak")
            self.end_headers()
            return
        body = b'{"kudos": 1.0}' if self.command == "POST" else b"[]"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _handle


class TestStageAStdlib(unittest.TestCase):
    """Gates that must hold in a stdlib-only environment (no Pillow/numpy needed)."""

    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in (nodes.ENV_KEY, nodes.REAL_GEN_ENV, api.TRUSTED_BASE_URL_ENV)}
        for k in self._saved:
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # A02
    def test_stdlib_png_helper_is_valid_png(self):
        import struct
        import zlib
        data = _stdlib_png(8, 6, (200, 30, 60))
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        pos, idat = 8, b""
        while pos < len(data):
            ln = struct.unpack(">I", data[pos:pos + 4])[0]
            tag, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + ln]
            crc = struct.unpack(">I", data[pos + 8 + ln:pos + 12 + ln])[0]
            self.assertEqual(crc, zlib.crc32(tag + body) & 0xFFFFFFFF)
            if tag == b"IHDR":
                self.assertEqual(struct.unpack(">II", body[:8]), (8, 6))
            if tag == b"IDAT":
                idat += body
            pos += 12 + ln
        self.assertEqual(len(zlib.decompress(idat)), 6 * (1 + 8 * 3))
        self.assertTrue(base64.b64decode(png_b64()).startswith((b"\x89PNG", b"RIFF")))

    # A06
    def test_dry_run_defaults_on(self):
        spec = nodes.HordeGenerate.INPUT_TYPES()["optional"]["dry_run"]
        self.assertIs(spec[1]["default"], True)
        import inspect
        self.assertIs(inspect.signature(nodes.HordeGenerate.generate).parameters["dry_run"].default, True)

    def test_real_generation_blocked_without_env_opt_in(self):
        f = FakeHorde()
        cfg = {"api_key": "k", "client_agent": "t:1:c", "base_url": api.DEFAULT_BASE_URL, "timeout": 5, "transport": f}
        with self.assertRaises(api.HordeAPIError) as cm:
            nodes.HordeGenerate().generate(cfg, "x", "", 512, 512, 10, 7.5, "k_euler_a", -1, 1, dry_run=False)
        self.assertIn(nodes.REAL_GEN_ENV, str(cm.exception))
        self.assertEqual(f.calls, [], "nothing may be sent when real generation is not opted in")
        # default call (dry_run omitted) prices only
        try:
            img_info = nodes.HordeGenerate().generate(cfg, "x", "", 512, 512, 10, 7.5, "k_euler_a", -1, 1)
            self.assertTrue(json.loads(img_info[1])["dry_run"])
        except ImportError:  # numpy absent: the placeholder image cannot be built, but the request was priced
            pass
        submits = [c for c in f.calls if c[1].startswith("/v2/generate/async")]
        self.assertEqual(len(submits), 1)
        self.assertTrue(submits[0][3]["dry_run"])

    # A08
    def test_no_api_key_widget_and_env_only_key(self):
        opt = nodes.HordeConfig.INPUT_TYPES().get("optional", {})
        self.assertNotIn("api_key", opt)
        os.environ[nodes.ENV_KEY] = "envkey"
        self.assertEqual(nodes.HordeConfig().build(api_key="typed-in-old-workflow")[0]["api_key"], "envkey")

    def test_base_url_restricted_to_official_https(self):
        for ok in ("https://aihorde.net/api", "https://stablehorde.net/api", "https://aihorde.net/api/"):
            self.assertTrue(api.validate_base_url(ok).startswith("https://"), ok)
        for bad in ("http://aihorde.net/api", "https://evil.example/api", "https://aihorde.net.evil.example/api",
                    "https://user:pw@aihorde.net/api", "https://aihorde.net:8443/api", "ftp://aihorde.net/api"):
            with self.assertRaises(api.HordeAPIError, msg=bad):
                api.validate_base_url(bad)
            with self.assertRaises(api.HordeAPIError, msg=bad):
                api.HordeClient(base_url=bad, transport=FakeHorde())
            with self.assertRaises(api.HordeAPIError, msg=bad):
                nodes.HordeConfig().build(base_url=bad)
        os.environ[api.TRUSTED_BASE_URL_ENV] = "https://horde-mirror.example/api"
        self.assertEqual(api.validate_base_url("https://horde-mirror.example/api"), "https://horde-mirror.example/api")
        with self.assertRaises(api.HordeAPIError):
            api.validate_base_url("https://other.example/api")

    def test_redirects_are_not_followed_and_key_does_not_leak(self):
        a_seen, b_seen = [], []

        class A(_RecordingHandler):
            seen = a_seen

        class B(_RecordingHandler):
            seen = b_seen
        srv_b = ThreadingHTTPServer(("127.0.0.1", 0), B)
        srv_a = ThreadingHTTPServer(("127.0.0.1", 0), A)
        srv_a.other_port = srv_b.server_address[1]
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (srv_a, srv_b)]
        for t in threads:
            t.start()
        try:
            base_a = f"http://127.0.0.1:{srv_a.server_address[1]}"
            st, hdrs, _ = api.urllib_transport("GET", base_a + "/redirect", {"apikey": "secret-test-key"}, None, 5)
            self.assertEqual(st, 302)
            st2, _, _ = api.urllib_transport("GET", base_a + "/ok", {"apikey": "secret-test-key"}, None, 5)
            self.assertEqual(st2, 200)
        finally:
            for s in (srv_a, srv_b):
                s.shutdown()
                s.server_close()
        self.assertEqual(b_seen, [], "redirect target must never be contacted")
        self.assertEqual(len(a_seen), 2)
        # client surfaces the redirect as an error instead of treating it as success
        c = api.HordeClient(transport=lambda *a: (302, {"location": "https://evil.example/"}, b""))
        with self.assertRaises(api.HordeAPIError) as cm:
            c.list_workers()
        self.assertEqual(cm.exception.status, 302)

    def test_download_rejects_non_https(self):
        with self.assertRaises(api.HordeAPIError):
            client(FakeHorde()).download("http://r2.example/x.webp")

    # payload conventions (offline checks only; runtime behaviour still needs Stage B evidence)
    def test_negative_prompt_uses_triple_hash(self):
        self.assertEqual(api.build_payload("a cat", "blurry")["prompt"], "a cat ### blurry")
        self.assertEqual(api.build_payload("a cat", "   ")["prompt"], "a cat")
        self.assertEqual(api.build_payload("a cat")["prompt"], "a cat")

    def test_controlnet_image_is_control_false_omits_flag(self):
        p = api.build_payload("x", source_image_b64="AAAA", control_type="canny", image_is_control=False)
        self.assertEqual(p["params"]["control_type"], "canny")
        self.assertNotIn("image_is_control", p["params"])
        p2 = api.build_payload("x", source_image_b64="AAAA", control_type="canny", image_is_control=True)
        self.assertIs(p2["params"]["image_is_control"], True)

    def test_controlnet_node_keeps_strength_widget_but_omits_control_strength(self):
        required = nodes.HordeControlNet.INPUT_TYPES()["required"]
        self.assertIn("strength", required)
        spec = required["strength"]
        self.assertEqual(spec[0], "FLOAT")
        self.assertEqual(spec[1]["default"], 1.0)
        self.assertEqual(spec[1]["min"], 0.01)
        self.assertEqual(spec[1]["max"], 3.0)
        self.assertEqual(spec[1]["step"], 0.05)
        (ctrl,) = nodes.HordeControlNet().run("canny", 0.8, True, False)
        self.assertEqual(ctrl["control_type"], "canny")
        self.assertTrue(ctrl["image_is_control"])
        self.assertFalse(ctrl["return_control_map"])
        self.assertNotIn("control_strength", ctrl)

    def _generate_control_payload(self, control):
        f = FakeHorde()
        cfg = {"api_key": "k", "client_agent": "t:1:c", "base_url": api.DEFAULT_BASE_URL, "timeout": 5, "transport": f}
        try:
            nodes.HordeGenerate().generate(cfg, "x", "", 512, 512, 10, 7.5, "k_euler_a", -1, 1,
                                           control=control, dry_run=True)
        except ImportError:
            pass  # numpy absent: placeholder image cannot be built, but the request was priced
        submits = [c for c in f.calls if c[1].startswith("/v2/generate/async")]
        self.assertEqual(len(submits), 1)
        return submits[0][3]

    def test_generate_omits_control_strength_for_both_image_is_control_values(self):
        for image_is_control in (True, False):
            (ctrl,) = nodes.HordeControlNet().run("canny", 1.0, image_is_control, False)
            self.assertNotIn("control_strength", ctrl)
            body = self._generate_control_payload(ctrl)
            self.assertEqual(body["params"]["control_type"], "canny")
            self.assertNotIn("control_strength", body["params"])
            if image_is_control:
                self.assertIs(body["params"]["image_is_control"], True)
            else:
                self.assertNotIn("image_is_control", body["params"])

    def test_generate_drops_legacy_control_strength_from_control_dict(self):
        for image_is_control in (True, False):
            body = self._generate_control_payload({
                "control_type": "canny", "control_strength": 0.8,
                "image_is_control": image_is_control, "return_control_map": False})
            self.assertEqual(body["params"]["control_type"], "canny")
            self.assertNotIn("control_strength", body["params"])
            if image_is_control:
                self.assertIs(body["params"]["image_is_control"], True)
            else:
                self.assertNotIn("image_is_control", body["params"])

    def test_lora_name_forms_pass_through(self):
        (a,) = nodes.HordeLoRA().run("123456", 0.8, 0.7, True, "")
        (b,) = nodes.HordeLoRA().run("some lora name", 1.0, 1.0, False, "", loras=a)
        p = api.build_payload("x", loras=b)
        self.assertEqual(p["params"]["loras"], [
            {"name": "123456", "model": 0.8, "clip": 0.7, "is_version": True},
            {"name": "some lora name", "model": 1.0, "clip": 1.0, "is_version": False}])

    # A05
    def test_worker_selection_cap_and_fail_closed(self):
        ids = ",".join(f"u{i}" for i in range(7))
        sel, _ = nodes.HordeWorkerSelect().run("top_n", 5, 0, "", False, manual_worker_ids=ids)
        self.assertLessEqual(len(sel["ids"]), api.MAX_WORKERS_PER_REQUEST)
        with self.assertRaises(ValueError):
            nodes.HordeWorkerSelect().run("top_n", 2, 0, "", False, workers=[])
        with self.assertRaises(ValueError):
            api.build_payload("x", workers=[f"w{i}" for i in range(6)])

    # A08 / A09 / A10
    def test_example_workflows_safe_defaults(self):
        for rel in ("horde_hybrid_workflow.json", "horde_minimal_txt2img_dry_run.json"):
            with open(os.path.join(ROOT, "examples", rel), encoding="utf-8") as fh:
                wf = json.load(fh)
            cfg = next(n for n in wf["nodes"] if n["type"] == "HordeConfig")
            self.assertEqual(len(cfg["widgets_values"]), 3, rel)
            self.assertEqual(cfg["widgets_values"][1], api.DEFAULT_BASE_URL, rel)
            gen = next(n for n in wf["nodes"] if n["type"] == "HordeGenerate")
            self.assertIs(gen["widgets_values"][21], True, rel + ": dry_run must be ON")
            self.assertTrue(any(n["type"] == "SaveImage" for n in wf["nodes"]), rel)
        with open(os.path.join(ROOT, "examples", "horde_minimal_txt2img_dry_run.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        types = {n["type"] for n in m["nodes"]}
        self.assertFalse(types & {"LoadImage", "PreviewAny"}, types)
        self.assertLessEqual(types, {"HordeConfig", "HordeGenerate", "SaveImage", "PreviewImage"})
        byid = {n["id"]: n for n in m["nodes"]}
        for lid, src, sslot, dst, dslot, typ in m["links"]:
            self.assertIn(lid, byid[src]["outputs"][sslot]["links"])
            self.assertEqual(byid[dst]["inputs"][dslot]["link"], lid)
        self.assertIn("PLACEHOLDER", json.dumps(m))

    def test_no_secrets_or_env_optin_in_ci(self):
        ci = os.path.join(ROOT, ".github", "workflows", "ci.yml")
        self.assertTrue(os.path.isfile(ci), "CI workflow must be on main (A02)")
        with open(ci, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("secrets.", text)
        self.assertNotIn(nodes.REAL_GEN_ENV, text)
        self.assertNotIn("HORDE_LIVE: 1", text)

    def test_license_and_acknowledgment_preserved(self):
        with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as fh:
            lic = fh.read()
        self.assertIn("MIT License", lic)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "docs", "DESIGN.md")))


@unittest.skipUnless(HAVE_IMG, "needs numpy + Pillow")
class TestStageAMaskPolarity(unittest.TestCase):
    def test_two_region_mask_alpha_polarity(self):
        img = np.full((1, 16, 32, 3), 0.5, dtype=np.float32)
        mask = np.zeros((1, 16, 32), dtype=np.float32)
        mask[:, :, :16] = 1.0  # left region = repaint
        src, _ = himg.encode_source_image(img, mask)
        a = np.asarray(Image.open(io.BytesIO(base64.b64decode(src))).convert("RGBA"))[..., 3]
        self.assertEqual(int(a[8, 4]), 0, "repaint region encoded transparent (assumed Horde polarity)")
        self.assertEqual(int(a[8, 28]), 255, "keep region encoded opaque")
        src2, _ = himg.encode_source_image(img, mask, invert_alpha=True)
        a2 = np.asarray(Image.open(io.BytesIO(base64.b64decode(src2))).convert("RGBA"))[..., 3]
        self.assertEqual((int(a2[8, 4]), int(a2[8, 28])), (255, 0))


if __name__ == "__main__":
    unittest.main()
