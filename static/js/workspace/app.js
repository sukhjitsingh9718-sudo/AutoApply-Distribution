import {
  $,
  el,
  button,
  heading,
  empty,
  api,
  toast,
  remember,
  recalled,
  dialog,
} from "./ui.js";
import { discover } from "./jobs.js";
import { review } from "./review.js";
import {
  overview,
  analytics,
  automation,
  studio,
  profile,
  settings,
} from "./views.js";
import { applications } from "./tracking.js";
import { mountPreparationPanel } from "./preparation.js";
import { mountExternalReview } from "./external-review.js";

const titles = {
  dashboard: "Overview",
  discover: "Discover Jobs",
  shortlist: "Shortlisted Jobs",
  review: "Review Queue",
  studio: "CV Studio",
  applications: "Applications",
  analytics: "Analytics",
  automation: "Automation",
  profile: "Personal Profile",
  settings: "Settings",
};
const views = {
  dashboard: overview,
  discover,
  shortlist: (node, ctx) => discover(node, ctx, true),
  review,
  studio,
  applications,
  analytics,
  automation,
  profile,
  settings,
};
const ctx = {
  data: {},
  selected: null,
  reviewStage: 0,
  dirty: false,
  ready: false,
  legacyOpening: false,
  active: "dashboard",
};
let booted = false;
function mobileState() {
  const sidebar = document.querySelector(".sidebar");
  const closed =
    innerWidth < 768 &&
    !document.documentElement.classList.contains("mobile-nav-open");
  sidebar.inert = closed;
  $("mobile-navigation").setAttribute(
    "aria-expanded",
    String(!closed && innerWidth < 768),
  );
}
ctx.leave = () => {
  if (
    ctx.dirty &&
    !confirm("You have unsaved changes. Discard them and continue?")
  )
    return false;
  ctx.dirty = false;
  return true;
};
ctx.toggleTheme = () => {
  const dark = document.documentElement.dataset.theme !== "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  try {
    localStorage.setItem("autoapply-theme", dark ? "dark" : "light");
  } catch {
    /* Optional browser storage. */
  }
  $("theme-toggle").setAttribute(
    "aria-label",
    "Switch to " + (dark ? "light" : "dark") + " theme",
  );
};
function chrome(name) {
  $("current-page-title").textContent = titles[name] || "Advanced tools";
  for (const link of document.querySelectorAll("[data-workspace]")) {
    if (link.dataset.workspace === name)
      link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.documentElement.classList.remove("mobile-nav-open");
  mobileState();
  $("workspace-notifications").classList.add("hidden");
  mobileState();
}
ctx.navigate = (name, fromHash = false) => {
  if (!titles[name]) name = "dashboard";
  if (!ctx.leave()) {
    if (fromHash) history.replaceState(null, "", "#" + ctx.active);
    return false;
  }
  ctx.active = name;
  ctx.legacyOpening = false;
  $("app-screens").classList.add("workspace-hidden");
  $("workspace-content").classList.remove("hidden");
  chrome(name);
  if (!fromHash && location.hash !== "#" + name)
    history.pushState(null, "", "#" + name);
  ctx.render();
  remember("workspace", name);
  return true;
};
ctx.render = () => {
  if (!ctx.ready) return;
  const host = $("workspace-content");
  try {
    views[ctx.active](host, ctx);
  } catch (error) {
    host.replaceChildren(
      heading(
        "This view could not load",
        "Your data is retained. Refresh the workspace to try again.",
      ),
      empty(
        "Something needs attention",
        error.message,
        button("Retry", ctx.refresh, "primary"),
      ),
    );
  }
};
ctx.legacy = (name) => {
  if (!ctx.leave()) return;
  ctx.legacyOpening = true;
  window.switchScreen(name);
  $("workspace-content").classList.add("hidden");
  $("app-screens").classList.remove("workspace-hidden", "hidden");
  const parent =
    {
      resumes: "studio",
      "knowledge-base": "studio",
      analytics: "analytics",
      profile: "profile",
      settings: "settings",
      applications: "applications",
      dashboard: "automation",
    }[name] || "settings";
  chrome(parent);
  const screen = $("screen-" + name);
  if (screen && !screen.querySelector(".legacy-heading")) {
    const title = el("div", null, "legacy-heading");
    title.append(
      el(
        "h1",
        name === "settings"
          ? "Configuration & verified facts"
          : name === "profile"
            ? "Experience files"
            : name === "knowledge-base"
              ? "Verified experience library"
              : titles[name] || "Resume versions",
      ),
      el(
        "p",
        "Existing tools and supported workflows. Your data and approvals are preserved.",
      ),
      button("Back to " + titles[parent], () => ctx.navigate(parent)),
    );
    screen.prepend(title);
  }
  // Keep every existing control, but collapse long configuration cards into
  // named groups rather than presenting a wall of technical controls.
  if (name === "settings" && !screen.dataset.organized) {
    for (const card of [
      ...screen.querySelectorAll(
        ":scope > .settings-grid > .card,:scope > .card",
      ),
    ]) {
      const title = card.querySelector("h2,h3");
      if (!title) continue;
      const wrapper = el(
        "details",
        null,
        "panel settings-advanced section-space",
      );
      wrapper.append(el("summary", title.textContent));
      card.before(wrapper);
      wrapper.append(card);
    }
    screen.dataset.organized = "true";
  }
  ctx.legacyOpening = false;
};
const endpoints = {
  tracking: "/api/workspace/tracking",
  queue: "/api/operations",
  daily: "/api/workflow/summary",
  latest: "/api/search/latest",
  config: "/api/config",
  runtime: "/api/runtime",
  apps: "/api/applications?limit=200",
  metrics: "/api/workspace/metrics",
  task: "/api/workspace/windows-task",
  feed: "/api/feed?limit=12",
  originals: "/api/workspace/originals",
  generations: "/api/personalization/queue",
};
ctx.refresh = async (requested, { redraw = true } = {}) => {
  if (ctx.ready && ctx.dirty && !ctx.leave()) return ctx.data;
  const previous = ctx.ready;
  const keys =
    !previous || requested === "all"
      ? Object.keys(endpoints)
      : Array.isArray(requested)
        ? requested
        : ["queue", "runtime"];
  const results = await Promise.allSettled(
    keys.map((key) => api(endpoints[key])),
  );
  const failures = [];
  results.forEach((result, index) => {
    const key = keys[index];
    if (result.status === "fulfilled") ctx.data[key] = result.value;
    else failures.push(key);
  });
  if (
    failures.some((k) => ["queue", "config", "daily", "latest"].includes(k))
  ) {
    throw Error(
      "Some workspace data is unavailable. Refresh to retry; no saved data has been changed.",
    );
  }
  ctx.data = {
    tracking: [],
    apps: [],
    metrics: {},
    runtime: {},
    task: {},
    feed: [],
    originals: [],
    generations: {},
    ...ctx.data,
  };
  ctx.ready = true;
  $("review-nav-count").textContent =
    ctx.data.queue.counts?.cvs_awaiting_review || "";
  $("review-nav-count").classList.toggle(
    "hidden",
    !recalled("show-review-count", true),
  );
  const runtime = ctx.data.runtime;
  $("global-automation").textContent = runtime.paused
    ? "Automation paused"
    : runtime.stopped
      ? "Local work stopped"
      : "Automation ready";
  $("global-automation").dataset.warning = String(
    runtime.stopped || runtime.paused || false,
  );
  $("global-ai").textContent = runtime.ollama?.available
    ? "Local AI available"
    : "Free local fallback";
  $("global-ai").dataset.warning = String(!runtime.ollama?.available);
  if (failures.length)
    toast("Some status information is unavailable. Refresh to retry.", true);
  if (previous && redraw) ctx.render();
  return ctx.data;
};
setInterval(() => {
  if (!ctx.ready || ctx.dirty || document.hidden) return;
  const working = ctx.data.queue?.jobs?.some(j => ["queued", "running"].includes(j.preparation_state) || j.regeneration_started > Date.now()/1000-360) || ctx.data.generations?.requests?.some(r => ["queued", "running"].includes(r.state));
  if (working) {
    const redraw = ["dashboard", "review", "studio", "automation"].includes(ctx.active)
      && !document.querySelector("dialog[open]");
    ctx.refresh(["queue", "generations"], { redraw }).catch(() => {});
  }
}, 6000);
ctx.runDiscovery = async () => {
  toast(
    "Discovering permitted public sources. Existing cooldown and duplicate checks apply.",
  );
  await api("/api/search/discover", {});
  await ctx.refresh("all");
  toast("Discovery complete. Review the latest opportunities.");
  ctx.navigate("discover");
};
ctx.runWorkflow = async () => {
  toast(
    "Discovery and capped local CV preparation started. No applications will be submitted.",
  );
  await api("/api/workflow/run", {});
  await ctx.refresh("all");
  toast("Workflow completed or queued. Review the packets before approval.");
};

async function boot() {
  if (booted) return;
  booted = true;
  ctx.ready = false;
  $("product-shell").classList.remove("hidden");
  $("app-screens").classList.add("workspace-hidden");
  for (const link of document.querySelectorAll("[data-workspace]"))
    link.addEventListener("click", (e) => {
      e.preventDefault();
      ctx.navigate(link.dataset.workspace);
    });
  $("collapse-sidebar").onclick = () => {
    document.documentElement.classList.toggle("sidebar-collapsed");
    const collapsed =
      document.documentElement.classList.contains("sidebar-collapsed");
    $("collapse-sidebar").setAttribute("aria-expanded", String(!collapsed));
    $("collapse-sidebar").setAttribute(
      "aria-label",
      collapsed ? "Expand sidebar" : "Collapse sidebar",
    );
    try {
      localStorage.setItem(
        "autoapply-sidebar",
        collapsed ? "collapsed" : "expanded",
      );
    } catch {
      /* Optional. */
    }
  };
  $("mobile-navigation").onclick = () => {
    document.documentElement.classList.toggle("mobile-nav-open");
    mobileState();
    if (document.documentElement.classList.contains("mobile-nav-open"))
      document.querySelector("[data-workspace]")?.focus();
  };
  window.addEventListener("resize", mobileState);
  mobileState();
  const collapsed =
    document.documentElement.classList.contains("sidebar-collapsed");
  $("collapse-sidebar").setAttribute("aria-expanded", String(!collapsed));
  $("collapse-sidebar").setAttribute(
    "aria-label",
    collapsed ? "Expand sidebar" : "Collapse sidebar",
  );
  $("theme-toggle").onclick = ctx.toggleTheme;
  $("theme-toggle").setAttribute(
    "aria-label",
    "Switch to " +
      (document.documentElement.dataset.theme === "dark" ? "light" : "dark") +
      " theme",
  );
  document.querySelector(".topbar .avatar").onclick = (event) => {
    event.preventDefault();
    ctx.navigate("profile");
  };
  $("notifications-button").onclick = () => {
    const box = $("workspace-notifications"),
      counts = ctx.data.queue?.counts || {};
    box.replaceChildren(
      el("h3", "Action required"),
      el(
        "p",
        `${counts.cvs_awaiting_review || 0} CVs awaiting review.`,
        "subtle section-space",
      ),
      el(
        "p",
        `${counts.applications_ready_for_approval || 0} applications ready for approval.`,
        "subtle section-space",
      ),
      button("Open review queue", () => {
        box.classList.add("hidden");
        ctx.navigate("review");
      }),
    );
    box.classList.toggle("hidden");
  };
  $("global-stop").onclick = () => {
    const box = el("div");
    box.append(
      el(
        "div",
        "Emergency stop cancels local discovery and CV work, persists across restart, and disables application schedules. Resume does not reactivate them. An in-flight local AI call may take its bounded timeout to return.",
        "callout",
      ),
      button(
        "Confirm emergency stop",
        async () => {
          await api("/api/bot/emergency-stop", {});
          $("workspace-dialog").close();
          await ctx.refresh();
          toast(
            "Emergency stop saved. Schedules disabled; explicit recovery is required.",
          );
        },
        "danger",
      ),
    );
    dialog("Stop local automation?", box);
  };
  $("close-workspace-dialog").onclick = () => {
    if (ctx.leave()) $("workspace-dialog").close();
  };
  $("workspace-dialog").addEventListener("cancel", (event) => {
    if (!ctx.leave()) event.preventDefault();
  });
  $("global-search-form").onsubmit = (e) => {
    e.preventDefault();
    const search = $("global-search").value;
    const stored = recalled("discovery-filters", {});
    remember("discovery-filters", { ...stored, search });
    ctx.navigate("discover");
  };
  window.addEventListener("popstate", () =>
    ctx.navigate(location.hash.slice(1), true),
  );
  window.addEventListener("beforeunload", (event) => {
    if (ctx.dirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  document.addEventListener("keydown", (event) => {
    if (
      event.key === "/" &&
      !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)
    ) {
      event.preventDefault();
      $("global-search").focus();
    }
    if (event.key === "Escape") {
      document.documentElement.classList.remove("mobile-nav-open");
      mobileState();
      $("workspace-notifications").classList.add("hidden");
    }
  });
  try {
    await ctx.refresh();
    mountApplicationQueues();
    ctx.navigate(
      location.hash.slice(1) ||
        (location.pathname === "/operations" ? "review" : "dashboard"),
      true,
    );
  } catch (error) {
    $("workspace-content").replaceChildren(
      empty(
        "The workspace is temporarily unavailable",
        error.message,
        button(
          "Retry",
          async () => {
            await ctx.refresh();
            mountApplicationQueues();
            ctx.navigate("dashboard");
          },
          "primary",
        ),
      ),
    );
  }
}
window.addEventListener("autoapply:ready", boot);
window.addEventListener("autoapply:legacy-screen", (event) => {
  if (booted && !ctx.legacyOpening && ctx.ready) ctx.legacy(event.detail);
});

function mountApplicationQueues() {
  if (ctx.openPreparationPlan) return;
  async function openReview(packetId, stage, closePanel) {
    try {
      if (!ctx.leave()) return;
      await ctx.refresh(["queue", "generations"]);
      if (!ctx.data.queue.jobs.some(job => job.id === packetId)) {
        toast("This application packet is no longer available.", true);
        return;
      }
      ctx.selected = packetId;
      ctx.reviewStage = stage;
      closePanel();
      ctx.navigate("review");
    } catch (error) {
      toast(error.message, true);
    }
  }
  ctx.openPreparationPlan = mountPreparationPanel(openReview, closePanel => {
    if (ctx.navigate("studio")) closePanel();
  });
  ctx.openExternalReview = mountExternalReview(openReview);
}
