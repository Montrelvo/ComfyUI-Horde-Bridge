// ComfyUI frontend extension for "ComfyUI AI Horde Workers".
// Adds a "Refresh Horde workers" button to the Horde Worker Discovery node. The button calls the
// read-only backend route GET /horde/workers (nodes.py) and shows the live result on the node.
// It never sends the API key from the browser: the backend route uses the AI_HORDE_API_KEY env var
// (or the anonymous key). Read-only; queues nothing.
// UNTESTED inside a real ComfyUI frontend (written against the documented registerExtension API).
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const DISCOVERY_NODE = "HordeWorkerDiscovery";
const PANEL_NAME = "horde_worker_panel";

function widgetValue(node, name, fallback) {
  const w = (node.widgets || []).find((w) => w.name === name);
  return w === undefined || w.value === undefined ? fallback : w.value;
}

function buildQuery(node) {
  const q = new URLSearchParams();
  for (const [widget, param] of [
    ["require_img2img", "img2img"],
    ["require_inpainting", "inpainting"],
    ["require_lora", "lora"],
    ["require_controlnet", "controlnet"],
    ["require_post_processing", "require_post_processing"],
    ["trusted_only", "trusted_only"],
  ]) {
    if (widgetValue(node, widget, false)) q.set(param, "true");
  }
  const mc = String(widgetValue(node, "model_contains", "")).trim();
  if (mc) q.set("model_contains", mc);
  const nc = String(widgetValue(node, "name_contains", "")).trim();
  if (nc) q.set("name_contains", nc);
  const minPx = Number(widgetValue(node, "min_max_pixels", 0));
  if (Number.isFinite(minPx) && minPx > 0) q.set("min_max_pixels", String(Math.trunc(minPx)));
  q.set("sort", String(widgetValue(node, "sort_by", "performance")));
  q.set("limit", String(widgetValue(node, "limit", 25)));
  return q.toString();
}

function ensurePanel(node) {
  let panel = (node.widgets || []).find((w) => w.name === PANEL_NAME);
  if (panel) return panel;
  if (typeof node.addDOMWidget === "function") {
    const el = document.createElement("textarea");
    el.readOnly = true;
    el.spellcheck = false;
    el.style.cssText = "width:100%;height:100%;resize:none;font:11px monospace;background:#1e1e1e;color:#ddd;";
    el.value = 'Press "Refresh Horde workers" to list live workers.';
    panel = node.addDOMWidget(PANEL_NAME, "customtext", el, { serialize: false });
    panel._el = el;
  } else {
    // Fallback for frontends without addDOMWidget: a read-only text widget.
    panel = node.addWidget("text", PANEL_NAME, "", () => {}, { serialize: false });
  }
  return panel;
}

function setPanel(panel, text) {
  if (panel._el) panel._el.value = text;
  else panel.value = text;
}

function formatWorkers(data) {
  const ws = (data && data.workers) || [];
  if (!ws.length) return "No online image workers matched these filters.";
  const lines = [ws.length + " worker(s) matched - refreshed " + new Date().toLocaleTimeString()];
  for (const w of ws) {
    const caps = ["img2img", "inpainting", "lora", "controlnet", "post_processing"].filter((c) => w[c]).join(",");
    lines.push(w.name + "  [" + w.id + "]");
    lines.push("   " + (w.performance_text || w.performance) + " | threads " + w.threads + " | kudos " + Math.round(w.kudos_rewards || 0) + " | " + caps);
    const models = w.models || [];
    lines.push("   models: " + models.slice(0, 4).join(", ") + (models.length > 4 ? " ..." : ""));
  }
  return lines.join("\n");
}

async function refresh(node) {
  const panel = ensurePanel(node);
  setPanel(panel, "Loading Horde workers...");
  node.setDirtyCanvas(true, true);
  try {
    const res = await api.fetchApi("/horde/workers?" + buildQuery(node), { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    setPanel(panel, formatWorkers(await res.json()));
  } catch (err) {
    setPanel(panel, "Could not load workers: " + (err && err.message ? err.message : err));
  }
  node.setDirtyCanvas(true, true);
}

app.registerExtension({
  name: "telstar.horde_workers.refresh",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== DISCOVERY_NODE) return;
    const onCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onCreated ? onCreated.apply(this, arguments) : undefined;
      const node = this;
      if (!(node.widgets || []).some((w) => w.name === "Refresh Horde workers")) {
        node.addWidget("button", "Refresh Horde workers", null, () => refresh(node), { serialize: false });
        ensurePanel(node);
        const size = node.computeSize();
        node.setSize([Math.max(node.size[0], 320), Math.max(node.size[1], size[1] + 140)]);
      }
      return r;
    };
  },
});
