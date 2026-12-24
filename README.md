# ComfyUI AI Horde Workers (skeleton v0.1.0)

> ## Acknowledgment: built through community generosity
> **This project was pulled together through community generosity.** The shared AI Horde API key it is designed to use
> draws on **kudos donated by the AI Horde community** - volunteers who contribute their own GPUs and earned kudos so
> that others can generate. Please use that generosity considerately: prefer `dry_run` while testing, avoid hammering
> the service, and credit the community whenever this work is shared.

ComfyUI custom nodes that (1) **discover and filter the volunteer workers** on the [AI Horde](https://aihorde.net)
(read from `GET /v2/workers` and `GET /v2/status/models`) and (2) use them as a **remote image-generation stage** that returns a normal
ComfyUI `IMAGE`, so everything downstream (SaveImage, upscalers, ControlNet preprocessors, compositing) stays local.

> Status: skeleton. Offline tests + live read-only calls pass; **never loaded inside a real ComfyUI and no real
> image generation has been run yet** (see "Not verified"). Not an official AI Horde / ComfyUI project.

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
| Horde Config | `HORDE_CONFIG`: api key (env `AI_HORDE_API_KEY` preferred - keys typed into widgets are saved in workflow JSON), Client-Agent contact, base URL, timeout |
| Horde Model List | Models currently served (name, worker count, queue, ETA) |
| Horde Worker Discovery | Online image workers filtered by img2img / inpainting / LoRA / ControlNet / post-processing / trusted / model substring / min pixels; sorted by performance, kudos, uptime... Outputs `HORDE_WORKERS` + JSON report + IDs + model union. Re-runs every queue (live data) |
| Horde Worker Select | Pick top-N / index / name match (max 5) or paste known worker UUIDs; optional blacklist mode -> `HORDE_WORKER_SELECTION` |
| Horde LoRA | Chainable LoRA list (name, model/clip strength, trigger, is_version) |
| Horde ControlNet Config | control_type (34 documented values), strength, image_is_control, return_control_map |
| Horde Generate (remote) | txt2img / img2img / inpaint / outpaint / remix. Submit -> poll `/check` (>=1 s) -> one `/status` -> decode -> `IMAGE` + info JSON + request id. `dry_run` prices a request in kudos without queueing |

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

## Behaviors worth knowing
* Headers: `apikey`, `Client-Agent: comfyui-ai-horde-workers:0.1.0:<contact>`, plus a custom `User-Agent` (urllib's default UA got **HTTP 403** from aihorde.net in testing).
* txt2img omits `source_processing`/`source_image` (the API rejects `"txt2img"`). Negative prompt is sent as `prompt ### negative` (Horde convention).
* Omitting `models` makes the Horde default to `stable_diffusion` (seen live in a dry_run) - not "any model". With a worker selection and blank model, Generate sends the union of those workers' advertised models.
* `workers` is a whitelist (or a blacklist with `worker_blacklist`); the swagger says up to 5. Targeting a worker that lacks the model/capability makes the request impossible -> the node raises after 3 polls with `is_possible=false`.
* Cancel button: raises via `comfy.model_management.throw_exception_if_processing_interrupted` and sends `DELETE /v2/generate/status/{id}`. Progress bar via `comfy.utils.ProgressBar`.
* Results arrive as an r2 URL (default `r2=true`) or base64 webp; r2 downloads send no credentials. Dimensions are rounded to multiples of 64 (precaution).
* GET calls retry on 429/5xx/network errors (honoring `Retry-After`); submit never auto-retries (avoids double-spending kudos). `shared` defaults False.
* Dynamic lists: dropdowns are NOT used for workers/models (they would freeze at startup). Discovery nodes re-run each queue and feed STRING/list sockets. Route `GET /horde/workers` (registered if ComfyUI's PromptServer is importable) backs the frontend refresh button in `web/horde_refresh.js`.

## Tests
```bash
python3 -m unittest discover -s tests -v          # stdlib; image tests auto-skip without Pillow+numpy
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
current filters and lists the matching live workers. It is read-only, queues nothing, and never sends the API key
from the browser (the backend uses the env key or anonymous).

## Starter workflow
`examples/horde_hybrid_workflow.json` - drag into ComfyUI. Horde Config -> Worker Discovery -> Worker Select -> Horde Generate;
optional Horde LoRA, local LoadImage (img2img/inpaint source) and Horde ControlNet Config; Horde Generate -> local
ImageScaleBy (2x) -> SaveImage, with the info JSON going to PreviewAny. `dry_run` is **on** by default, so queueing it
prices the request without queueing work. LoadImage points at a placeholder file name (`example.png`) - pick your own.

The example pins the model to `Rev Animated` (Stable Diffusion 1.5) on *Horde Generate*, and filters
*Worker Discovery* to ControlNet workers that serve it, with steps set to 10 at 512x512. ControlNet on the
AI Horde currently works only with SD 1.5 models, not SDXL or Flux; if you switch models, pick an SD 1.5 one
(check *Horde Model List*). Larger sizes or more steps can be refused for the anonymous key
(`KudosUpfront`), which is why the example stays small.

## Layout
```
__init__.py  nodes.py  horde_api.py  horde_images.py  requirements.txt
web/horde_refresh.js  examples/horde_hybrid_workflow.json
tests/test_horde_nodes.py  tests/pytest.ini  docs/RESEARCH.md  docs/HANDOFF.md
```
