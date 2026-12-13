# ComfyUI Horde Bridge

## Why this project exists

Generative AI workflows should not be limited to people who can afford a high-end GPU or recurring commercial API charges. ComfyUI already supports remote services, but many operate on paid subscriptions or usage-based credits. AI Horde provides a different model: a community pool of voluntarily contributed computational resources, coordinated through a shared service and its kudos system.

This public project connects ComfyUI to that existing pool. A user with modest hardware can construct a workflow locally, discover compatible remote workers, submit a supported generation request, and receive the result as a native ComfyUI image for further processing. Public development is intended to maximize community utility, transparency and opportunities for contribution. This is an independent integration, not an official AI Horde or ComfyUI project.

A longer-term objective is to let consenting individuals target known workers or use a separate authenticated private execution backend. The project does not aim to bypass Horde rules, reserve volunteer hardware without permission, or aggregate remote VRAM.

## Prototype 0.1

- **Horde Worker Browser:** active image workers, optional model filter; JSON printed in the ComfyUI terminal and returned as a string.
- **Horde Model Browser:** advertised models; JSON printed in the terminal and returned as a string.
- **Horde Image Generator:** text-to-image, optional worker UUID allowlist, polling, CPU image conversion and metadata output.

This is a prototype, not a production release. Public Horde requests are not confidential; `shared: false` does not prevent the service or executing worker from seeing the request. Anonymous access and registered keys are subject to the Horde's eligibility, priority, availability and kudos rules. No paid API subscription is required by this extension itself.

## Installation (Windows portable)

Place this directory under `ComfyUI/custom_nodes/ComfyUI-Horde-Bridge`. From the portable installation root in PowerShell:

```powershell
.\python_embeded\python.exe -m pip install -r .\ComfyUI\custom_nodes\ComfyUI-Horde-Bridge\requirements.txt
$env:AI_HORDE_API_KEY = 'YOUR_API_KEY'
```

Launch ComfyUI normally from that same shell. Without a key the prototype uses the anonymous Horde key. Do not commit keys or paste them into a workflow. Standard ComfyUI installations already provide PyTorch.

## First test

1. Add Horde Model Browser and Horde Worker Browser from the AI Horde/Discovery menu; queue and inspect the terminal output.
2. Add Horde Image Generator; enter an exact advertised model name (the default is illustrative and may be unavailable).
3. Connect its IMAGE output to Preview Image. Use a simple prompt, 512×512, 20 steps, and an empty worker list for public selection.
4. For a targeted test, enter a known, consenting, compatible worker UUID. Verify the returned metadata identifies that worker. No public fallback is intended for a nonempty valid allowlist.
5. Check failure cases: unavailable worker, unsupported model, timeout and bad UUID. Do not repeatedly submit jobs unnecessarily.

No checkpoint loader, CLIP, KSampler or VAE decoder is required for the remote generation itself. Subsequent local nodes may still require substantial GPU resources.

See [design and roadmap](docs/DESIGN.md) for the original proposal and implementation notes.

## Status

Python syntax checked locally; live Horde submission and ComfyUI integration not tested. No live generation has been requested. A graphical browser, interrupt-aware polling, stronger network and image-size limits, and automated tests are outstanding. The project is licensed under MIT.

## References

- https://aihorde.net/api/
- https://github.com/Haidra-Org/AI-Horde/blob/main/README_integration.md
- https://haidra-org.github.io/AI-Horde/reference/shared_keys_and_account_links/
- https://docs.comfy.org/custom-nodes/walkthrough

## License and downstream freedom

This project is released under the [MIT License](LICENSE) (SPDX: MIT). The maintainer expressly intends to permit modification, redistribution, adaptation, commercial use, and sublicensing. Downstream developers are free to choose different licensing terms for their own additions and derivative projects, including proprietary or copyleft terms. There is no requirement to publish modifications or keep a derivative project open source. Copies or substantial portions of the original MIT-licensed software must retain its copyright and permission notices. Third-party components remain subject to their respective licenses.

This explanation adds no conditions to the MIT License. Downstream maintainers are responsible for their own changes and distributions; the original software is provided as is, subject to the warranty and liability disclaimer in LICENSE.
