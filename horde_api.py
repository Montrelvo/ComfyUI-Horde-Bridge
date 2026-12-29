"""Pure-stdlib client + helpers for the AI Horde v2 *image* and *video* APIs.

No ComfyUI, torch, PIL or numpy imports here, so this module is unit-testable anywhere.
Verified against https://aihorde.net/api/swagger.json (AI Horde API v2.6) on 2026-12-13.
Video routes match Montrelvo/AI-Horde `horde/apis/v2/video.py` on main.

Image flow: POST /v2/generate/async -> GET /v2/generate/check/{id} (poll, >=1 s apart)
            -> GET /v2/generate/status/{id} (once, when done; rate limited to 10/min).
Video flow: POST /v2/generate/video/async -> GET /v2/generate/video/check/{id}
            -> GET /v2/generate/video/status/{id} (once, when done).
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

NODE_VERSION = "0.1.0"
DEFAULT_BASE_URL = "https://aihorde.net/api"  # swagger basePath is "/api"; paths below start with /v2
ANON_KEY = "0000000000"
# Hosts that may receive the `apikey` header. An extra origin can be trusted explicitly via the
# AI_HORDE_TRUSTED_BASE_URL environment variable (never via workflow JSON alone).
OFFICIAL_API_HOSTS = ("aihorde.net", "stablehorde.net")
TRUSTED_BASE_URL_ENV = "AI_HORDE_TRUSTED_BASE_URL"


def validate_base_url(base_url: str, trusted_env: Optional[str] = None) -> str:
    """Return a normalized base URL if it is an official HTTPS AI Horde origin (or the explicitly trusted one)."""
    import os
    url = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password or parts.query or parts.fragment:
        raise HordeAPIError(f"refusing base_url {url!r}: only https:// AI Horde origins without credentials are allowed")
    if parts.port not in (None, 443):
        raise HordeAPIError(f"refusing base_url {url!r}: non-standard port")
    if any(host == h or host.endswith("." + h) for h in OFFICIAL_API_HOSTS):
        return url
    trusted = (trusted_env if trusted_env is not None else os.environ.get(TRUSTED_BASE_URL_ENV, "")).strip().rstrip("/")
    if trusted and url == trusted and urllib.parse.urlsplit(trusted).scheme == "https":
        return url
    raise HordeAPIError(f"refusing base_url {url!r}: not an official AI Horde host ({', '.join(OFFICIAL_API_HOSTS)}). "
                        f"Set {TRUSTED_BASE_URL_ENV} to trust a different https origin explicitly.")
USER_AGENT = f"comfyui-ai-horde-workers/{NODE_VERSION}"
MIN_POLL_INTERVAL = 1.0  # Horde integration docs: poll check at most once a second
MAX_WORKERS_PER_REQUEST = 5  # swagger: "Specify up to 5 workers ..."

# Enumerations copied from the live swagger (GenerationInputStable / ModelGenerationInputStable).
SOURCE_PROCESSING = ("img2img", "inpainting", "outpainting", "remix")  # NOTE: "txt2img" is NOT valid; omit the field.
SAMPLERS = (
    "k_euler_a", "k_euler", "k_dpmpp_2m", "k_dpmpp_sde", "k_dpmpp_2s_a", "k_lms", "k_heun", "k_dpm_2",
    "k_dpm_2_a", "k_dpm_fast", "k_dpm_adaptive", "DDIM", "lcm", "dpmsolver", "uni_pc", "uni_pc_bh2",
    "ddpm", "deis", "ipndm", "ipndm_v", "er_sde", "sa_solver", "sa_solver_pece", "seeds_2", "seeds_3",
    "res_multistep", "res_multistep_ancestral", "gradient_estimation", "dpmpp_2m_sde", "dpmpp_3m_sde",
    "dpmpp_2m_sde_heun", "heunpp2",
)
CONTROL_TYPES = (
    "canny", "hed", "depth", "mlsd", "openpose", "normal", "scribble", "fakescribbles", "seg", "binary",
    "standard_lineart", "lineart", "lineart_anime", "lineart_anime_denoise", "pidinet", "scribble_xdog",
    "scribble_pidinet", "teed", "pyracanny", "midas_depth", "zoe_depth", "depth_anything",
    "depth_anything_v2", "normal_bae", "oneformer_ade20k", "oneformer_coco", "color", "shuffle",
    "recolor_luminance", "recolor_intensity", "tile", "tile_ttplanet_guided", "tile_ttplanet_simple", "hough",
)
POST_PROCESSORS = (
    "GFPGAN", "RealESRGAN_x4plus", "RealESRGAN_x2plus", "RealESRGAN_x4plus_anime_6B", "NMKD_Siax",
    "4x_AnimeSharp", "CodeFormers", "strip_background", "4xNomos8kSC", "4xLSDIRplus",
    "4xNomosWebPhoto_RealPLKSR", "4xNomos2_realplksr_dysample", "4xNomos2_hq_dat2",
    "2xModernSpanimationV1", "GFPGANv1.3", "RestoreFormer",
)

# Isolated video Horde defaults (horde/video.py on Montrelvo/AI-Horde main).
DEFAULT_VIDEO_MODEL = "Wan 2.1 14B Alpha"
DEFAULT_VIDEO_MODELS = (DEFAULT_VIDEO_MODEL,)
DEFAULT_VIDEO_WIDTH = 832
DEFAULT_VIDEO_HEIGHT = 480
DEFAULT_VIDEO_FRAMES = 33
DEFAULT_VIDEO_FPS = 16
DEFAULT_VIDEO_STEPS = 20
DEFAULT_VIDEO_CFG_SCALE = 6.0
DEFAULT_VIDEO_SAMPLER = "uni_pc"
DEFAULT_VIDEO_SHIFT = 5.0
DEFAULT_VIDEO_OUTPUT_FORMAT = "animated_webp"
VIDEO_OUTPUT_FORMATS = ("animated_webp", "webp", "mp4", "webm")
MAX_VIDEO_WIDTH = 1280
MAX_VIDEO_HEIGHT = 1280
MAX_VIDEO_FRAMES = 81
MAX_VIDEO_STEPS = 50
MIN_VIDEO_DIMENSION = 16
MIN_VIDEO_FPS = 1
MAX_VIDEO_FPS = 30


class HordeAPIError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None, rc: Optional[str] = None,
                 retry_after: Optional[float] = None, payload: Any = None):
        super().__init__(message)
        self.status, self.rc, self.retry_after, self.payload = status, rc, retry_after, payload


class HordeTimeout(HordeAPIError):
    pass


class HordeInterrupted(Exception):
    """Raised by the caller-supplied interrupt hook (ComfyUI cancel button)."""


# ---------------------------------------------------------------- transport
Transport = Callable[[str, str, Dict[str, str], Optional[bytes], float], Tuple[int, Dict[str, str], bytes]]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would replay the request (including the `apikey` header) to the
    redirect target, which could leak a community key to another host. 3xx responses are returned as-is
    and rejected by HordeClient.request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def urllib_transport(method: str, url: str, headers: Dict[str, str], body: Optional[bytes],
                     timeout: float) -> Tuple[int, Dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:  # non-2xx (incl. un-followed 3xx) still carries a body
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read()


def make_client_agent(contact: str = "unset", name: str = "comfyui-ai-horde-workers",
                      version: str = NODE_VERSION) -> str:
    """Horde format is <client name>:<version>:<contact>."""
    clean = lambda s: re.sub(r"[\s]+", "_", str(s).strip()) or "unset"  # noqa: E731
    return f"{clean(name)}:{clean(version)}:{clean(contact)}"


# ------------------------------------------------------------------- client
class HordeClient:
    def __init__(self, api_key: Optional[str] = None, client_agent: Optional[str] = None,
                 base_url: str = DEFAULT_BASE_URL, timeout: float = 30.0,
                 transport: Optional[Transport] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic):
        self.api_key = (api_key or "").strip() or ANON_KEY
        self.client_agent = client_agent or make_client_agent()
        self.base_url = validate_base_url(base_url)
        self.timeout = timeout
        self.transport = transport or urllib_transport
        self._sleep, self._monotonic = sleep, monotonic

    # -- plumbing
    def _headers(self, with_body: bool = False) -> Dict[str, str]:
        h = {"apikey": self.api_key, "Client-Agent": self.client_agent, "Accept": "application/json",
             # urllib's default UA gets HTTP 403 from aihorde.net's edge, so always send our own.
             "User-Agent": USER_AGENT}
        if with_body:
            h["Content-Type"] = "application/json"
        return h

    def request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                body: Optional[Dict[str, Any]] = None, retries: int = 0) -> Any:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        data = json.dumps(body).encode() if body is not None else None
        attempt = 0
        while True:
            try:
                status, headers, raw = self.transport(method, url, self._headers(data is not None), data, self.timeout)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                if attempt < retries:
                    attempt += 1
                    self._sleep(min(2 ** attempt, 8))
                    continue
                raise HordeAPIError(f"network error talking to AI Horde: {exc}") from exc
            retry_after = _float(headers.get("retry-after"))
            if status in (429, 500, 502, 503, 504) and attempt < retries:
                attempt += 1
                self._sleep(min(retry_after or 2 ** attempt, 15))
                continue
            payload: Any = None
            if raw:
                try:
                    payload = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    payload = raw[:300].decode("utf-8", "replace")
            if 300 <= status < 400:
                raise HordeAPIError(f"AI Horde {method} {path} -> HTTP {status} redirect to "
                                    f"{headers.get('location', '?')!r}; redirects are not followed so the apikey "
                                    "header cannot leak to another host", status=status, payload=payload)
            if 200 <= status < 300:
                return payload
            msg = payload.get("message") if isinstance(payload, dict) else str(payload)
            rc = payload.get("rc") if isinstance(payload, dict) else None
            raise HordeAPIError(f"AI Horde {method} {path} -> HTTP {status}: {msg} (rc={rc})",
                                status=status, rc=rc, retry_after=retry_after, payload=payload)

    # -- read-only discovery
    def heartbeat(self) -> Any:
        return self.request("GET", "/v2/status/heartbeat", retries=1)

    def find_user(self) -> Any:
        return self.request("GET", "/v2/find_user")

    def list_workers(self, worker_type: str = "image", name: Optional[str] = None) -> List[Dict[str, Any]]:
        """GET /v2/workers - only workers that checked in within the last 5 minutes."""
        return self.request("GET", "/v2/workers", {"type": worker_type, "name": name}, retries=2)

    def list_models(self, model_type: str = "image", min_count: Optional[int] = None,
                    model_state: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.request("GET", "/v2/status/models",
                            {"type": model_type, "min_count": min_count, "model_state": model_state}, retries=2)

    # -- generation
    def submit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """POST /v2/generate/async. With payload['dry_run']=True returns the kudos cost without queueing."""
        return self.request("POST", "/v2/generate/async", body=payload)

    def check(self, request_id: str) -> Dict[str, Any]:
        return self.request("GET", f"/v2/generate/check/{request_id}", retries=2)

    def status(self, request_id: str) -> Dict[str, Any]:
        return self.request("GET", f"/v2/generate/status/{request_id}", retries=2)

    def cancel(self, request_id: str) -> Dict[str, Any]:
        """DELETE /v2/generate/status/{id} - returns images generated so far."""
        return self.request("DELETE", f"/v2/generate/status/{request_id}")

    # -- video generation (isolated Horde: /v2/generate/video/*)
    def submit_video(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """POST /v2/generate/video/async. dry_run=True returns kudos without queueing."""
        return self.request("POST", "/v2/generate/video/async", body=payload)

    def check_video(self, request_id: str) -> Dict[str, Any]:
        return self.request("GET", f"/v2/generate/video/check/{request_id}", retries=2)

    def status_video(self, request_id: str) -> Dict[str, Any]:
        return self.request("GET", f"/v2/generate/video/status/{request_id}", retries=2)

    def cancel_video(self, request_id: str) -> Dict[str, Any]:
        """DELETE /v2/generate/video/status/{id} - cancel an unfinished video request."""
        return self.request("DELETE", f"/v2/generate/video/status/{request_id}")

    def download(self, url: str) -> bytes:
        """Fetch an r2 result URL. Deliberately sends NO apikey / Client-Agent to the third-party host."""
        if not url.startswith("https://"):
            raise HordeAPIError(f"refusing to download a non-https result URL: {url[:80]}")
        status, _, raw = self.transport("GET", url, {"Accept": "*/*", "User-Agent": USER_AGENT}, None, max(self.timeout, 60.0))
        if 300 <= status < 400:
            raise HordeAPIError(f"download failed: HTTP {status} redirect not followed", status=status)
        if status != 200:
            raise HordeAPIError(f"download failed: HTTP {status} for {url[:80]}", status=status)
        return raw

    def _nap(self, seconds: float, interrupt_check: Optional[Callable[[], None]]) -> None:
        end = self._monotonic() + seconds
        while True:
            if interrupt_check:
                interrupt_check()
            left = end - self._monotonic()
            if left <= 0:
                return
            self._sleep(min(0.25, left))

    def wait_for_result(self, request_id: str, *, timeout: float = 900.0, poll_interval: float = 2.0,
                        interrupt_check: Optional[Callable[[], None]] = None,
                        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
                        impossible_polls: int = 3,
                        check: Optional[Callable[[str], Dict[str, Any]]] = None,
                        status: Optional[Callable[[str], Dict[str, Any]]] = None,
                        cancel: Optional[Callable[[str], Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Poll /check until done, then fetch /status once. Cancels the remote request on any failure."""
        check_fn = check or self.check
        status_fn = status or self.status
        cancel_fn = cancel or self.cancel
        poll_interval = max(MIN_POLL_INTERVAL, poll_interval)
        deadline = self._monotonic() + timeout
        impossible = 0
        try:
            while True:
                if interrupt_check:
                    interrupt_check()
                chk = check_fn(request_id)
                if on_progress:
                    on_progress(chk)
                if chk.get("faulted"):
                    raise HordeAPIError(f"Horde request {request_id} faulted (server-side error)")
                if chk.get("done"):
                    break
                impossible = impossible + 1 if chk.get("is_possible") is False else 0
                if impossible >= impossible_polls:
                    raise HordeAPIError(
                        "No currently online worker can serve this request (is_possible=false). Relax worker/model/"
                        "LoRA/ControlNet/size constraints, or enable slow_workers / allow_downgrade.")
                if self._monotonic() >= deadline:
                    raise HordeTimeout(f"Timed out after {timeout:.0f}s waiting for Horde request {request_id}")
                self._nap(poll_interval, interrupt_check)
            return status_fn(request_id)
        except BaseException:
            try:
                cancel_fn(request_id)
            except Exception:  # best effort; request also expires server-side
                pass
            raise

    def wait_for_video_result(self, request_id: str, *, timeout: float = 3600.0, poll_interval: float = 2.0,
                              interrupt_check: Optional[Callable[[], None]] = None,
                              on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
                              impossible_polls: int = 3) -> Dict[str, Any]:
        """Poll /v2/generate/video/check until done, then fetch /status once."""
        return self.wait_for_result(
            request_id, timeout=timeout, poll_interval=poll_interval, interrupt_check=interrupt_check,
            on_progress=on_progress, impossible_polls=impossible_polls,
            check=self.check_video, status=self.status_video, cancel=self.cancel_video)

    def fetch_generation_bytes(self, generation: Dict[str, Any]) -> bytes:
        """Generation.img is either a URL (r2=true) or a base64 webp string."""
        img = generation.get("img") or ""
        if img.startswith(("http://", "https://")):
            return self.download(img)
        if img.startswith("data:") and "," in img:
            img = img.split(",", 1)[1]
        return base64.b64decode(img)

    def fetch_video_generation_bytes(self, generation: Dict[str, Any]) -> bytes:
        """VideoGeneration.video / .url is a download URL (r2=true) or a base64 animated WebP payload."""
        payload = generation.get("url") or generation.get("video") or generation.get("img") or ""
        if isinstance(payload, bytes):
            return payload
        payload = str(payload)
        if payload.startswith(("http://", "https://")):
            return self.download(payload)
        if payload.startswith("data:") and "," in payload:
            payload = payload.split(",", 1)[1]
        return base64.b64decode(payload)


def _float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------ worker helpers
def parse_performance(text: Any) -> float:
    """'1.0 megapixelsteps per second' -> 1.0 (0.0 if unparsable)."""
    m = re.search(r"[\d.]+", str(text or ""))
    try:
        return float(m.group(0)) if m else 0.0
    except ValueError:
        return 0.0


def summarize_worker(w: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten a WorkerDetails object into the fields node users care about."""
    return {
        "id": w.get("id"), "name": w.get("name"), "online": bool(w.get("online")),
        "maintenance": bool(w.get("maintenance_mode")), "trusted": bool(w.get("trusted")),
        "flagged": bool(w.get("flagged")), "nsfw": bool(w.get("nsfw")),
        "models": list(w.get("models") or []), "threads": w.get("threads", 0),
        "performance": parse_performance(w.get("performance")), "performance_text": w.get("performance"),
        "uptime_s": w.get("uptime", 0), "requests_fulfilled": w.get("requests_fulfilled", 0),
        "kudos_rewards": w.get("kudos_rewards", 0), "max_pixels": w.get("max_pixels", 0),
        "bridge_agent": w.get("bridge_agent"),
        "img2img": bool(w.get("img2img")), "inpainting": bool(w.get("painting")),
        "post_processing": bool(w.get("post-processing")), "lora": bool(w.get("lora")),
        "controlnet": bool(w.get("controlnet")), "extended_controlnet": bool(w.get("extended_controlnet")),
        "sdxl_controlnet": bool(w.get("sdxl_controlnet")),
        "team": (w.get("team") or {}).get("name"), "info": w.get("info"),
    }


def filter_workers(workers: Iterable[Dict[str, Any]], *, online_only: bool = True,
                   exclude_maintenance: bool = True, exclude_flagged: bool = True,
                   require_img2img: bool = False, require_inpainting: bool = False,
                   require_lora: bool = False, require_controlnet: bool = False,
                   require_post_processing: bool = False, require_nsfw: bool = False,
                   trusted_only: bool = False, model_contains: str = "", name_contains: str = "",
                   bridge_contains: str = "", min_max_pixels: int = 0,
                   min_performance: float = 0.0) -> List[Dict[str, Any]]:
    """Filter *summaries* (see summarize_worker). Pure function - easy to test."""
    mc, nc, bc = model_contains.strip().lower(), name_contains.strip().lower(), bridge_contains.strip().lower()
    out = []
    for w in workers:
        if online_only and not w["online"]:
            continue
        if exclude_maintenance and w["maintenance"]:
            continue
        if exclude_flagged and w["flagged"]:
            continue
        if require_img2img and not w["img2img"]:
            continue
        if require_inpainting and not w["inpainting"]:
            continue
        if require_lora and not w["lora"]:
            continue
        if require_controlnet and not w["controlnet"]:
            continue
        if require_post_processing and not w["post_processing"]:
            continue
        if require_nsfw and not w["nsfw"]:
            continue
        if trusted_only and not w["trusted"]:
            continue
        if mc and not any(mc in m.lower() for m in w["models"]):
            continue
        if nc and nc not in (w["name"] or "").lower():
            continue
        if bc and bc not in (w["bridge_agent"] or "").lower():
            continue
        if w["max_pixels"] < min_max_pixels or w["performance"] < min_performance:
            continue
        out.append(w)
    return out


SORT_KEYS = ("performance", "kudos_rewards", "requests_fulfilled", "uptime_s", "threads", "max_pixels", "name")


def sort_workers(workers: Sequence[Dict[str, Any]], sort_by: str = "performance",
                 descending: bool = True) -> List[Dict[str, Any]]:
    if sort_by not in SORT_KEYS:
        raise ValueError(f"sort_by must be one of {SORT_KEYS}")
    return sorted(workers, key=lambda w: (w.get(sort_by) or (0 if sort_by != "name" else "")), reverse=descending)


def union_models(workers: Iterable[Dict[str, Any]]) -> List[str]:
    seen: Dict[str, None] = {}
    for w in workers:
        for m in w.get("models", []):
            seen.setdefault(m, None)
    return list(seen)


# ----------------------------------------------------------- payload builder
def _round64(v: int, lo: int = 64, hi: int = 3072) -> int:
    """Swagger allows 64..3072; multiples of 64 are the safe convention for SD (precaution, not documented)."""
    return max(lo, min(hi, int(round(int(v) / 64.0)) * 64))


def parse_csv(text: str) -> List[str]:
    return [t.strip() for t in re.split(r"[,\n]", text or "") if t.strip()]


def build_payload(prompt: str, negative_prompt: str = "", *, models: Optional[Sequence[str]] = None,
                  workers: Optional[Sequence[str]] = None, worker_blacklist: bool = False,
                  width: int = 512, height: int = 512, steps: int = 30, cfg_scale: float = 7.5,
                  sampler_name: str = "k_euler_a", karras: bool = True, seed: Optional[int] = None,
                  n: int = 1, clip_skip: Optional[int] = None, denoising_strength: Optional[float] = None,
                  hires_fix: bool = False, post_processing: Optional[Sequence[str]] = None,
                  loras: Optional[Sequence[Dict[str, Any]]] = None, tis: Optional[Sequence[Dict[str, Any]]] = None,
                  source_image_b64: Optional[str] = None, source_mask_b64: Optional[str] = None,
                  source_processing: Optional[str] = None, control_type: Optional[str] = None,
                  control_strength: Optional[float] = None, image_is_control: bool = False,
                  return_control_map: bool = False, nsfw: bool = False, censor_nsfw: bool = False,
                  trusted_workers: bool = False, slow_workers: bool = True, extra_slow_workers: bool = False,
                  allow_downgrade: bool = False, validated_backends: bool = True, shared: bool = False,
                  r2: bool = True, replacement_filter: bool = True, dry_run: bool = False,
                  extra_params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build a GenerationInputStable body. Only documented fields are emitted."""
    if source_processing and source_processing not in SOURCE_PROCESSING:
        raise ValueError(f"source_processing must be one of {SOURCE_PROCESSING} (omit it for txt2img)")
    if source_processing and not source_image_b64:
        raise ValueError(f"source_processing={source_processing!r} needs a source image")
    if workers and len(workers) > MAX_WORKERS_PER_REQUEST:
        raise ValueError(f"AI Horde accepts up to {MAX_WORKERS_PER_REQUEST} workers per request")
    if control_type and control_type not in CONTROL_TYPES:
        raise ValueError(f"unknown control_type {control_type!r}")
    pp = list(post_processing or [])
    bad = [p for p in pp if p not in POST_PROCESSORS]
    if bad:
        raise ValueError(f"unknown post_processing entries: {bad}")

    full_prompt = f"{prompt} ### {negative_prompt}" if negative_prompt.strip() else prompt
    params: Dict[str, Any] = {
        "sampler_name": sampler_name, "cfg_scale": float(cfg_scale), "steps": int(steps),
        "width": _round64(width), "height": _round64(height), "karras": bool(karras), "n": int(n),
    }
    if seed is not None and seed >= 0:
        params["seed"] = str(seed)  # swagger: seed is a string
    if clip_skip:
        params["clip_skip"] = int(clip_skip)
    if hires_fix:
        params["hires_fix"] = True
    if denoising_strength is not None and source_image_b64:
        params["denoising_strength"] = float(denoising_strength)
    if pp:
        params["post_processing"] = pp
    if loras:
        params["loras"] = list(loras)
    if tis:
        params["tis"] = list(tis)
    if control_type:
        params["control_type"] = control_type
        # control_strength is kept for backward compatibility but intentionally ignored:
        # currently online AI Horde ControlNet workers reject requests that carry an
        # explicit control_strength (is_possible=false). Omitting it uses the worker default.
        if image_is_control:
            params["image_is_control"] = True
        if return_control_map:
            params["return_control_map"] = True
    if extra_params:
        params.update(extra_params)

    body: Dict[str, Any] = {
        "prompt": full_prompt, "params": params, "nsfw": bool(nsfw), "censor_nsfw": bool(censor_nsfw),
        "trusted_workers": bool(trusted_workers), "slow_workers": bool(slow_workers),
        "extra_slow_workers": bool(extra_slow_workers), "validated_backends": bool(validated_backends),
        "allow_downgrade": bool(allow_downgrade), "shared": bool(shared), "r2": bool(r2),
        "replacement_filter": bool(replacement_filter), "dry_run": bool(dry_run),
    }
    if models:
        body["models"] = list(models)
    if workers:
        body["workers"] = list(workers)
        body["worker_blacklist"] = bool(worker_blacklist)
    if source_image_b64:
        body["source_image"] = source_image_b64
        body["source_processing"] = source_processing or "img2img"
        if source_mask_b64:
            body["source_mask"] = source_mask_b64
    return body


def _round16(v: int, lo: int = MIN_VIDEO_DIMENSION, hi: int = MAX_VIDEO_WIDTH) -> int:
    """Video width/height must be multiples of 16 and at least 16 pixels."""
    return max(lo, min(hi, int(round(int(v) / 16.0)) * 16))


def build_video_payload(prompt: str, negative_prompt: str = "", *, model: str = DEFAULT_VIDEO_MODEL,
                        models: Optional[Sequence[str]] = None, workers: Optional[Sequence[str]] = None,
                        worker_blacklist: bool = False, width: int = DEFAULT_VIDEO_WIDTH,
                        height: int = DEFAULT_VIDEO_HEIGHT, frames: int = DEFAULT_VIDEO_FRAMES,
                        fps: int = DEFAULT_VIDEO_FPS, steps: int = DEFAULT_VIDEO_STEPS,
                        cfg_scale: float = DEFAULT_VIDEO_CFG_SCALE, sampler_name: str = DEFAULT_VIDEO_SAMPLER,
                        shift: float = DEFAULT_VIDEO_SHIFT, seed: Optional[int] = None,
                        use_lightx2v_lora: bool = False, output_format: str = DEFAULT_VIDEO_OUTPUT_FORMAT,
                        nsfw: bool = False, trusted_workers: bool = False, slow_workers: bool = True,
                        extra_slow_workers: bool = False, r2: bool = True, dry_run: bool = False,
                        extra_params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build a POST /v2/generate/video/async body matching the isolated Horde video contract."""
    chosen = list(models) if models else ([model.strip()] if (model or "").strip() else list(DEFAULT_VIDEO_MODELS))
    if not chosen:
        chosen = list(DEFAULT_VIDEO_MODELS)
    if workers and len(workers) > MAX_WORKERS_PER_REQUEST:
        raise ValueError(f"AI Horde accepts up to {MAX_WORKERS_PER_REQUEST} workers per request")
    width_i = _round16(width, hi=MAX_VIDEO_WIDTH)
    height_i = _round16(height, hi=MAX_VIDEO_HEIGHT)
    frames_i, fps_i, steps_i = int(frames), int(fps), int(steps)
    if width_i < MIN_VIDEO_DIMENSION or height_i < MIN_VIDEO_DIMENSION:
        raise ValueError("Video width and height must be at least 16 pixels")
    if width_i > MAX_VIDEO_WIDTH or height_i > MAX_VIDEO_HEIGHT:
        raise ValueError(f"Video width and height cannot exceed {MAX_VIDEO_WIDTH}x{MAX_VIDEO_HEIGHT}")
    if width_i % 16 or height_i % 16:
        raise ValueError("Video width and height must be multiples of 16")
    if frames_i < 1 or frames_i > MAX_VIDEO_FRAMES:
        raise ValueError(f"Video frames must be between 1 and {MAX_VIDEO_FRAMES}")
    if steps_i < 1 or steps_i > MAX_VIDEO_STEPS:
        raise ValueError(f"Video steps must be between 1 and {MAX_VIDEO_STEPS}")
    if fps_i < MIN_VIDEO_FPS or fps_i > MAX_VIDEO_FPS:
        raise ValueError("Video fps must be between 1 and 30")
    fmt = str(output_format or DEFAULT_VIDEO_OUTPUT_FORMAT).strip().lower()
    if fmt not in VIDEO_OUTPUT_FORMATS:
        raise ValueError(f"Unsupported video output_format {output_format!r}")

    params: Dict[str, Any] = {
        "width": width_i, "height": height_i, "frames": frames_i, "length": frames_i, "fps": fps_i,
        "steps": steps_i, "cfg_scale": float(cfg_scale), "sampler_name": str(sampler_name),
        "shift": float(shift), "use_lightx2v_lora": bool(use_lightx2v_lora), "output_format": fmt,
    }
    if seed is not None and int(seed) >= 0:
        params["seed"] = int(seed)
    if extra_params:
        params.update(extra_params)

    body: Dict[str, Any] = {
        "prompt": prompt, "params": params, "models": chosen, "nsfw": bool(nsfw),
        "trusted_workers": bool(trusted_workers), "slow_workers": bool(slow_workers),
        "extra_slow_workers": bool(extra_slow_workers), "r2": bool(r2), "dry_run": bool(dry_run),
    }
    if (negative_prompt or "").strip():
        body["negative_prompt"] = negative_prompt
    if workers:
        body["workers"] = list(workers)
        body["worker_blacklist"] = bool(worker_blacklist)
    return body
