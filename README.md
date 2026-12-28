# ComfyUI AI Horde Workers (skeleton v0.1.0)

> ## Acknowledgment: built through community generosity
> **This project was pulled together through community generosity.** The shared AI Horde API key it is designed to use
> draws on **kudos donated by the AI Horde community** - volunteers who contribute their own GPUs and earned kudos so
> that others can generate. Please use that generosity considerately: prefer `dry_run` while testing, avoid hammering
> the service, and credit the community whenever this work is shared.

ComfyUI custom nodes that (1) **discover and filter the volunteer workers** on the [AI Horde](https://aihorde.net)
(read from `GET /v2/workers` and `GET /v2/status/models`) and (2) use them as a **remote image-generation stage** that returns a normal
ComfyUI `IMAGE`, so everything downstream (SaveImage, upscalers, ControlNet preprocessors, compositing) stays local.
A separate **Horde Video Generate** node talks to an isolated video Horde (`POST /v2/generate/video/async`) and returns
an `IMAGE` frame batch decoded from animated WebP.

> Status: loaded and dry-run tested inside a CPU-only ComfyUI (Dec 13 and Dec 24, 2026). **No real image
> generation has been run yet** (see "Not verified"). Not an official AI Horde / ComfyUI project.

## Settled decisions (Joseph, Dec 13, 2026)
1. **Merge target:** this skeleton is merged into the existing repo **`Montrelvo/ComfyUI-Horde-Bridge`** via a branch/PR against `main`, keeping that repo's existing `LICENSE` and `docs/DESIGN.md`.
2. **API key:** use the existing **shared AI Horde API key** (community-donated kudos - see the acknowledgment above), passed to Betamax by Joseph. Until it is in place, testing stays on **anonymous dry runs**. **No real image generation yet.** The key is supplied only through the `AI_HORDE_API_KEY` environment variable and is never committed or typed into a workflow widget.
3. **First real ComfyUI load test:** runs in a **cloud CPU environment that simulates Joseph's machine** (Horde does the GPU compute, so CPU-only ComfyUI is enough to test loading and wiring).

## Install
```bash
cd ComfyUI/custom_nodes && git clone https://github.com/Montrelvo/ComfyUI-Horde-Bridge   # target repo (merge decision below)
export AI_HORDE_API_KEY=...      # optional; blank = anonymous key 0000000000 (lowest queue priority)
# restart ComfyUI. Pillow/numpy/torch already ship with ComfyUI; the client itself is stdlib-only.
```

## Nodes (category "AI Horde")
| Node | Purpose |
|---|---|
| Horde Config | `HORDE_CONFIG`: Client-Agent contact, base URL, timeout. **No API key widget**: the key is read only from the `AI_HORDE_API_KEY` environment variable (anonymous if unset), so no key can be saved in workflow JSON |
| Horde Model List | Models currently served (name, worker count, queue, ETA) |
| Horde Worker Discovery | Online image workers filtered by img2img / inpainting / LoRA / ControlNet / post-processing / trusted / model substring / min pixels; sorted by performance, kudos, uptime... Outputs `HORDE_WORKERS` + JSON report + IDs + model union. Re-runs every queue (live data) |
| Horde Worker Select | Pick top-N / index / name match (max 5) or paste known worker UUIDs; optional blacklist mode -> `HORDE_WORKER_SELECTION` |
| Horde LoRA | Chainable LoRA list (name, model/clip strength, trigger, is_version) |
| Horde ControlNet Config | control_type (34 documented values), strength (kept for workflow compatibility but **not sent**: `control_strength` is omitted so the worker default applies, because online AI Horde ControlNet workers currently reject requests that carry it), image_is_control, return_control_map |
| Horde Generate (remote) | txt2img / img2img / inpaint / outpaint / remix. Submit -> poll `/check` (>=1 s) -> one `/status` -> decode -> `IMAGE` + info JSON + request id. `dry_run` prices a request in kudos without queueing |
| Horde Video Generate (remote) | Wan 2.1 14B Alpha txt2vid against `/v2/generate/video/async`. Poll `/v2/generate/video/check/{id}`, fetch `/status` once, download the animated WebP, decode every frame to `IMAGE` `[N,H,W,C]` plus `MASK`, `fps`, metadata JSON, and request id. `dry_run` defaults ON |

## Hybrid graph pattern (how "unfettered ComfyUI" meets the Horde)
```
LoadImage -> Canny/Depth/OpenPose preprocessor (local) -> [Horde ControlNet Config]
Worker Discovery -> Worker Select ---------------------\
Horde LoRA (chain) --------------------------------------> Horde Generate -> IMAGE -> local upscale / face fix /
LoadImage + painted MASK (local) -----------------------/                              composite / 2nd pass -> SaveImage
```
Horde workers only accept the fixed Horde payload; they **cannot run your ComfyUI workflow JSON or custom nodes**.
Anything the Horde API has no field for must run in your local ComfyUI between/after Horde stages (or on your own
ComfyUI server - a different backend, not the Horde).

## Safety defaults (acceptance gates A06 / A08)
* **`dry_run` defaults to ON** on *Horde Generate*. Turning it OFF is not enough for real generation: the node
  refuses unless the environment variable `AI_HORDE_ALLOW_REAL_GENERATION=1` is also set. Leave that variable unset
  until the maintainer approves real generation.
* **API key from the environment only.** *Horde Config* has no key field. A legacy `api_key` value from an older
  saved prompt is ignored. Older workflow files stored the (blank) key as the first *Horde Config* widget value;
  re-save them, or remove that first value, after upgrading.
* **Official HTTPS origins only.** `base_url` must be an `https://` AI Horde host (`aihorde.net` or
  `stablehorde.net`) on port 443. Any other origin is refused unless it exactly matches `AI_HORDE_TRUSTED_BASE_URL`.
* **No redirects.** HTTP redirects are not followed, so the `apikey` header can never be replayed to another host;
  a redirect is reported as an error. Result downloads must be `https://`.

## Behaviors worth knowing
* Headers: `apikey`, `Client-Agent: comfyui-ai-horde-workers:0.1.0:<contact>`, plus a custom `User-Agent` (urllib's default UA got **HTTP 403** from aihorde.net in testing).
* txt2img omits `source_processing`/`source_image` (the API rejects `"txt2img"`). Negative prompt is sent as `prompt ### negative` (Horde convention).
* Omitting `models` makes the Horde default to `stable_diffusion` (seen live in a dry_run) - not "any model". With a worker selection and blank model, Generate sends the union of those workers' advertised models.
* `workers` is a whitelist (or a blacklist with `worker_blacklist`); the swagger says up to 5. Targeting a worker that lacks the model/capability makes the request impossible -> the node raises after 3 polls with `is_possible=false`.
* Cancel button: raises via `comfy.model_management.throw_exception_if_processing_interrupted` and sends `DELETE /v2/generate/status/{id}`. Progress bar via `comfy.utils.ProgressBar`.
* Results arrive as an r2 URL (default `r2=true`) or base64 webp; r2 downloads send no credentials. Dimensions are rounded to multiples of 64 (precaution).
* GET calls retry on 429/5xx/network errors (honoring `Retry-After`); submit never auto-retries (avoids double-spending kudos). `shared` defaults False.
* Dynamic lists: dropdowns are NOT used for workers/models (they would freeze at startup). Discovery nodes re-run each queue and feed STRING/list sockets. Route `GET /horde/workers` (registered if ComfyUI's PromptServer is importable) backs the frontend refresh button in `web/horde_refresh.js`.

## Horde Video Generate (isolated HTTPS video Horde)
Public `aihorde.net` is the image API. Video generation uses the isolated Horde routes from
`horde/apis/v2/video.py`: `POST /v2/generate/video/async`, `GET /v2/generate/video/check/{id}`,
`GET /v2/generate/video/status/{id}`. Point *Horde Video Generate* at that server as follows:

1. Run (or obtain) an isolated video Horde that serves HTTPS on port 443. Example origin:
   `https://video-horde.example/api` (the client appends `/v2/...`).
2. Trust that exact origin in the environment **before** starting ComfyUI. Workflow JSON alone cannot
   authorize a custom host:
   ```bash
   export AI_HORDE_TRUSTED_BASE_URL=https://video-horde.example/api
   export AI_HORDE_API_KEY=...          # optional; blank = anonymous 0000000000
   # export AI_HORDE_ALLOW_REAL_GENERATION=1   # only after the maintainer approves real jobs
   ```
3. Add *Horde Video Generate*. Set `base_url` to the same `https://video-horde.example/api` value.
   Defaults match the server: model `Wan 2.1 14B Alpha`, 832x480, 33 frames, 16 fps, 20 steps,
   cfg 6.0, sampler `uni_pc`, shift 5.0, `use_lightx2v_lora` off, `dry_run` ON, `timeout_seconds` 3600.
4. Leave `dry_run` ON to price the request. Real generation still requires `dry_run` OFF **and**
   `AI_HORDE_ALLOW_REAL_GENERATION=1`.
5. The node returns `IMAGE` frames `[N, H, W, 3]`, a `MASK` (`1 - alpha` when the WebP has transparency),
   integer `fps`, a metadata JSON string, and the request id. Wire `IMAGE` into Preview/Save or a video
   combine node.

The API key is read from `AI_HORDE_API_KEY` (or the anonymous key). It is not a node widget, is never
logged, and must never be committed. HTTP, non-443 ports, and untrusted hosts are refused. Result
downloads stay HTTPS-only and send no `apikey` header.

## Tests
```bash
python3 -m unittest discover -s tests -v          # stdlib-only OK (no Pillow/numpy needed); image tests auto-skip then
# CI: .github/workflows/ci.yml runs the unittest suite on Python 3.12 and 3.13 with no dependencies and no secrets.
python3 -m pytest -q tests                        # config in tests/pytest.ini
HORDE_LIVE=1 python3 -m unittest discover -s tests -v   # + GET-only live smoke (workers, models, heartbeat)
HORDE_LIVE=1 HORDE_LIVE_DRYRUN=1 ...              # + one anonymous dry_run POST (priced, nothing queued)
```

## Not verified yet (do first, in a real ComfyUI with a real key)
1. Node registration / socket wiring in the ComfyUI UI; `torch.from_numpy` path (tests ran without torch, numpy fallback).
2. One real txt2img, one img2img, one inpaint generation.
3. **Inpaint mask polarity**: assumed transparent alpha = repaint; flip with `invert_mask_alpha` if reversed (swagger only says the mask may be embedded as alpha).
4. ControlNet semantics when `image_is_control=false` and the Horde-side preprocessing / which source_processing it needs.
5. `/horde/workers` route and the `web/horde_refresh.js` refresh button inside a real ComfyUI (JS passes `node --check` only).
7. The starter workflow `examples/horde_hybrid_workflow.json` loading in the ComfyUI UI (structure validated against the node definitions offline only).
6. LoRA `name` accepted forms (swagger: string only); kudos upfront rules for large sizes/many steps (use `dry_run`).

## Frontend refresh button
`web/horde_refresh.js` (loaded because `__init__.py` sets `WEB_DIRECTORY = "./web"`) adds a **Refresh Horde workers**
button and a read-only panel to the *Horde Worker Discovery* node. It calls `GET /horde/workers` with the node's
current filters — img2img, inpainting, LoRA, ControlNet, post-processing, trusted-only, model substring, name
substring, minimum max-pixels, sort and limit — and lists the matching live workers. The route applies those
filters with the same pipeline as the queued discovery node. It is read-only, queues nothing, and never sends
the API key from the browser (the backend uses the env key or anonymous).

## Minimal txt2img dry-run workflow
`examples/horde_minimal_txt2img_dry_run.json` - drag into ComfyUI. Four nodes only: *Horde Config* ->
*Horde Generate* (txt2img, `Rev Animated`, 10 steps, 512x512, `dry_run` ON) -> *SaveImage* and *PreviewImage*.
It needs **no LoadImage, no input file and no PreviewAny**, and contains no API key. Queueing asks the AI Horde
for a kudos estimate and queues nothing. While `dry_run` is ON, *Horde Generate* returns a blank placeholder
image, so a saved or previewed blank image is **not** a generated result.

## Starter workflow
`examples/horde_hybrid_workflow.json` - drag into ComfyUI. Horde Config -> Worker Discovery -> Worker Select -> Horde Generate;
optional Horde LoRA, local LoadImage (img2img/inpaint source) and Horde ControlNet Config; Horde Generate -> local
ImageScaleBy (2x) -> SaveImage, with the info JSON going to PreviewAny. `dry_run` is **on** by default, so queueing it
prices the request without queueing work. LoadImage points at a placeholder file name (`example.png`) - pick your own.

The example pins the model to `Rev Animated` (Stable Diffusion 1.5) on *Horde Generate*, and filters
*Worker Discovery* to ControlNet workers that serve it, with steps set to 10 at 512x512. ControlNet on the
AI Horde currently works only with SD 1.5 models, not SDXL or Flux; if you switch models, pick an SD 1.5 one
(check *Horde Model List*). Because that filter needs a worker that serves Rev Animated **and** supports ControlNet,
the example stops at *Horde Worker Select* ("no workers matched") whenever no such worker is online; that is the
fail-closed behaviour, not a crash. Turn off `require_controlnet` on *Worker Discovery*, or disconnect
*Horde ControlNet Config* and *LoadImage*, to price a plain txt2img run instead. Larger sizes or more steps can be refused for the anonymous key
(`KudosUpfront`), which is why the example stays small.

## Layout
```
__init__.py  nodes.py  horde_api.py  horde_images.py  requirements.txt
web/horde_refresh.js  examples/horde_hybrid_workflow.json  examples/horde_minimal_txt2img_dry_run.json
.github/workflows/ci.yml
tests/test_horde_nodes.py  tests/test_horde_video.py  tests/test_a05_refresh_filters.py  tests/pytest.ini
docs/RESEARCH.md  docs/HANDOFF.md
```
