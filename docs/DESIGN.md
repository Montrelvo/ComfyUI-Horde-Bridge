# Original design proposal and roadmap

## Theory and architecture

The system delegates an entire supported inference operation, rather than combining the VRAM of two computers. The local ComfyUI installation handles orchestration and lightweight operations; the remote worker loads and executes the model.

```text
ComfyUI → worker/model discovery → generator parameters
        → AI Horde REST API → eligible remote worker
        → status polling → image and metadata → native ComfyUI IMAGE
```

The proposed separate direct bridge would allow requester, worker and hybrid modes with authenticated pairing, queues, capability negotiation, quotas and an encrypted connection. It would be a separate backend, not an assumption about the public Horde API.

## API map

Base: `https://aihorde.net/api/v2`.

| Method | Path | Purpose |
|---|---|---|
| GET | /workers | Discover workers |
| GET | /workers/{worker_id} | Inspect worker |
| GET | /workers/page | Registered worker listing |
| GET | /status/models | Discover models |
| POST | /generate/async | Submit image job |
| GET | /generate/check/{id} | Poll progress |
| GET | /generate/status/{id} | Retrieve image |
| DELETE | /generate/status/{id} | Cancel job |
| POST | /generate/text/async | Future text generation |
| GET | /generate/text/status/{id} | Future text results |
| POST | /interrogate/async | Future interrogation |

The communication layer is independent of ComfyUI. The node layer converts generation settings into a REST payload, polls for completion, decodes a URL or base64 image, and produces a CPU float32 tensor in BHWC layout. Comma-separated worker IDs form an allowlist, not a reservation. Compatibility, online status and service policies still apply. A restricted shared key may additionally constrain worker/model access; it is not a private transport.

## Scope and limitations

Horde supports defined image operations such as text-to-image and, subject to compatible models and workers, image-to-image, inpainting, LoRAs, ControlNet and selected post-processing. Text and interrogation have distinct API endpoints. Arbitrary ComfyUI graphs, custom Python execution, arbitrary latent manipulation, video workflows and pooled VRAM are not implemented by this bridge. A direct private ComfyUI backend could address some of these limitations.

## Roadmap

| Version | Deliverable |
|---|---|
| 0.1.0 | Worker and model discovery |
| 0.1.1 | Remote image generation and preview |
| 0.1.2 | Worker targeting and returned UUID verification |
| 0.1.3 | Standard node integration |
| 0.2.0 | Graphical refreshable worker/model selectors |
| 0.2.1 | Capability validation, authentication configuration |
| 0.2.2 | Image-to-image, inpainting, LoRAs and compatible controls |
| 0.3.0 | Text and interrogation |
| 0.4.0 | Preferred worker groups and automatic routing |
| 0.5.0 | Private authenticated ComfyUI execution backend |
| 1.0.0 | Unified backend interface (Horde, private, cloud, local) |

## Implementation decisions

The three initial nodes are bundled together. Dedicated worker selector, connection, result collector and automatic router nodes remain future work; currently generation owns submission, polling and collection. Compared with the conversational prototype, discovery nodes are terminal-visible output nodes, worker UUIDs are validated, the allowlist flag is explicit, cancellation is attempted on polling failures and job IDs are included in metadata. These changes are untested against a live worker. The eventual private execution backend must restrict authorized users, permitted workflows and resources, and must not expose an unauthenticated ComfyUI server to the public internet.
