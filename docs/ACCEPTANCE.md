# Acceptance and independent review — 2026-12-13

This document tracks evidence, not assumed success. The project uses community-contributed compute; respect donated kudos and do not submit real generation until the maintainer authorizes it. No credentials, private prompts, result URLs or request IDs should be published.

## Evidence so far
- Telstar reports 35 unittest checks passed; 31 pytest offline passed and 4 live skipped in the offline invocation. Earlier live checks included anonymous dry-run costing. These are reported results, not independently reproduced here.
- The expanded implementation exists on the telstar/horde-nodes-skeleton branch; main still contains the initial prototype at review time.
- No real ComfyUI load or generated image is verified.

## Independent source review
- Official integration guide: https://github.com/Haidra-Org/AI-Horde/blob/main/README_integration.md — poll /check no faster than once per second, retrieve /status on completion, check faulted before done. Prefer 5-second polling, honor Retry-After, never blindly retry POST; keep status retrieval to once per completed request. The reported 10/min status cap is not independently confirmed here.
- https://github.com/Haidra-Org/AI-Horde-Styles/blob/main/styles.json — official organization examples use ### between positive and negative prompts, and numerical LoRA version IDs with is_version=true.
- https://horde-sdk.readthedocs.io/en/stable/reference/api/horde_sdk/ai_horde_api/apimodels/base/ — is_version means interpret the LoRA name as a version ID. Other name formats remain to be validated.
- https://github.com/Haidra-Org/AI-Horde/blob/main/README_return_codes.md — inpainting requires mask or alpha; ControlNet/inpainting mismatch documented. Alpha polarity and ControlNet preprocessing still require runtime evidence. Keep the inversion toggle and test a known two-region image.
- Worker allowlist cap of five is reported from Swagger by Telstar; keep defensive local cap, verify enforcement with schema/source or dry-run validation, never send unnecessary live jobs.
- https://aihorde.net/terms/ and https://aihorde.net/privacy/ — kudos are not currency; volunteer processing is not private. Official integration guide states known request IDs permit status/result retrieval; shared key owner can read submitted parameters of known requests. Never log secrets or share sensitive assets.
- https://aihorde.net/contribute/joining/ — requests are anonymized before worker dispatch, not a guarantee that prompt or source content is hidden.

## Findings for Telstar / Betamax
1. Branch nodes.py currently exposes an API-key STRING widget and arbitrary base_url, and Horde Config passes the resolved key to the client. Remove the key widget (environment only), restrict credential-bearing requests to the official HTTPS origin or an explicitly trusted separately configured origin; validate redirect behavior. Otherwise workflow JSON can save secrets or a crafted workflow can redirect a community key.
2. Horde Generate dry_run widget and method default False on the inspected branch. Make dry_run default True and enforce a separate environment-level real-generation opt-in during current testing. A starter workflow default alone does not prevent accidental dispatch.
3. Provide a minimal txt2img dry-run workflow without LoadImage, PreviewAny or GPU-dependent preprocessors. Mark any placeholder image output explicitly and avoid saving it as a successful result.
4. Verify worker allowlist fail-closed semantics on empty discovery and incompatible selected models; check actual returned worker_id against requested allowlist, blacklist separately.
5. Preserve original LICENSE and docs/DESIGN.md and public acknowledgment; CI must never receive the shared key. Use a local fixture to check IMAGE dtype/shape and downstream save.

## Stage A — dry-run-only gates
- [ ] A01 Record exact commit, Python and ComfyUI versions, OS and CPU-only launch command.
- [ ] A02 CI offline suite passes on Python 3.12 and 3.13; no secret or live POST.
- [ ] A03 CPU cloud ComfyUI imports all seven nodes with no errors or checkpoint/GPU requirement.
- [ ] A04 Minimal workflow opens, validates, queues; mock image is float32 BHWC RGB in [0,1], downstream Preview/Save works with fixture only.
- [ ] A05 Worker refresh route and UI list match filters; cap selection at five; empty targeted selection fails closed.
- [ ] A06 Anonymous dry_run returns estimate without queued generation; no real POST allowed by default.
- [ ] A07 Verify 429 handling, Retry-After, timeout, cancellation and faulted-before-done with mocks.
- [ ] A08 Verify credentials absent from saved graph, logs, repository and result downloads; untrusted base URLs/redirects blocked.
- [ ] A09 Starter graph uses dry-run by default; no required placeholder file in minimal workflow.
- [ ] A10 Review acknowledgement and MIT license preservation.

## Stage B — only after explicit maintainer approval
- [ ] B01 One small txt2img request returns real IMAGE; Preview and Save work; record sanitized worker/model and kudos.
- [ ] B02 One consenting compatible targeted worker returns matching UUID; no fallback.
- [ ] B03 One img2img test; one two-region inpaint test confirms mask polarity.
- [ ] B04 One known compatible LoRA version-ID test; record accepted identifier form.
- [ ] B05 One compatible ControlNet test with preprocessed map; separately verify raw-image semantics.
- [ ] B06 Cancellation of an authorized job and bounded timeout; no duplicate submission.
- [ ] B07 Compare dry-run estimate with actual kudos; explain variance.
- [ ] B08 Repeat minimal workflow on maintainer's CPU desktop after cloud validation.

Record each pass/fail with date, commit SHA, sanitized evidence, and tester. Do not check boxes on the basis of source inspection alone.
