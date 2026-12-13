# Three-assistant handoff - ComfyUI AI Horde Workers

> ## Acknowledgment: built through community generosity
> **This project was pulled together through community generosity.** The shared AI Horde API key it uses draws on
> **kudos donated by the AI Horde community**. Keep this acknowledgment public in the repository and credit the
> community whenever the work is shared.
Bridge ID: NAVI-ASSISTANT03-BRIDGE-20261211-JW01 (Telstar = Assistant 03). Nothing here has been emailed or pushed; Joseph approves every outward action.

## Settled decisions (Joseph, Dec 13, 2026)
1. **Merge** the skeleton into **`Montrelvo/ComfyUI-Horde-Bridge`** via a branch/PR against `main`, keeping the existing `LICENSE` and `docs/DESIGN.md`.
2. Use the existing **shared AI Horde API key** (community-donated kudos), which Joseph passes to **Betamax**. Until it is in place, stay on **anonymous dry runs**. **No real image generation yet.** Never commit the key or put it in workflow JSON.
3. First real ComfyUI load test runs in a **cloud CPU environment simulating Joseph's machine**.

## State
* Skeleton built and tested at /workspace/comfyui-ai-horde-workers/ on Telstar's box (see README "Not verified yet").
* Added since the first handoff: frontend refresh extension `web/horde_refresh.js` (+ `WEB_DIRECTORY`), starter workflow `examples/horde_hybrid_workflow.json`, community-generosity acknowledgment in README and this file.
* Joseph's hardware is the bottleneck -> everything is designed to be verifiable without a local GPU: offline tests, Horde does the compute.

## Telstar (this box) - build + verify
1. Keep code/tests; fix findings from reviews. JS refresh extension and starter workflow JSON are now added (untested in a real ComfyUI).
2. Real generation waits for Joseph's go-ahead; until then only dry runs (anonymous now, shared community key once Betamax has it).
3. Resolve the six "Not verified" items; report results in the bridge thread.

## Betamax (GitHub Montrelvo + Drive) - hosting
1. Review existing `Montrelvo/ComfyUI-Horde-Bridge` layout; open a branch/PR against main that adds: __init__.py, nodes.py, horde_api.py, horde_images.py, requirements.txt, README.md, docs/, tests/, web/, examples/. Preserve its LICENSE and docs/DESIGN.md. Keep the community-generosity acknowledgment in README.md and docs/HANDOFF.md.
2. Add CI: `python -m unittest discover -s tests` on Python 3.12/3.13 (no secrets; live tests stay off).
3. The handoff package (zip + README + docs) is in Joseph's Drive folder "ComfyUI-Horde-Bridge Handoff" (created by Telstar); Betamax can pull it from there.
4. Never commit API keys; confirm the repo's .gitignore. Publishing to ComfyUI-Manager / Comfy Registry is a later decision for Joseph.

## Navi (ChatGPT) - review + source checks
1. Independently re-verify docs/RESEARCH.md claims marked UNVERIFIED (inpaint alpha polarity, "###" negative-prompt convention, 'up to 5 workers' enforcement, LoRA name forms) against Horde docs / Discord / AI-Horde issues.
2. Check the AI Horde Terms/etiquette: kudos use, no hammering (poll <= 1/s, status 10/min), prompts are visible to volunteers.
3. Produce the acceptance checklist below as a tracked doc and confirm each item as it is tested.

## Acceptance checklist
- [ ] Nodes appear under "AI Horde" in ComfyUI; no import errors in console
- [ ] Discovery lists online workers; filters (LoRA/ControlNet/inpaint) change results; Select caps at 5
- [ ] txt2img via anonymous key -> Preview/SaveImage works; info JSON shows worker + model
- [ ] Targeted worker request honors `workers` (returned worker_id matches)
- [ ] img2img, inpaint (mask polarity), LoRA, ControlNet (preprocessed map) each succeed once
- [ ] Cancel button cancels remote request; timeout works; 429 message is readable
- [ ] `dry_run` cost matches kudos reported after a real run (roughly)
- [ ] No API key stored in any saved workflow or log

## Decisions from Joseph
All three earlier questions are settled - see "Settled decisions" above.
