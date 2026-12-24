# Stage A evidence — Telstar, 2026-12-24 (branch `telstar/stage-a-prereqs`, base `main` @ 69ad4cd)

Dry runs only, anonymous key, no real generation. Boxes in `docs/ACCEPTANCE.md` are left for Navi to check.

Environment: cloud CPU box, 8-core Xeon, 16 GB RAM, Linux; Python 3.13.5 and 3.12.16 for tests;
ComfyUI 0.48.0 with torch 2.16.0+cpu, launched as `venv/bin/python main.py --cpu --listen 127.0.0.1 --port 8188`.

| Gate | Result | Evidence |
|---|---|---|
| A01 | recorded | This file. |
| A02 | pass (local) | CI workflow copied from `telstar/horde-nodes-skeleton` @ 3737810 into `.github/workflows/ci.yml`. Stdlib-only (no Pillow/numpy): unittest 50 run, OK, 18 skipped on Py 3.12 and 3.13; pytest 32 passed, 18 skipped. With Pillow+numpy (+torch on 3.13): unittest 50 run, OK, 4 skipped; pytest 46 passed, 4 skipped. GitHub CI itself runs only after this lands on the repo. |
| A03 | pass | All 7 Horde nodes in `/object_info`, CPU device, no import errors. |
| A04 | pass (dry run) | Minimal workflow queued via `/prompt`: success; SaveImage + PreviewImage wrote the blank 64x64 placeholder. Unit test checks float32 BHWC decode. |
| A05 | pass | `/horde/workers` returned 11 workers; selection capped at 5 and fails closed on empty selection (unit tests). Refresh button JS served (HTTP 200) but not yet clicked in a browser. |
| A06 | pass | `dry_run` default True. With `dry_run` OFF and `AI_HORDE_ALLOW_REAL_GENERATION` unset, ComfyUI run stopped with "Real AI Horde generation is disabled" and nothing was submitted. |
| A07 | pass (mocks) | Unit tests for 429 + Retry-After, timeout, cancel on interrupt, faulted/impossible. |
| A08 | pass | No `api_key` widget; key from env only. `base_url` limited to https aihorde.net / stablehorde.net (or `AI_HORDE_TRUSTED_BASE_URL`). Local redirect test: 302 returned, redirect target never contacted. |
| A09 | pass | Both example workflows have `dry_run` ON and no key. New `examples/horde_minimal_txt2img_dry_run.json` has no LoadImage/PreviewAny and no input file. |
| A10 | pass | Community-generosity acknowledgment, MIT LICENSE and `docs/DESIGN.md` intact (unit tests). |

Note: the hybrid example as shipped stopped at Horde Worker Select ("no workers matched") because no online
worker served Rev Animated with ControlNet at test time. With `require_controlnet` off (test-only variant) it
completed the dry run, estimated 16.0 kudos; as plain txt2img, 6.0 kudos.
