"""ComfyUI nodes: AI Horde worker discovery + remote generation stage.

Node graph pattern ("hybrid"): ComfyUI does everything local (prompt logic, preprocessors, masks, compositing,
upscaling, SaveImage) and the Horde Generate node is a drop-in remote compute stage returning a normal IMAGE.
Remote workers only run the fixed Horde payload schema - they do NOT execute arbitrary ComfyUI workflow JSON.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

try:  # loaded by ComfyUI as a package
    from .horde_api import (ANON_KEY, CONTROL_TYPES, DEFAULT_BASE_URL, DEFAULT_VIDEO_CFG_SCALE,
                            DEFAULT_VIDEO_FPS, DEFAULT_VIDEO_FRAMES, DEFAULT_VIDEO_HEIGHT,
                            DEFAULT_VIDEO_MODEL, DEFAULT_VIDEO_SAMPLER, DEFAULT_VIDEO_SHIFT,
                            DEFAULT_VIDEO_STEPS, DEFAULT_VIDEO_WIDTH, MAX_VIDEO_FRAMES, MAX_VIDEO_HEIGHT,
                            MAX_VIDEO_STEPS, MAX_VIDEO_WIDTH, MAX_WORKERS_PER_REQUEST, MIN_VIDEO_DIMENSION,
                            POST_PROCESSORS, SAMPLERS, SORT_KEYS, HordeAPIError, HordeClient,
                            HordeInterrupted, build_payload, build_video_payload, filter_workers,
                            make_client_agent, parse_csv, sort_workers, summarize_worker, union_models,
                            validate_base_url)
    from . import horde_images as himg
except ImportError:  # imported as top-level modules (tests)
    from horde_api import (ANON_KEY, CONTROL_TYPES, DEFAULT_BASE_URL, DEFAULT_VIDEO_CFG_SCALE,  # type: ignore
                           DEFAULT_VIDEO_FPS, DEFAULT_VIDEO_FRAMES, DEFAULT_VIDEO_HEIGHT,
                           DEFAULT_VIDEO_MODEL, DEFAULT_VIDEO_SAMPLER, DEFAULT_VIDEO_SHIFT,
                           DEFAULT_VIDEO_STEPS, DEFAULT_VIDEO_WIDTH, MAX_VIDEO_FRAMES, MAX_VIDEO_HEIGHT,
                           MAX_VIDEO_STEPS, MAX_VIDEO_WIDTH, MAX_WORKERS_PER_REQUEST, MIN_VIDEO_DIMENSION,
                           POST_PROCESSORS, SAMPLERS, SORT_KEYS, HordeAPIError, HordeClient,
                           HordeInterrupted, build_payload, build_video_payload, filter_workers,
                           make_client_agent, parse_csv, sort_workers, summarize_worker, union_models,
                            validate_base_url)
    import horde_images as himg  # type: ignore

CATEGORY = "AI Horde"
ENV_KEY = "AI_HORDE_API_KEY"
# Real (kudos-spending) generation stays OFF unless the operator sets this env var to 1/true/yes.
# dry_run=False on the node alone is not enough; see docs/ACCEPTANCE.md gate A06.
REAL_GEN_ENV = "AI_HORDE_ALLOW_REAL_GENERATION"


def real_generation_allowed() -> bool:
    return os.environ.get(REAL_GEN_ENV, "").strip().lower() in ("1", "true", "yes")


# ------------------------------------------------------------------ helpers
def client_from_config(cfg: Dict[str, Any]) -> HordeClient:
    return HordeClient(api_key=cfg.get("api_key"), client_agent=cfg.get("client_agent"),
                       base_url=cfg.get("base_url") or DEFAULT_BASE_URL, timeout=cfg.get("timeout", 30.0),
                       transport=cfg.get("transport"))  # 'transport' is only set by tests


def _comfy_interrupt_check():
    """Return a callable that raises when the user presses ComfyUI's cancel button (None outside ComfyUI)."""
    try:
        import comfy.model_management as mm  # type: ignore
        return mm.throw_exception_if_processing_interrupted
    except Exception:
        return None


def _comfy_progress(total: int = 100):
    try:
        import comfy.utils  # type: ignore
        pbar = comfy.utils.ProgressBar(total)
    except Exception:
        return None

    def cb(chk: Dict[str, Any]) -> None:
        done, proc, wait = chk.get("finished", 0), chk.get("processing", 0), chk.get("waiting", 0)
        denom = done + proc + wait
        pbar.update_absolute(int(total * done / denom) if denom else 0)
    return cb


# -------------------------------------------------------------- config node
class HordeConfig:
    CATEGORY = CATEGORY + "/Setup"
    FUNCTION = "build"
    RETURN_TYPES = ("HORDE_CONFIG",)
    RETURN_NAMES = ("config",)

    @classmethod
    def INPUT_TYPES(cls):
        # No api_key widget: anything typed into a widget is serialized into the workflow JSON (A08).
        # The key comes only from the AI_HORDE_API_KEY environment variable, else the anonymous key.
        return {"required": {}, "optional": {
            "contact": ("STRING", {"default": "unset", "tooltip": "Goes in the Client-Agent header (name:version:contact)."}),
            "base_url": ("STRING", {"default": DEFAULT_BASE_URL, "tooltip": "Official https AI Horde origin only "
                                     "(aihorde.net / stablehorde.net); other origins need AI_HORDE_TRUSTED_BASE_URL."}),
            "timeout_s": ("FLOAT", {"default": 30.0, "min": 5.0, "max": 300.0, "step": 1.0}),
        }}

    def build(self, contact: str = "unset", base_url: str = DEFAULT_BASE_URL, timeout_s: float = 30.0,
              api_key: str = ""):
        # `api_key` is accepted only so prompts saved by older versions still execute; its value is IGNORED.
        key = os.environ.get(ENV_KEY, "").strip() or ANON_KEY
        return ({"api_key": key, "client_agent": make_client_agent(contact),
                 "base_url": validate_base_url(base_url), "timeout": timeout_s},)


# Shared by HordeWorkerDiscovery.run and GET /horde/workers so the refresh route cannot drift.
DISCOVERY_LIMIT_DEFAULT = 25
DISCOVERY_LIMIT_MIN = 1
DISCOVERY_LIMIT_MAX = 500
DISCOVERY_MIN_MAX_PIXELS_MAX = 9437184 * 4


def apply_discovery_filters(raw_workers, *, require_img2img=False, require_inpainting=False,
                            require_lora=False, require_controlnet=False, require_post_processing=False,
                            trusted_only=False, model_contains="", name_contains="", min_max_pixels=0,
                            sort_by="performance", limit=DISCOVERY_LIMIT_DEFAULT):
    """Filter, sort and cap summarized image workers. Same pipeline as HordeWorkerDiscovery."""
    found = filter_workers([summarize_worker(w) for w in raw_workers],
                           require_img2img=bool(require_img2img), require_inpainting=bool(require_inpainting),
                           require_lora=bool(require_lora), require_controlnet=bool(require_controlnet),
                           require_post_processing=bool(require_post_processing), trusted_only=bool(trusted_only),
                           model_contains=model_contains or "", name_contains=name_contains or "",
                           min_max_pixels=int(min_max_pixels or 0))
    return sort_workers(found, sort_by)[: int(limit)]


def _query_truthy(query: Dict[str, str], *keys: str) -> bool:
    for key in keys:
        if str(query.get(key, "")).strip().lower() in ("1", "true", "yes"):
            return True
    return False


def _query_first(query: Dict[str, str], *keys: str, default: str = "") -> str:
    for key in keys:
        if key in query and query.get(key) is not None:
            return str(query.get(key))
    return default


def parse_route_limit(raw: Any, default: int = DISCOVERY_LIMIT_DEFAULT) -> int:
    """Clamp GET /horde/workers `limit` to the HordeWorkerDiscovery widget bounds (1..500)."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(DISCOVERY_LIMIT_MIN, min(DISCOVERY_LIMIT_MAX, value))


def parse_route_min_max_pixels(raw: Any, default: int = 0) -> int:
    """Clamp `min_max_pixels` to the discovery widget bounds (0 .. 9437184*4)."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(0, min(DISCOVERY_MIN_MAX_PIXELS_MAX, value))


# ------------------------------------------------------------ discovery nodes
class HordeModelList:
    CATEGORY = CATEGORY + "/Discovery"
    FUNCTION = "run"
    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("model_names", "report_json")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"config": ("HORDE_CONFIG",)}, "optional": {
            "name_contains": ("STRING", {"default": ""}),
            "min_workers": ("INT", {"default": 1, "min": 1, "max": 100}),
            "sort_by": (["count", "performance", "queued", "eta", "name"], {"default": "count"}),
            "limit": ("INT", {"default": 50, "min": 1, "max": 1000}),
        }}

    @classmethod
    def IS_CHANGED(cls, **_):
        return float("nan")  # always refresh: the network changes minute to minute

    def run(self, config, name_contains="", min_workers=1, sort_by="count", limit=50):
        models = client_from_config(config).list_models("image", min_count=min_workers)
        nc = name_contains.strip().lower()
        models = [m for m in models if nc in m.get("name", "").lower()]
        models.sort(key=lambda m: m.get("name", "") if sort_by == "name" else -(m.get(sort_by) or 0))
        models = models[:limit]
        return ("\n".join(m["name"] for m in models), json.dumps(models, indent=1))


class HordeWorkerDiscovery:
    CATEGORY = CATEGORY + "/Discovery"
    FUNCTION = "run"
    RETURN_TYPES = ("HORDE_WORKERS", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("workers", "report_json", "worker_ids", "models")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"config": ("HORDE_CONFIG",)}, "optional": {
            "require_img2img": ("BOOLEAN", {"default": False}),
            "require_inpainting": ("BOOLEAN", {"default": False}),
            "require_lora": ("BOOLEAN", {"default": False}),
            "require_controlnet": ("BOOLEAN", {"default": False}),
            "require_post_processing": ("BOOLEAN", {"default": False}),
            "trusted_only": ("BOOLEAN", {"default": False}),
            "model_contains": ("STRING", {"default": ""}),
            "name_contains": ("STRING", {"default": ""}),
            "min_max_pixels": ("INT", {"default": 0, "min": 0, "max": 9437184 * 4, "step": 65536}),
            "sort_by": (list(SORT_KEYS), {"default": "performance"}),
            "limit": ("INT", {"default": 25, "min": 1, "max": 500}),
        }}

    @classmethod
    def IS_CHANGED(cls, **_):
        return float("nan")

    def run(self, config, require_img2img=False, require_inpainting=False, require_lora=False,
            require_controlnet=False, require_post_processing=False, trusted_only=False, model_contains="",
            name_contains="", min_max_pixels=0, sort_by="performance", limit=25):
        raw = client_from_config(config).list_workers("image")
        found = apply_discovery_filters(
            raw, require_img2img=require_img2img, require_inpainting=require_inpainting,
            require_lora=require_lora, require_controlnet=require_controlnet,
            require_post_processing=require_post_processing, trusted_only=trusted_only,
            model_contains=model_contains, name_contains=name_contains, min_max_pixels=min_max_pixels,
            sort_by=sort_by, limit=limit)
        report = {"online_image_workers_total": len(raw), "matched": len(found), "workers": [
            {k: w[k] for k in ("id", "name", "performance_text", "threads", "max_pixels", "kudos_rewards", "trusted",
                               "img2img", "inpainting", "lora", "controlnet", "post_processing", "bridge_agent")}
            | {"models": w["models"][:8], "model_count": len(w["models"])} for w in found]}
        return (found, json.dumps(report, indent=1), "\n".join(w["id"] for w in found), "\n".join(union_models(found)))


class HordeWorkerSelect:
    """Turn a discovered list (or pasted UUIDs) into the 'workers' targeting block of a generate request."""
    CATEGORY = CATEGORY + "/Discovery"
    FUNCTION = "run"
    RETURN_TYPES = ("HORDE_WORKER_SELECTION", "STRING")
    RETURN_NAMES = ("selection", "summary")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "mode": (["top_n", "index", "name_contains"], {"default": "top_n"}),
            "count": ("INT", {"default": 1, "min": 1, "max": MAX_WORKERS_PER_REQUEST}),
            "index": ("INT", {"default": 0, "min": 0, "max": 10000}),
            "name_contains": ("STRING", {"default": ""}),
            "blacklist": ("BOOLEAN", {"default": False, "tooltip": "Treat selection as workers to AVOID."}),
        }, "optional": {
            "workers": ("HORDE_WORKERS",),
            "manual_worker_ids": ("STRING", {"multiline": True, "default": "",
                                             "tooltip": "Comma/newline separated worker UUIDs; overrides the list."}),
        }}

    def run(self, mode, count, index, name_contains, blacklist, workers=None, manual_worker_ids=""):
        ids_manual = parse_csv(manual_worker_ids)
        workers = workers or []
        if ids_manual:
            picked = [{"id": i, "name": "(manual)", "models": []} for i in ids_manual]
        elif mode == "index":
            picked = workers[index:index + 1]
        elif mode == "name_contains":
            nc = name_contains.strip().lower()
            picked = [w for w in workers if nc and nc in (w.get("name") or "").lower()]
        else:
            picked = workers[:count]
        picked = picked[:MAX_WORKERS_PER_REQUEST]
        if not picked:
            raise ValueError("HordeWorkerSelect: no workers matched - loosen discovery filters or paste worker IDs.")
        sel = {"ids": [w["id"] for w in picked], "names": [w.get("name") for w in picked],
               "models": union_models(picked), "blacklist": bool(blacklist)}
        return (sel, json.dumps(sel, indent=1))


# ------------------------------------------------------ customization nodes
class HordeLoRA:
    CATEGORY = CATEGORY + "/Customization"
    FUNCTION = "run"
    RETURN_TYPES = ("HORDE_LORAS",)
    RETURN_NAMES = ("loras",)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "name": ("STRING", {"default": "", "tooltip": "LoRA identifier as accepted by the Horde (CivitAI-hosted)."}),
            "strength": ("FLOAT", {"default": 1.0, "min": -5.0, "max": 5.0, "step": 0.05}),
            "clip_strength": ("FLOAT", {"default": 1.0, "min": -5.0, "max": 5.0, "step": 0.05}),
            "is_version": ("BOOLEAN", {"default": False}),
            "inject_trigger": ("STRING", {"default": ""}),
        }, "optional": {"loras": ("HORDE_LORAS",)}}

    def run(self, name, strength, clip_strength, is_version, inject_trigger, loras=None):
        out = list(loras or [])  # copy: never mutate upstream list
        if name.strip():
            item: Dict[str, Any] = {"name": name.strip(), "model": float(strength), "clip": float(clip_strength),
                                    "is_version": bool(is_version)}
            if inject_trigger.strip():
                item["inject_trigger"] = inject_trigger.strip()
            out.append(item)
        return (out,)


class HordeControlNet:
    """Config only. Wire the (optionally ComfyUI-preprocessed) control image into Horde Generate's 'image' input."""
    CATEGORY = CATEGORY + "/Customization"
    FUNCTION = "run"
    RETURN_TYPES = ("HORDE_CONTROL",)
    RETURN_NAMES = ("control",)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "control_type": (list(CONTROL_TYPES), {"default": "canny"}),
            "strength": ("FLOAT", {"default": 1.0, "min": 0.01, "max": 3.0, "step": 0.05,
                                   "tooltip": "Kept for workflow compatibility only. Not sent: AI Horde ControlNet workers currently reject requests that carry an explicit control_strength, so the worker default is used."}),
            "image_is_control": ("BOOLEAN", {"default": True, "tooltip": "True = your image is already a control map "
                                             "(e.g. from a ComfyUI preprocessor)."}),
            "return_control_map": ("BOOLEAN", {"default": False}),
        }}

    def run(self, control_type, strength, image_is_control, return_control_map):
        # `strength` is accepted so saved workflows keep widget order; it is not forwarded.
        return ({"control_type": control_type, "image_is_control": bool(image_is_control), "return_control_map": bool(return_control_map)},)


# ----------------------------------------------------------- generation node
class HordeGenerate:
    CATEGORY = CATEGORY
    FUNCTION = "generate"
    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("images", "info_json", "request_id")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "config": ("HORDE_CONFIG",),
            "prompt": ("STRING", {"multiline": True, "default": ""}),
            "negative_prompt": ("STRING", {"multiline": True, "default": ""}),
            "width": ("INT", {"default": 512, "min": 64, "max": 3072, "step": 64}),
            "height": ("INT", {"default": 512, "min": 64, "max": 3072, "step": 64}),
            "steps": ("INT", {"default": 30, "min": 1, "max": 500}),
            "cfg_scale": ("FLOAT", {"default": 7.5, "min": 0.0, "max": 100.0, "step": 0.1}),
            "sampler_name": (list(SAMPLERS), {"default": "k_euler_a"}),
            "seed": ("INT", {"default": -1, "min": -1, "max": 2 ** 53 - 1}),
            "n": ("INT", {"default": 1, "min": 1, "max": 4}),
        }, "optional": {
            "model": ("STRING", {"default": "", "tooltip": "Exact Horde model name(s), comma separated. Blank = use "
                                 "models advertised by the selected workers (or let the Horde choose)."}),
            "selection": ("HORDE_WORKER_SELECTION",),
            "image": ("IMAGE",), "mask": ("MASK",),
            "source_processing": (["auto", "txt2img", "img2img", "inpainting", "outpainting", "remix"], {"default": "auto"}),
            "denoising_strength": ("FLOAT", {"default": 0.75, "min": 0.01, "max": 1.0, "step": 0.01}),
            "loras": ("HORDE_LORAS",), "control": ("HORDE_CONTROL",),
            "karras": ("BOOLEAN", {"default": True}),
            "clip_skip": ("INT", {"default": 0, "min": 0, "max": 12}),
            "hires_fix": ("BOOLEAN", {"default": False}),
            "post_processing": ("STRING", {"default": "", "tooltip": "Comma separated: " + ", ".join(POST_PROCESSORS[:5]) + ", ..."}),
            "nsfw": ("BOOLEAN", {"default": False}),
            "slow_workers": ("BOOLEAN", {"default": True}),
            "trusted_workers": ("BOOLEAN", {"default": False}),
            "allow_downgrade": ("BOOLEAN", {"default": False}),
            "invert_mask_alpha": ("BOOLEAN", {"default": False, "tooltip": "Flip if inpaint repaints the wrong region."}),
            "dry_run": ("BOOLEAN", {"default": True, "tooltip": "Only price the request in kudos; nothing is queued. "
                                    "Default ON. Real generation also requires env AI_HORDE_ALLOW_REAL_GENERATION=1."}),
            "timeout_s": ("INT", {"default": 900, "min": 30, "max": 3600}),
            "poll_interval_s": ("FLOAT", {"default": 2.0, "min": 1.0, "max": 30.0, "step": 0.5}),
        }}

    def generate(self, config, prompt, negative_prompt, width, height, steps, cfg_scale, sampler_name, seed, n,
                 model="", selection=None, image=None, mask=None, source_processing="auto",
                 denoising_strength=0.75, loras=None, control=None, karras=True, clip_skip=0, hires_fix=False,
                 post_processing="", nsfw=False, slow_workers=True, trusted_workers=False, allow_downgrade=False,
                 invert_mask_alpha=False, dry_run=True, timeout_s=900, poll_interval_s=2.0):
        if not dry_run and not real_generation_allowed():
            raise HordeAPIError(
                f"Real AI Horde generation is disabled: dry_run is OFF but {REAL_GEN_ENV}=1 is not set in the "
                "environment. Keep dry_run ON (prices the request, queues nothing), or set the variable only after "
                "the maintainer approves real generation.")
        client = client_from_config(config)
        src_b64 = mask_b64 = None
        proc: Optional[str] = None
        if image is not None:
            src_b64, mask_b64 = himg.encode_source_image(image, mask, invert_alpha=invert_mask_alpha)
            proc = source_processing if source_processing not in ("auto", "txt2img") else None
            if source_processing == "auto":
                proc = "inpainting" if mask is not None else "img2img"
            elif source_processing == "txt2img":
                src_b64 = mask_b64 = None  # explicit txt2img: ignore the image
        models = parse_csv(model)
        workers: List[str] = []
        blacklist = False
        if selection:
            workers, blacklist = list(selection["ids"]), bool(selection.get("blacklist"))
            if not models and not blacklist:
                models = list(selection.get("models") or [])
        body = build_payload(
            prompt, negative_prompt, models=models or None, workers=workers or None, worker_blacklist=blacklist,
            width=width, height=height, steps=steps, cfg_scale=cfg_scale, sampler_name=sampler_name, karras=karras,
            seed=seed if seed >= 0 else None, n=n, clip_skip=clip_skip or None,
            denoising_strength=denoising_strength if src_b64 else None, hires_fix=hires_fix,
            post_processing=parse_csv(post_processing), loras=loras, source_image_b64=src_b64,
            source_mask_b64=mask_b64, source_processing=proc if src_b64 else None, nsfw=nsfw, slow_workers=slow_workers,
            trusted_workers=trusted_workers, allow_downgrade=allow_downgrade, dry_run=dry_run,
            **({k: v for k, v in (control or {}).items() if k != "control_strength"}))
        sub = client.submit(body)
        if dry_run:
            info = {"dry_run": True, "estimated_kudos": sub.get("kudos"), "payload_keys": sorted(body)}
            return (himg.blank_image(), json.dumps(info, indent=1), "")
        rid = sub["id"]
        result = client.wait_for_result(rid, timeout=timeout_s, poll_interval=poll_interval_s,
                                        interrupt_check=_comfy_interrupt_check(), on_progress=_comfy_progress())
        gens = result.get("generations") or []
        if not gens:
            raise HordeAPIError(f"Horde request {rid} finished with no generations")
        arr = himg.decode_images_to_array([client.fetch_generation_bytes(g) for g in gens])
        info = {"request_id": rid, "kudos_spent": result.get("kudos"), "warnings": sub.get("warnings"),
                "generations": [{k: g.get(k) for k in ("worker_id", "worker_name", "model", "seed", "censored",
                                                       "gen_metadata")} for g in gens]}
        return (himg.to_comfy_image(arr), json.dumps(info, indent=1), rid)


# ----------------------------------------------------------- video generation
def resolve_api_key(explicit: str = "") -> str:
    """Prefer an explicit key, then AI_HORDE_API_KEY, else the anonymous Horde key. Never logs the value."""
    return (explicit or "").strip() or os.environ.get(ENV_KEY, "").strip() or ANON_KEY


class HordeVideoGenerate:
    """Remote Wan 2.1 video stage. Returns a ComfyUI IMAGE frame batch decoded from animated WebP."""
    CATEGORY = CATEGORY
    FUNCTION = "generate"
    RETURN_TYPES = ("IMAGE", "MASK", "INT", "STRING", "STRING")
    RETURN_NAMES = ("frames", "mask", "fps", "metadata_json", "request_id")

    @classmethod
    def INPUT_TYPES(cls):
        # No api_key widget: a typed key would be serialized into workflow JSON (A08). The generate()
        # method still accepts api_key for tests / programmatic callers; ComfyUI reads the env key.
        return {"required": {
            "prompt": ("STRING", {"multiline": True, "default": ""}),
            "negative_prompt": ("STRING", {"multiline": True, "default": ""}),
            "model": ("STRING", {"default": DEFAULT_VIDEO_MODEL}),
            "width": ("INT", {"default": DEFAULT_VIDEO_WIDTH, "min": MIN_VIDEO_DIMENSION, "max": MAX_VIDEO_WIDTH, "step": 16}),
            "height": ("INT", {"default": DEFAULT_VIDEO_HEIGHT, "min": MIN_VIDEO_DIMENSION, "max": MAX_VIDEO_HEIGHT, "step": 16}),
            "frames": ("INT", {"default": DEFAULT_VIDEO_FRAMES, "min": 1, "max": MAX_VIDEO_FRAMES}),
            "fps": ("INT", {"default": DEFAULT_VIDEO_FPS, "min": 1, "max": 30}),
            "steps": ("INT", {"default": DEFAULT_VIDEO_STEPS, "min": 1, "max": MAX_VIDEO_STEPS}),
            "cfg_scale": ("FLOAT", {"default": DEFAULT_VIDEO_CFG_SCALE, "min": 0.0, "max": 100.0, "step": 0.1}),
            "sampler_name": ("STRING", {"default": DEFAULT_VIDEO_SAMPLER}),
            "shift": ("FLOAT", {"default": DEFAULT_VIDEO_SHIFT, "min": 0.0, "max": 20.0, "step": 0.1}),
            "seed": ("INT", {"default": -1, "min": -1, "max": 2 ** 53 - 1}),
            "use_lightx2v_lora": ("BOOLEAN", {"default": False}),
            "base_url": ("STRING", {"default": DEFAULT_BASE_URL, "tooltip": "Official https AI Horde origin, or an "
                                     "isolated video Horde whose exact https URL is set in AI_HORDE_TRUSTED_BASE_URL."}),
        }, "optional": {
            "dry_run": ("BOOLEAN", {"default": True, "tooltip": "Only price the request in kudos; nothing is queued. "
                                    "Default ON. Real generation also requires env AI_HORDE_ALLOW_REAL_GENERATION=1."}),
            "timeout_seconds": ("INT", {"default": 3600, "min": 60, "max": 7200,
                                        "tooltip": "GPU video jobs can take many minutes; default matches the "
                                                   "isolated Horde video request lifetime (3600 s)."}),
            "poll_interval_s": ("FLOAT", {"default": 2.0, "min": 1.0, "max": 30.0, "step": 0.5}),
            "config": ("HORDE_CONFIG",),
        }}

    def generate(self, prompt, negative_prompt, model, width, height, frames, fps, steps, cfg_scale,
                 sampler_name, shift, seed, use_lightx2v_lora, base_url, dry_run=True, timeout_seconds=3600,
                 poll_interval_s=2.0, config=None, api_key=""):
        if not dry_run and not real_generation_allowed():
            raise HordeAPIError(
                f"Real AI Horde generation is disabled: dry_run is OFF but {REAL_GEN_ENV}=1 is not set in the "
                "environment. Keep dry_run ON (prices the request, queues nothing), or set the variable only after "
                "the maintainer approves real generation.")
        cfg = config or {}
        key = resolve_api_key(api_key or cfg.get("api_key") or "")
        client = HordeClient(
            api_key=key,
            client_agent=cfg.get("client_agent") or make_client_agent(),
            base_url=base_url or cfg.get("base_url") or DEFAULT_BASE_URL,
            timeout=cfg.get("timeout", 30.0),
            transport=cfg.get("transport"),
        )
        body = build_video_payload(
            prompt, negative_prompt, model=model or DEFAULT_VIDEO_MODEL, width=width, height=height,
            frames=frames, fps=fps, steps=steps, cfg_scale=cfg_scale, sampler_name=sampler_name or DEFAULT_VIDEO_SAMPLER,
            shift=shift, seed=seed if seed >= 0 else None, use_lightx2v_lora=use_lightx2v_lora, dry_run=dry_run)
        sub = client.submit_video(body)
        placeholder_w, placeholder_h = 64, 64
        if dry_run:
            info = {"dry_run": True, "estimated_kudos": sub.get("kudos"), "payload_keys": sorted(body),
                    "model": body["models"][0], "frames": body["params"]["frames"], "fps": body["params"]["fps"]}
            n = int(body["params"]["frames"])
            return (himg.blank_video_frames(placeholder_w, placeholder_h, n),
                    himg.blank_mask(placeholder_w, placeholder_h, n),
                    int(body["params"]["fps"]), json.dumps(info, indent=1), "")
        rid = sub["id"]
        result = client.wait_for_video_result(rid, timeout=timeout_seconds, poll_interval=poll_interval_s,
                                              interrupt_check=_comfy_interrupt_check(), on_progress=_comfy_progress())
        gens = result.get("generations") or []
        if not gens:
            raise HordeAPIError(f"Horde video request {rid} finished with no generations")
        gen = gens[0]
        raw = client.fetch_video_generation_bytes(gen)
        rgb, mask, decoded_fps, n_frames, had_alpha = himg.decode_animated_webp(raw)
        out_fps = int(gen.get("fps") or decoded_fps or body["params"]["fps"])
        info = {
            "request_id": rid, "kudos_spent": result.get("kudos"), "warnings": sub.get("warnings"),
            "output_format": gen.get("output_format") or result.get("output_format") or "animated_webp",
            "fps": out_fps, "frames": int(gen.get("frames") or n_frames),
            "width": int(gen.get("width") or rgb.shape[2]), "height": int(gen.get("height") or rgb.shape[1]),
            "had_alpha": bool(had_alpha),
            "generations": [{k: g.get(k) for k in ("worker_id", "worker_name", "model", "seed", "id",
                                                   "output_format", "fps", "frames", "width", "height",
                                                   "gen_metadata")} for g in gens],
        }
        return (himg.to_comfy_image(rgb), himg.to_comfy_mask(mask), out_fps, json.dumps(info, indent=1), rid)


# ----------------------------------------------- optional dynamic-list route
def discover_for_route(query: Dict[str, str], client: Optional[HordeClient] = None) -> Dict[str, Any]:
    """Logic behind GET /horde/workers (used by the JS refresh button). Uses env key only - never query keys.

    Accepts the same filters as HordeWorkerDiscovery. Query names match the refresh JS (short names for the
    original capability flags) and also the node widget names, so a caller using either spelling is aligned.
    """
    client = client or HordeClient(api_key=os.environ.get(ENV_KEY), client_agent=make_client_agent("route"))
    sort_by = _query_first(query, "sort", "sort_by", default="performance")
    if sort_by not in SORT_KEYS:
        sort_by = "performance"
    limit = parse_route_limit(query["limit"] if "limit" in query else DISCOVERY_LIMIT_DEFAULT)
    found = apply_discovery_filters(
        client.list_workers("image"),
        require_img2img=_query_truthy(query, "img2img", "require_img2img"),
        require_inpainting=_query_truthy(query, "inpainting", "require_inpainting"),
        require_lora=_query_truthy(query, "lora", "require_lora"),
        require_controlnet=_query_truthy(query, "controlnet", "require_controlnet"),
        require_post_processing=_query_truthy(query, "require_post_processing", "post_processing"),
        trusted_only=_query_truthy(query, "trusted_only", "trusted"),
        model_contains=_query_first(query, "model_contains"),
        name_contains=_query_first(query, "name_contains"),
        min_max_pixels=parse_route_min_max_pixels(
            query["min_max_pixels"] if "min_max_pixels" in query else 0),
        sort_by=sort_by, limit=limit)
    return {"workers": found}


def register_routes() -> bool:
    """Register GET /horde/workers on ComfyUI's PromptServer. Returns False outside ComfyUI. UNTESTED inside ComfyUI."""
    try:
        import asyncio
        from aiohttp import web  # type: ignore
        from server import PromptServer  # type: ignore
        routes = PromptServer.instance.routes

        @routes.get("/horde/workers")
        async def _horde_workers(request):
            loop = asyncio.get_running_loop()
            data = await loop.run_in_executor(None, discover_for_route, dict(request.rel_url.query))
            return web.json_response(data)
        return True
    except Exception:
        return False


NODE_CLASS_MAPPINGS = {
    "HordeConfig": HordeConfig, "HordeModelList": HordeModelList, "HordeWorkerDiscovery": HordeWorkerDiscovery,
    "HordeWorkerSelect": HordeWorkerSelect, "HordeLoRA": HordeLoRA, "HordeControlNet": HordeControlNet,
    "HordeGenerate": HordeGenerate, "HordeVideoGenerate": HordeVideoGenerate,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "HordeConfig": "Horde Config (API key)", "HordeModelList": "Horde Model List",
    "HordeWorkerDiscovery": "Horde Worker Discovery", "HordeWorkerSelect": "Horde Worker Select",
    "HordeLoRA": "Horde LoRA", "HordeControlNet": "Horde ControlNet Config", "HordeGenerate": "Horde Generate (remote)",
    "HordeVideoGenerate": "Horde Video Generate (remote)",
}
