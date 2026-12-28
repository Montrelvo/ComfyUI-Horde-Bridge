"""Offline unit tests for the video REST client, HordeVideoGenerate node, and animated WebP decode.

No live Horde calls. Image/WebP tests skip when Pillow or numpy are absent.
"""
from __future__ import annotations

import base64
import inspect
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


def animated_webp_bytes(frames=3, size=(16, 12), *, alpha=False):
    """Build a tiny animated WebP. Frame i is a solid colour; optional per-frame alpha."""
    pils = []
    for i in range(frames):
        if alpha:
            # Unique colours so Pillow does not coalesce identical animation frames.
            color = (255, 10 * i, 0, 255) if i == 0 else (0, 255, 10 * i, 128)
            pils.append(Image.new("RGBA", size, color))
        else:
            pils.append(Image.new("RGB", size, (20 * i, 40, 200 - 10 * i)))
    buf = io.BytesIO()
    pils[0].save(buf, format="WEBP", save_all=True, append_images=pils[1:], duration=62, loop=0, lossless=True)
    return buf.getvalue()


class FakeVideoHorde:
    """Scripted transport for /v2/generate/video/* plus HTTPS result downloads."""

    def __init__(self, checks=None, webp=None, faulted=False, r2_url="https://r2.example/clip.webp"):
        self.calls = []
        self.checks = list(checks or [{"done": True, "finished": 1, "processing": 0, "waiting": 0}])
        self.webp = webp
        self.faulted = faulted
        self.r2_url = r2_url

    def __call__(self, method, url, headers, body, timeout):
        path = url.split("/api", 1)[1] if "/api" in url else url
        parsed = json.loads(body) if body else None
        self.calls.append((method, path, dict(headers), parsed))
        j = lambda s, o, h=None: (s, h or {}, json.dumps(o).encode())  # noqa: E731
        if path.startswith("/v2/generate/video/async"):
            if parsed and parsed.get("dry_run"):
                return j(200, {"kudos": 42, "resolved": {"models": parsed.get("models")}})
            return j(202, {"id": "vid-1", "kudos": 40, "message": None})
        if path.startswith("/v2/generate/video/check/"):
            chk = self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]
            if self.faulted:
                chk = dict(chk, faulted=True)
            return j(200, chk)
        if path.startswith("/v2/generate/video/status/") and method == "GET":
            payload = self.r2_url
            return j(200, {"done": True, "kudos": 41, "output_format": "animated_webp", "generations": [
                {"worker_id": "vw1", "worker_name": "wan-box", "model": "Wan 2.1 14B Alpha", "seed": 7,
                 "id": "g1", "video": payload, "url": payload, "output_format": "animated_webp",
                 "fps": 16, "frames": 3, "width": 16, "height": 12, "gen_metadata": []}]})
        if path.startswith("/v2/generate/video/status/") and method == "DELETE":
            return j(200, {"cancelled": True})
        if url.startswith("https://r2.example/"):
            raw = self.webp if self.webp is not None else b"RIFF....WEBPANIM"
            return 200, {}, raw
        return j(404, {"message": "nope"})


def video_client(fake, **kw):
    sleeps = []
    c = api.HordeClient(api_key="k", client_agent="t:1:c", transport=fake, sleep=sleeps.append, **kw)
    c.sleeps = sleeps
    return c


class TestVideoPayload(unittest.TestCase):
    def test_defaults_match_wan_contract(self):
        p = api.build_video_payload("a fox runs")
        self.assertEqual(p["prompt"], "a fox runs")
        self.assertNotIn("negative_prompt", p)
        self.assertEqual(p["models"], ["Wan 2.1 14B Alpha"])
        params = p["params"]
        self.assertEqual((params["width"], params["height"]), (832, 480))
        self.assertEqual((params["frames"], params["length"], params["fps"]), (33, 33, 16))
        self.assertEqual((params["steps"], params["cfg_scale"], params["sampler_name"], params["shift"]),
                         (20, 6.0, "uni_pc", 5.0))
        self.assertIs(params["use_lightx2v_lora"], False)
        self.assertEqual(params["output_format"], "animated_webp")
        self.assertNotIn("seed", params)
        self.assertTrue(p["r2"])
        self.assertFalse(p["dry_run"])
        self.assertNotIn("###", p["prompt"])

    def test_negative_prompt_is_a_separate_field(self):
        p = api.build_video_payload("a fox", "blurry, watermark", seed=9, use_lightx2v_lora=True, dry_run=True)
        self.assertEqual(p["negative_prompt"], "blurry, watermark")
        self.assertEqual(p["prompt"], "a fox")
        self.assertEqual(p["params"]["seed"], 9)
        self.assertIs(p["params"]["use_lightx2v_lora"], True)
        self.assertTrue(p["dry_run"])

    def test_blank_negative_prompt_is_omitted(self):
        p = api.build_video_payload("a fox", "   ")
        self.assertNotIn("negative_prompt", p)

    def test_validation(self):
        with self.assertRaises(ValueError):
            api.build_video_payload("x", frames=0)
        with self.assertRaises(ValueError):
            api.build_video_payload("x", frames=82)
        with self.assertRaises(ValueError):
            api.build_video_payload("x", steps=51)
        with self.assertRaises(ValueError):
            api.build_video_payload("x", fps=31)
        with self.assertRaises(ValueError):
            api.build_video_payload("x", output_format="avi")
        with self.assertRaises(ValueError):
            api.build_video_payload("x", workers=list("abcdef"))

    def test_dimensions_round_to_multiples_of_16(self):
        p = api.build_video_payload("x", width=830, height=481)
        self.assertEqual((p["params"]["width"], p["params"]["height"]), (832, 480))


class TestVideoClient(unittest.TestCase):
    def test_anonymous_default_key(self):
        self.assertEqual(api.HordeClient(api_key="  ").api_key, api.ANON_KEY)
        self.assertEqual(api.ANON_KEY, "0000000000")

    def test_submit_check_status_use_video_paths(self):
        f = FakeVideoHorde()
        c = video_client(f)
        body = api.build_video_payload("clip", dry_run=False)
        sub = c.submit_video(body)
        self.assertEqual(sub["id"], "vid-1")
        chk = c.check_video("vid-1")
        self.assertTrue(chk["done"])
        st = c.status_video("vid-1")
        self.assertEqual(st["generations"][0]["model"], "Wan 2.1 14B Alpha")
        paths = [(m, p) for m, p, _, _ in f.calls]
        self.assertEqual(paths[0], ("POST", "/v2/generate/video/async"))
        self.assertEqual(paths[1], ("GET", "/v2/generate/video/check/vid-1"))
        self.assertEqual(paths[2], ("GET", "/v2/generate/video/status/vid-1"))
        self.assertEqual(f.calls[0][2]["apikey"], "k")
        self.assertNotIn("/v2/generate/async", [p for _, p, _, _ in f.calls])

    def test_wait_polls_video_check_then_status_once(self):
        f = FakeVideoHorde(checks=[{"done": False, "waiting": 1}, {"done": False, "processing": 1},
                                   {"done": True, "finished": 1}])
        c = video_client(f)
        seen = []
        res = c.wait_for_video_result("vid-1", poll_interval=0.1, on_progress=seen.append)
        paths = [p for _, p, _, _ in f.calls]
        self.assertEqual(paths.count("/v2/generate/video/check/vid-1"), 3)
        self.assertEqual(paths.count("/v2/generate/video/status/vid-1"), 1)
        self.assertEqual(len(seen), 3)
        self.assertEqual(res["generations"][0]["url"], "https://r2.example/clip.webp")
        self.assertGreaterEqual(sum(c.sleeps), 2 * api.MIN_POLL_INTERVAL - 0.01)

    def test_interrupt_cancels_video_request(self):
        f = FakeVideoHorde(checks=[{"done": False}])

        def boom():
            raise api.HordeInterrupted()
        with self.assertRaises(api.HordeInterrupted):
            video_client(f).wait_for_video_result("vid-1", interrupt_check=boom)
        deletes = [(m, p) for m, p, _, _ in f.calls if m == "DELETE"]
        self.assertEqual(deletes, [("DELETE", "/v2/generate/video/status/vid-1")])

    def test_download_raw_webp_sends_no_credentials(self):
        raw = b"RIFF\x00\x00\x00\x00WEBPANIM"
        f = FakeVideoHorde(webp=raw)
        c = video_client(f)
        data = c.fetch_video_generation_bytes({"url": "https://r2.example/clip.webp", "video": "ignored"})
        self.assertEqual(data, raw)
        _, _, headers, _ = f.calls[-1]
        self.assertNotIn("apikey", headers)
        self.assertNotIn("Client-Agent", headers)

    def test_base64_video_payload(self):
        raw = b"RIFFANIMWEBP"
        c = video_client(FakeVideoHorde())
        self.assertEqual(c.fetch_video_generation_bytes({"video": base64.b64encode(raw).decode()}), raw)

    def test_download_rejects_non_https(self):
        with self.assertRaises(api.HordeAPIError):
            video_client(FakeVideoHorde()).download("http://r2.example/clip.webp")
        with self.assertRaises(api.HordeAPIError):
            video_client(FakeVideoHorde()).fetch_video_generation_bytes({"url": "http://r2.example/clip.webp"})

    def test_submit_does_not_retry_post(self):
        n = {"c": 0}

        def t(method, url, h, b, to):
            n["c"] += 1
            return 429, {"retry-after": "1"}, b'{"message":"slow down"}'
        c = api.HordeClient(transport=t, sleep=lambda s: None)
        with self.assertRaises(api.HordeAPIError):
            c.submit_video({"prompt": "x"})
        self.assertEqual(n["c"], 1)


class TestVideoTrustedBaseUrl(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.get(api.TRUSTED_BASE_URL_ENV)
        os.environ.pop(api.TRUSTED_BASE_URL_ENV, None)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(api.TRUSTED_BASE_URL_ENV, None)
        else:
            os.environ[api.TRUSTED_BASE_URL_ENV] = self._saved

    def test_isolated_https_origin_requires_trusted_env(self):
        isolated = "https://video-horde.example/api"
        with self.assertRaises(api.HordeAPIError):
            api.validate_base_url(isolated)
        with self.assertRaises(api.HordeAPIError):
            api.HordeClient(base_url=isolated, transport=FakeVideoHorde())
        os.environ[api.TRUSTED_BASE_URL_ENV] = isolated
        self.assertEqual(api.validate_base_url(isolated), isolated)
        c = api.HordeClient(base_url=isolated, transport=FakeVideoHorde(), api_key="")
        self.assertEqual(c.base_url, isolated)
        self.assertEqual(c.api_key, api.ANON_KEY)
        with self.assertRaises(api.HordeAPIError):
            api.validate_base_url("https://other-video.example/api")

    def test_trusted_origin_still_requires_https_443(self):
        os.environ[api.TRUSTED_BASE_URL_ENV] = "https://video-horde.example/api"
        for bad in ("http://video-horde.example/api", "https://video-horde.example:8443/api",
                    "https://user:pw@video-horde.example/api"):
            with self.assertRaises(api.HordeAPIError, msg=bad):
                api.validate_base_url(bad)


class TestVideoNodeGates(unittest.TestCase):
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

    def _kwargs(self, **extra):
        kw = dict(prompt="a fox", negative_prompt="", model="Wan 2.1 14B Alpha", width=832, height=480,
                  frames=33, fps=16, steps=20, cfg_scale=6.0, sampler_name="uni_pc", shift=5.0, seed=-1,
                  use_lightx2v_lora=False, base_url=api.DEFAULT_BASE_URL)
        kw.update(extra)
        return kw

    def test_registered(self):
        self.assertIn("HordeVideoGenerate", nodes.NODE_CLASS_MAPPINGS)
        self.assertEqual(nodes.NODE_DISPLAY_NAME_MAPPINGS["HordeVideoGenerate"], "Horde Video Generate (remote)")
        spec = nodes.HordeVideoGenerate.INPUT_TYPES()
        self.assertEqual(spec["required"]["model"][1]["default"], "Wan 2.1 14B Alpha")
        self.assertEqual(spec["required"]["width"][1]["default"], 832)
        self.assertEqual(spec["required"]["height"][1]["default"], 480)
        self.assertEqual(spec["required"]["frames"][1]["default"], 33)
        self.assertEqual(spec["required"]["fps"][1]["default"], 16)
        self.assertEqual(spec["optional"]["dry_run"][1]["default"], True)
        self.assertEqual(spec["optional"]["timeout_seconds"][1]["default"], 3600)
        self.assertNotIn("api_key", spec["required"])
        self.assertNotIn("api_key", spec.get("optional", {}))
        self.assertIs(inspect.signature(nodes.HordeVideoGenerate.generate).parameters["dry_run"].default, True)

    def test_real_generation_blocked_without_env_opt_in(self):
        f = FakeVideoHorde()
        with self.assertRaises(api.HordeAPIError) as cm:
            nodes.HordeVideoGenerate().generate(**self._kwargs(dry_run=False, config={"transport": f}))
        self.assertIn(nodes.REAL_GEN_ENV, str(cm.exception))
        self.assertEqual(f.calls, [], "nothing may be sent when real generation is not opted in")

    def test_dry_run_queues_nothing(self):
        f = FakeVideoHorde()
        try:
            frames, mask, fps, info, rid = nodes.HordeVideoGenerate().generate(
                **self._kwargs(dry_run=True, config={"transport": f, "api_key": "k"}))
            meta = json.loads(info)
            self.assertTrue(meta["dry_run"])
            self.assertEqual(meta["estimated_kudos"], 42)
            self.assertEqual(rid, "")
            self.assertEqual(fps, 16)
            arr = frames.numpy() if hasattr(frames, "numpy") else frames
            self.assertEqual(arr.shape[0], 33)
        except ImportError:
            pass  # numpy absent: placeholder tensors cannot be built, but the request was priced
        submits = [c for c in f.calls if c[1].startswith("/v2/generate/video/async")]
        self.assertEqual(len(submits), 1)
        self.assertTrue(submits[0][3]["dry_run"])
        self.assertFalse(any("/check/" in c[1] for c in f.calls))
        self.assertEqual(submits[0][3]["models"], ["Wan 2.1 14B Alpha"])
        self.assertEqual(submits[0][2]["apikey"], "k")

    def test_env_key_used_when_widget_key_absent(self):
        os.environ[nodes.ENV_KEY] = "env-video-key"
        f = FakeVideoHorde()
        try:
            nodes.HordeVideoGenerate().generate(**self._kwargs(dry_run=True, config={"transport": f}))
        except ImportError:
            pass
        submits = [c for c in f.calls if c[1].startswith("/v2/generate/video/async")]
        self.assertEqual(submits[0][2]["apikey"], "env-video-key")

    def test_anonymous_key_when_none_supplied(self):
        f = FakeVideoHorde()
        try:
            nodes.HordeVideoGenerate().generate(**self._kwargs(dry_run=True, config={"transport": f}))
        except ImportError:
            pass
        submits = [c for c in f.calls if c[1].startswith("/v2/generate/video/async")]
        self.assertEqual(submits[0][2]["apikey"], api.ANON_KEY)

    def test_untrusted_base_url_is_refused(self):
        f = FakeVideoHorde()
        with self.assertRaises(api.HordeAPIError):
            nodes.HordeVideoGenerate().generate(
                **self._kwargs(base_url="https://video-horde.example/api", dry_run=True, config={"transport": f}))
        self.assertEqual(f.calls, [])


@unittest.skipUnless(HAVE_IMG, "needs numpy + Pillow")
class TestAnimatedWebpDecode(unittest.TestCase):
    def test_multiframe_shape_and_count(self):
        blob = animated_webp_bytes(frames=4, size=(16, 12), alpha=False)
        self.assertIn(b"ANIM", blob)
        rgb, mask, fps, n, had_alpha = himg.decode_animated_webp(blob)
        self.assertEqual(n, 4)
        self.assertEqual(rgb.shape, (4, 12, 16, 3))
        self.assertEqual(mask.shape, (4, 12, 16))
        self.assertEqual(rgb.dtype, np.float32)
        self.assertFalse(had_alpha)
        self.assertEqual(float(mask.max()), 0.0)
        self.assertGreaterEqual(float(rgb.max()), 0.0)
        self.assertLessEqual(float(rgb.max()), 1.0)
        # Pillow may omit per-frame duration on animated WebP; the node prefers the server fps.
        if fps is not None:
            self.assertGreaterEqual(fps, 1)

    def test_alpha_mask_preserves_transparency(self):
        blob = animated_webp_bytes(frames=3, size=(8, 8), alpha=True)
        rgb, mask, _fps, n, had_alpha = himg.decode_animated_webp(blob)
        self.assertEqual(n, 3)
        self.assertEqual(rgb.shape, (3, 8, 8, 3))
        self.assertTrue(had_alpha)
        self.assertAlmostEqual(float(mask[0, 0, 0]), 0.0, places=2)  # opaque -> mask 0
        self.assertGreater(float(mask[1, 0, 0]), 0.4)  # alpha 128 -> mask ~0.5
        self.assertLess(float(mask[1, 0, 0]), 0.6)
        self.assertGreater(float(mask[2, 0, 0]), 0.4)

    def test_single_frame_webp_still_returns_batch(self):
        buf = io.BytesIO()
        Image.new("RGB", (10, 6), (1, 2, 3)).save(buf, format="WEBP", lossless=True)
        rgb, mask, _fps, n, had_alpha = himg.decode_animated_webp(buf.getvalue())
        self.assertEqual((n, rgb.shape, mask.shape, had_alpha), (1, (1, 6, 10, 3), (1, 6, 10), False))


@unittest.skipUnless(HAVE_IMG, "needs numpy + Pillow")
class TestVideoNodeEndToEnd(unittest.TestCase):
    def setUp(self):
        self._prev_real = os.environ.get(nodes.REAL_GEN_ENV)
        os.environ[nodes.REAL_GEN_ENV] = "1"
        self._prev_trusted = os.environ.get(api.TRUSTED_BASE_URL_ENV)
        os.environ.pop(api.TRUSTED_BASE_URL_ENV, None)

    def tearDown(self):
        if self._prev_real is None:
            os.environ.pop(nodes.REAL_GEN_ENV, None)
        else:
            os.environ[nodes.REAL_GEN_ENV] = self._prev_real
        if self._prev_trusted is None:
            os.environ.pop(api.TRUSTED_BASE_URL_ENV, None)
        else:
            os.environ[api.TRUSTED_BASE_URL_ENV] = self._prev_trusted

    def test_mocked_async_check_status_download_decode(self):
        webp = animated_webp_bytes(frames=3, size=(16, 12), alpha=True)
        f = FakeVideoHorde(checks=[{"done": False, "waiting": 1}, {"done": True, "finished": 1}], webp=webp)
        frames, mask, fps, info, rid = nodes.HordeVideoGenerate().generate(
            prompt="a fox runs", negative_prompt="blurry", model="Wan 2.1 14B Alpha",
            width=832, height=480, frames=33, fps=16, steps=20, cfg_scale=6.0, sampler_name="uni_pc",
            shift=5.0, seed=7, use_lightx2v_lora=False, base_url=api.DEFAULT_BASE_URL, dry_run=False,
            timeout_seconds=60, poll_interval_s=1.0, config={"transport": f, "api_key": "k", "timeout": 5})
        arr = frames.numpy() if hasattr(frames, "numpy") else frames
        marr = mask.numpy() if hasattr(mask, "numpy") else mask
        self.assertEqual(rid, "vid-1")
        self.assertEqual(fps, 16)
        self.assertEqual(arr.shape, (3, 12, 16, 3))
        self.assertEqual(marr.shape, (3, 12, 16))
        self.assertEqual(arr.dtype, np.float32)
        meta = json.loads(info)
        self.assertEqual(meta["request_id"], "vid-1")
        self.assertEqual(meta["frames"], 3)
        self.assertTrue(meta["had_alpha"])
        self.assertEqual(meta["generations"][0]["worker_name"], "wan-box")
        paths = [p for _, p, _, _ in f.calls]
        self.assertIn("/v2/generate/video/async", paths[0])
        self.assertTrue(any(p.startswith("/v2/generate/video/check/") for p in paths))
        self.assertEqual(sum(1 for p in paths if p.startswith("/v2/generate/video/status/")), 1)
        submit = [c for c in f.calls if c[1].startswith("/v2/generate/video/async")][0][3]
        self.assertEqual(submit["negative_prompt"], "blurry")
        self.assertEqual(submit["params"]["seed"], 7)
        self.assertFalse(submit["dry_run"])
        downloads = [c for c in f.calls if str(c[1]).startswith("https://r2.example/")]
        self.assertEqual(len(downloads), 1)
        self.assertNotIn("apikey", downloads[0][2])

    def test_trusted_isolated_base_url_end_to_end(self):
        isolated = "https://video-horde.example/api"
        os.environ[api.TRUSTED_BASE_URL_ENV] = isolated
        webp = animated_webp_bytes(frames=2, size=(16, 16), alpha=False)
        f = FakeVideoHorde(webp=webp)
        frames, _mask, fps, info, rid = nodes.HordeVideoGenerate().generate(
            prompt="clip", negative_prompt="", model="Wan 2.1 14B Alpha", width=832, height=480,
            frames=33, fps=16, steps=20, cfg_scale=6.0, sampler_name="uni_pc", shift=5.0, seed=-1,
            use_lightx2v_lora=True, base_url=isolated, dry_run=False, timeout_seconds=60,
            poll_interval_s=1.0, config={"transport": f})
        arr = frames.numpy() if hasattr(frames, "numpy") else frames
        self.assertEqual(rid, "vid-1")
        self.assertEqual(arr.shape[0], 2)
        self.assertEqual(fps, 16)
        submit = [c for c in f.calls if "/v2/generate/video/async" in c[1]][0]
        self.assertTrue(submit[1].startswith("/v2/generate/video/async") or "video-horde.example" in str(submit))
        self.assertIs(submit[3]["params"]["use_lightx2v_lora"], True)
        self.assertEqual(json.loads(info)["had_alpha"], False)


if __name__ == "__main__":
    unittest.main()
