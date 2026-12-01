export const $ = (id) => document.getElementById(id);
export function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (tag === "pre") node.tabIndex = 0;
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}
export const readable = (value) =>
  ({
    potential_match: "Potential match",
    strong_match: "Strong match",
    manual_review: "Manual review",
    manually_blocked: "Needs attention",
    active_public_feed: "Listed as active",
    active_manual_review: "Manually verified",
    unknown: "Not verified",
    india: "India eligible",
    worldwide: "Worldwide remote",
    restricted: "Geographically restricted",
    semantic_source_retrieval: "Semantic retrieval · local Ollama",
    deterministic_source_retrieval: "Verified deterministic selection",
    verified_source_selection: "Verified source selection",
    uncertain: "Uncertain · reconcile before retry",
    prepared: "Prepared for review",
    applied: "Submitted",
    error: "Failed",
    false: "Not approved",
    true: "Approved",
  })[String(value)] ||
  String(value ?? "Not recorded")
    .replaceAll("_", " ")
    .replace(/^./, (c) => c.toUpperCase());
export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/static/icons.svg#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}
export function button(text, handler, kind = "secondary") {
  const node = el("button", text, kind + "-button");
  node.type = "button";
  node.onclick = async () => {
    if (node.disabled) return;
    node.disabled = true;
    try {
      await handler();
    } catch (error) {
      toast(error.message, true);
    } finally {
      if (node.isConnected) node.disabled = false;
    }
  };
  return node;
}
export function toast(message, error = false) {
  const box = $("workspace-toast");
  box.textContent = message;
  box.dataset.error = String(error);
  box.classList.remove("hidden");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(
    () => box.classList.add("hidden"),
    error ? 10000 : 5000,
  );
}
export async function api(path, data, method = "POST") {
  const response = await fetch(
    path,
    data === undefined
      ? {}
      : {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        },
  );
  let value;
  try {
    value = await response.json();
  } catch {
    throw Error(
      "The server returned an unreadable response. Refresh and try again.",
    );
  }
  if (!response.ok)
    throw Error(
      typeof value.error === "string"
        ? value.error
        : "This action could not be completed. Check your settings and retry.",
    );
  return value;
}
export function badge(value) {
  const type = [
    "strong_match",
    "india",
    "worldwide",
    "submitted",
    "applied",
    "complete",
    "approved",
  ].includes(value)
    ? "green"
    : ["potential_match", "prepared", "semantic_source_retrieval"].includes(
          value,
        )
      ? "blue"
      : ["rejected", "failed", "error", "restricted", "expired"].includes(value)
        ? "red"
        : "amber";
  return el("span", readable(value), "badge badge-" + type);
}
export function heading(title, subtitle, actions = []) {
  const box = el("div", null, "page-heading"),
    copy = el("div");
  copy.append(
    el("p", "YOUR WORKSPACE", "eyebrow"),
    el("h1", title),
    el("p", subtitle),
  );
  const controls = el("div", null, "heading-actions");
  controls.append(...actions);
  box.append(copy, controls);
  return box;
}
export function panel(title, description) {
  const box = el("section", null, "panel"),
    header = el("div", null, "panel-header"),
    copy = el("div");
  copy.append(el("h2", title));
  if (description) copy.append(el("p", description));
  header.append(copy);
  box.append(header);
  return box;
}
export function empty(title, description, action) {
  const box = el("div", null, "empty-state");
  box.append(icon("search"), el("h3", title), el("p", description));
  if (action) box.append(action);
  return box;
}
export function link(text, url) {
  const a = el("a", text);
  try {
    const parsed = new URL(url, location.href);
    if (!["https:", "http:"].includes(parsed.protocol)) throw Error();
    a.href = parsed.href;
  } catch {
    a.removeAttribute("href");
    a.textContent += " · URL unavailable";
  }
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
export function field(label, type = "text", value = "") {
  const wrap = el("label", null, "field-label");
  wrap.append(el("span", label));
  const input = el(
    type === "textarea" ? "textarea" : "input",
    null,
    type === "textarea" ? "workspace-textarea" : "workspace-input",
  );
  if (type !== "textarea") input.type = type;
  input.value = value ?? "";
  input.setAttribute("aria-label", label);
  wrap.append(input);
  return { wrap, input };
}
export function select(label, options, value = "") {
  const wrap = el("label", null, "field-label");
  wrap.append(el("span", label));
  const input = el("select", null, "workspace-select");
  input.setAttribute("aria-label", label);
  for (const [key, text] of options) {
    const option = el("option", text);
    option.value = key;
    input.append(option);
  }
  input.value = value;
  wrap.append(input);
  return { wrap, input };
}
export function diagnostics(label, value) {
  const box = el("details", null, "diagnostics");
  box.append(
    el("summary", label),
    el(
      "pre",
      typeof value === "string" ? value : JSON.stringify(value, null, 2),
    ),
  );
  return box;
}
export function dialog(title, content) {
  const modal = $("workspace-dialog");
  $("workspace-dialog-title").textContent = title;
  $("workspace-dialog-body").replaceChildren(content);
  if (!modal.open) modal.showModal();
}
export function definition(values) {
  const dl = el("dl", null, "definition-list");
  for (const [label, value] of values)
    dl.append(el("dt", label), el("dd", value ?? "Not recorded"));
  return dl;
}
export function date(value) {
  if (!value) return "Not recorded";
  const d = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isNaN(d.getTime())
    ? "Not recorded"
    : d.toLocaleDateString(undefined, {
        day: "numeric",
        month: "short",
        year: "numeric",
      });
}
export function bars(rows) {
  const box = el("div");
  const max = Math.max(1, ...rows.map(([, count]) => Number(count) || 0));
  for (const [label, count] of rows) {
    const row = el("div", null, "funnel-row"),
      track = el("div", null, "bar-track"),
      fill = el("div", null, "bar-fill");
    fill.style.width = (Math.max(0, Number(count) || 0) / max) * 100 + "%";
    track.append(fill);
    row.append(el("span", label), track, el("strong", count));
    box.append(row);
  }
  return box;
}
export function remember(key, value) {
  try {
    localStorage.setItem("autoapply-" + key, JSON.stringify(value));
  } catch {
    /* Storage may be disabled. */
  }
}
export function recalled(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem("autoapply-" + key)) ?? fallback;
  } catch {
    return fallback;
  }
}
