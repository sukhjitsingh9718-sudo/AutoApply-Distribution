import {
  el,
  button,
  badge,
  heading,
  panel,
  empty,
  field,
  select,
  definition,
  readable,
  date,
  diagnostics,
  api,
  toast,
  dialog,
  bars,
  link,
  recalled,
  remember,
} from "./ui.js";
import { listingRows } from "./jobs.js";
import { comparison, pdfPreview, stage } from "./review.js";
import { openInsights } from "./career.js";
import { authenticatedFileUrl, downloadAuthenticatedFile } from "../auth.js";

function metric(label, value, note, iconName = "grid") {
  const box = el("article", null, "metric"),
    top = el("div", null, "metric-top");
  top.append(el("span", label), el("span", null, "metric-icon"));
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"),
    use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/static/icons.svg#" + iconName);
  svg.append(use);
  top.lastChild.append(svg);
  box.append(top, el("div", value ?? "—", "metric-value"), el("small", note));
  return box;
}
function activity(rows) {
  const list = el("ul", null, "timeline");
  for (const row of rows.slice(0, 6)) {
    const item = el("li"),
      text = el("div");
    text.append(
      el(
        "span",
        row.job_title
          ? readable(row.event_type) + " · " + row.job_title
          : readable(row.event_type),
      ),
      el(
        "small",
        (row.company ? row.company + " · " : "") + date(row.created_at),
      ),
    );
    item.append(el("span", null, "timeline-dot"), text);
    list.append(item);
  }
  return rows.length
    ? list
    : el(
        "p",
        "Your activity timeline will appear after the first operation.",
        "subtle",
      );
}
function actionItem(title, description, label, fn) {
  const item = el("div", null, "action-item"),
    copy = el("div");
  copy.append(el("strong", title), el("p", description));
  item.append(el("span", "!", "round-icon"), copy, button(label, fn));
  return item;
}
export function overview(container, ctx) {
  const d = ctx.data,
    today = d.daily,
    q = d.queue.counts || {},
    rows = listingRows(d);
  container.replaceChildren(
    heading(
      "A clearer path to your next role.",
      "Your job search at a glance. Local automation, with you in control.",
      [
        button("Review queue", () => ctx.navigate("review")),
        button("Run job discovery", ctx.runDiscovery, "primary"),
      ],
    ),
  );
  const metrics = el("div", null, "metrics-grid");
  metrics.append(
    metric(
      "Jobs discovered today",
      today.discovered_jobs,
      "Today · " + (today.date || "no run recorded"),
      "search",
    ),
    metric(
      "Unique new vacancies",
      today.new_jobs,
      "First observed today",
      "bookmark",
    ),
    metric(
      "Shortlisted opportunities",
      q.strong_matches + q.potential_matches || 0,
      "Current prepared queue · all dates",
      "check",
    ),
    metric(
      "CVs awaiting review",
      q.cvs_awaiting_review || 0,
      "Current queue · your approval needed",
      "file",
    ),
  );
  container.append(metrics);
  const quick = el("div", null, "toolbar");
  quick.append(
    button("Review new opportunities", () => ctx.navigate("discover")),
    button("Generate personalized CV", () => ctx.navigate("shortlist")),
    button("View application history", () => ctx.navigate("applications")),
  );
  container.append(quick);
  const pipeline = panel(
    "Application pipeline",
    "Historical prepared queue and recent stored applications; separate from today's discovery",
  );
  pipeline.append(
    bars([
      ["Strong in queue", q.strong_matches || 0],
      ["Potential in queue", q.potential_matches || 0],
      [
        "Manual review",
        d.queue.jobs.filter((j) => j.operational_category === "manual_review")
          .length,
      ],
      [
        "Awaiting approval",
        d.queue.jobs.filter((j) => !j.application_approved).length,
      ],
      ["Submitted", d.apps.filter((a) => a.status === "applied").length],
      [
        "Failed / blocked",
        new Set([
          ...d.queue.jobs
            .filter((j) => j.blockers.length)
            .map((j) => j.job.apply_url),
          ...d.apps
            .filter((a) =>
              ["error", "manual_required", "uncertain"].includes(a.status),
            )
            .map((a) => a.apply_url),
        ]).size,
      ],
    ]),
  );
  container.append(pipeline, el("div", null, "section-space"));
  const grid = el("div", null, "overview-grid"),
    funnel = panel(
      "Discovery funnel",
      "Latest stored search · " +
        (d.latest.checked_at
          ? date(d.latest.checked_at)
          : "No search recorded"),
    ),
    counts = d.latest.categories || {};
  funnel.append(
    bars([
      ["Discovered", d.latest.unique_candidates ?? rows.length],
      ["Strong matches", counts.strong_match ?? 0],
      ["Potential matches", counts.potential_match ?? 0],
      ["Needs review", counts.manual_review ?? 0],
      ["Not suitable", counts.rejected ?? 0],
    ]),
  );
  const legend = el("div", null, "legend");
  legend.append(
    el(
      "span",
      "Eligibility rules remain enforced. Missing information stays visible.",
    ),
  );
  funnel.append(legend);
  const actions = panel("Your next actions");
  const packets = d.queue.jobs.filter(job => !job.actionable_hold_reason);
  const ready = packets.filter(job => job.completion_state === "ready_for_authorization");
  const cvReview = packets.filter(job => job.completion_state === "awaiting_cv");
  const manual = packets.filter(job => ["employer_restriction", "manual_form_review"].includes(job.completion_state));
  const shared = (d.queue.candidate_checklist || []).filter(item => item.shareable && item.applications.length > 1);
  const waiting = today.waiting_for_cv ?? d.generations?.requests?.filter(item => ["queued", "running"].includes(item.state)).length ?? 0;
  const now = new Date();
  const todayLocal = [now.getFullYear(), now.getMonth() + 1, now.getDate()]
    .map(value => String(value).padStart(2, "0")).join("-");
  const tracking = (d.tracking || []).filter(row => !row.archived);
  const followUps = tracking.filter(row => row.follow_up && row.follow_up.slice(0, 10) <= todayLocal)
    .sort((a, b) => a.follow_up.localeCompare(b.follow_up));
  const interviews = tracking.filter(row => row.interview_at && row.interview_at.slice(0, 10) >= todayLocal)
    .sort((a, b) => a.interview_at.localeCompare(b.interview_at));
  const openPacket = (job, step) => {
    ctx.selected = job.id;
    ctx.reviewStage = step;
    ctx.navigate("review");
  };
  const openHistory = row => {
    ctx.trackingFocusId = row.application_id;
    ctx.navigate("applications");
  };
  const next = [
    [ready.length, "applications ready for authorization", "Review one application", () => openPacket(ready[0], 3)],
    [followUps.length, "follow-ups due", "Open oldest follow-up", () => openHistory(followUps[0])],
    [interviews.length, "upcoming interviews", "Open next interview", () => openHistory(interviews[0])],
    [cvReview.length, "CVs awaiting approval", "Review first CV", () => openPacket(cvReview[0], 1)],
    [shared.length, "shared factual questions", "Confirm answers", () => { ctx.revealChecklist = true; ctx.navigate("review"); }],
    [manual.length, "employer forms need manual handling", "Review form", () => openPacket(manual[0], 0)],
    [waiting, "CVs awaiting generation", "Open preparation queue", () => { ctx.studioTab = "queue"; ctx.navigate("studio"); }],
  ];
  for (const [count, label, linkText, open] of next)
    if (count) actions.append(actionItem(`${count} ${label}`, "", linkText, open));
  if (!next.some(([count]) => count))
    actions.append(el("p", "No decisions are waiting. Run discovery to check for fresh opportunities.", "subtle"));
  const priority = rows.filter(row => row.opportunity?.priority >= 80).length;
  const foreign = rows.filter(row => row.opportunity?.compensation_status === "FOREIGN_CURRENCY_MENTIONED").length;
  const received = d.apps.filter(row => ["interview", "interviewed", "interviewing", "rejected", "offer", "accepted", "employer_response", "assessment_requested"].includes(row.status)).length;
  const limit = d.config.discovery_plan?.max_cvs_per_day;
  actions.append(definition([
    ["High-priority opportunities · latest search", priority],
    ["Foreign-currency mentions · latest search", foreign],
    ["Employer outcomes recorded · recent history", received],
    ["CVs prepared today", limit == null ? today.generated_cvs : `${today.generated_cvs ?? 0} of ${limit}`],
  ]));
  grid.append(funnel, actions);
  container.append(grid);
  const bottom = el("div", null, "overview-grid"),
    trend = panel(
      "Discovery activity",
      "Stored daily activity · cached listings deduplicated within each day",
    );
  if (d.metrics.discovery_trend?.length)
    trend.append(
      bars(
        d.metrics.discovery_trend
          .slice(-7)
          .map((r) => [date(r.date), r.discovered]),
      ),
    );
  else
    trend.append(
      empty(
        "Your trend starts with the next run",
        "No historical discovery activity is stored yet.",
      ),
    );
  const schedule = panel(
    "Automation, on your terms",
    "Daily discovery and local CV drafts",
  );
  schedule.append(
    definition([
      [
        "Daily plan",
        d.config.discovery_plan?.enabled
          ? d.config.discovery_plan.daily_time + " · India time"
          : "Inactive",
      ],
      [
        "Next Windows run",
        d.task.available ? dateTime(d.task.next_run) : "Not available",
      ],
      [
        "CV limit",
        (d.config.discovery_plan?.max_cvs_per_run ?? "—") + " drafts per run",
      ],
      ["Submissions", "Always individually approved"],
    ]),
  );
  schedule.append(
    el("div", null, "section-space"),
    button("Manage automation", () => ctx.navigate("automation")),
  );
  bottom.append(trend, schedule);
  container.append(bottom);
  const breakdown = el("div", null, "two-column"),
    roles = {},
    sources = {};
  for (const row of rows) {
    const role = readable(
      row.profile_id || row.role_profile || row.job.category || "Not recorded",
    );
    roles[role] = (roles[role] || 0) + 1;
    const source = readable(row.job.platform);
    sources[source] = (sources[source] || 0) + 1;
  }
  for (const [title, description, items] of [
    [
      "Matches by professional category",
      "Latest stored cohort; no inferred categories",
      Object.entries(roles),
    ],
    [
      "Discovery sources",
      "Latest stored listings; count is not a source quality rating",
      Object.entries(sources),
    ],
    [
      "CV generation",
      "Actual recorded engines, including unknown and fallback",
      Object.entries(d.metrics.cv_engines || {}).map(([key, value]) => [
        readable(key),
        value,
      ]),
    ],
  ]) {
    const box = panel(title, description);
    box.append(
      items.length
        ? bars(items)
        : empty(
            "No recorded data",
            "This summary appears when corresponding records are stored.",
          ),
    );
    breakdown.append(box);
  }
  container.append(breakdown);
  const timeline = panel("Recent activity", "Actual recorded events");
  timeline.append(activity(d.feed));
  container.append(timeline);
}

export function analytics(container, ctx) {
  const d = ctx.data,
    rows = listingRows(d),
    counts = d.latest.categories || {},
    sources = {},
    roles = {};
  for (const row of rows) {
    const source = readable(row.job.platform);
    sources[source] = (sources[source] || 0) + 1;
    const role = readable(
      row.profile_id || row.role_profile || row.job.category || "Not recorded",
    );
    roles[role] = (roles[role] || 0) + 1;
  }
  const distribution = { "0-39": 0, "40-59": 0, "60-79": 0, "80-100": 0 };
  for (const row of rows) {
    if (typeof row.score === "number") {
      const bucket =
        row.score < 40
          ? "0-39"
          : row.score < 60
            ? "40-59"
            : row.score < 80
              ? "60-79"
              : "80-100";
      distribution[bucket]++;
    }
  }
  const statuses = {};
  for (const row of d.apps)
    statuses[readable(row.status)] = (statuses[readable(row.status)] || 0) + 1;
  container.replaceChildren(
    heading(
      "Analytics",
      "Understand your search using recorded activity, not assumed outcomes.",
      [button("Career insights", openInsights), button("Refresh analytics", () => ctx.refresh("all"))],
    ),
  );
  const top = el("div", null, "metrics-grid");
  top.append(
    metric(
      "Latest discovered listings",
      d.latest.unique_candidates ?? rows.length,
      "Latest stored cohort",
      "search",
    ),
    metric(
      "Eligible shortlist",
      (counts.strong_match || 0) + (counts.potential_match || 0),
      "Provisional · verify the employer",
      "check",
    ),
    metric(
      "Generated CV records",
      Object.values(d.metrics.cv_engines || {}).reduce((a, b) => a + b, 0),
      "Up to 100 completed records",
      "file",
    ),
    metric(
      "Average CV generation",
      d.metrics.cv_average_seconds === null ||
        d.metrics.cv_average_seconds === undefined
        ? "—"
        : d.metrics.cv_average_seconds + "s",
      d.metrics.cv_timed_samples + " timed samples",
      "clock",
    ),
  );
  container.append(top);
  const grid = el("div", null, "two-column");
  for (const [title, description, data] of [
    [
      "Matches by classification",
      "Latest listing cohort",
      Object.entries(counts).map(([k, v]) => [readable(k), v]),
    ],
    [
      "Jobs by source",
      "Unique listings in the latest stored cohort",
      Object.entries(sources),
    ],
    [
      "Professional categories",
      "Source-recorded categories; missing metadata is not inferred",
      Object.entries(roles),
    ],
    [
      "Generation engines",
      "Actual recorded engine, including unknown and fallback",
      Object.entries(d.metrics.cv_engines || {}).map(([k, v]) => [
        readable(k),
        v,
      ]),
    ],
    [
      "Application outcomes",
      "Stored applications only; no inferred success rate",
      Object.entries(statuses),
    ],
    [
      "Suitability distribution",
      "Existing matcher scores; this view does not modify suitability",
      Object.entries(distribution),
    ],
  ]) {
    const box = panel(title, description);
    box.append(
      data.length
        ? bars(data)
        : empty(
            "No data recorded",
            "This chart will populate when corresponding records exist.",
          ),
    );
    grid.append(box);
  }
  const trend = panel(
    "Daily discovery and shortlisting",
    "Stored runs · no synthetic historical points",
  );
  if (d.metrics.discovery_trend?.length) {
    const table = el("table", null, "workspace-table"),
      thead = el("thead"),
      tr = el("tr");
    for (const name of ["Date", "Discovered", "Shortlisted"])
      tr.append(el("th", name));
    thead.append(tr);
    table.append(thead);
    const body = el("tbody");
    for (const row of d.metrics.discovery_trend) {
      const line = el("tr");
      line.append(
        el("td", date(row.date)),
        el("td", row.discovered),
        el("td", row.shortlisted),
      );
      body.append(line);
    }
    table.append(body);
    trend.append(table);
  } else
    trend.append(
      empty(
        "No historical activity",
        "Run discovery to start a recorded trend.",
      ),
    );
  grid.append(trend);
  const weekly = panel(
    "Weekly discovery",
    "Unique listing URLs within each ISO week",
  );
  weekly.append(
    d.metrics.weekly_discovery?.length
      ? bars(d.metrics.weekly_discovery.map((r) => [r.week, r.discovered]))
      : empty(
          "No weekly history",
          "Weekly trends appear after stored discovery runs.",
        ),
  );
  grid.append(weekly);
  container.append(
    grid,
    el(
      "p",
      d.metrics.scope || "Historical data is limited to stored operations.",
      "subtle section-space",
    ),
    button("Open detailed application analytics", () =>
      ctx.legacy("analytics"),
    ),
  );
}

function dateTime(value) {
  if (!value) return "Not recorded";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? "Not recorded"
    : parsed.toLocaleString();
}
export function automation(container, ctx) {
  const d = ctx.data,
    plan = d.config.discovery_plan || {},
    weekly = d.config.bot?.schedule || {},
    runtime = d.runtime;
  container.replaceChildren(
    heading(
      "Automation",
      "A reliable daily routine. You retain control of every application.",
      [
        button("Refresh status", () => ctx.refresh("all")),
        button("Run now", ctx.runWorkflow, "primary"),
      ],
    ),
  );
  const status = el("div", null, "automation-status");
  status.append(
    badge(runtime.stopped ? "manual_review" : "approved"),
    el(
      "strong",
      runtime.paused
        ? "Discovery and CV work are paused"
        : runtime.stopped
          ? "Local work is stopped"
          : "Ready for scheduled discovery",
    ),
    el("span", "Real submissions are never automatic.", "subtle"),
  );
  container.append(status);
  const grid = el("div", null, "two-column"),
    live = panel("Live schedules", "These are your existing approved settings");
  live.append(
    definition([
      [
        "Daily discovery",
        plan.enabled ? (plan.distributed ? `${plan.daily_time}–${plan.daily_end}` : plan.daily_time) + " · India time" : "Disabled",
      ],
      [
        "Selected profiles",
        Object.keys(d.config.search_profiles || {}).length +
          " configured profiles",
      ],
      [
        "CV generation",
        plan.generate_shortlist
          ? plan.distributed
            ? `Up to ${plan.max_cvs_per_day} CVs per day · every ${plan.batch_interval_minutes} minutes`
            : "Enabled · " + plan.max_cvs_per_run + " drafts per run"
          : "Disabled",
      ],
      ["Cooldown", plan.cooldown_minutes + " minutes"],
      [
        "Weekly plan",
        weekly.enabled
          ? (weekly.start_time || "09:00") +
            "–" +
            (weekly.end_time || "10:00") +
            " · " +
            (weekly.days_of_week || [])
              .map(
                (day) =>
                  ({
                    mon: "Monday",
                    tue: "Tuesday",
                    wed: "Wednesday",
                    thu: "Thursday",
                    fri: "Friday",
                    sat: "Saturday",
                    sun: "Sunday",
                  })[day] || day,
              )
              .join(", ")
          : "Disabled",
      ],
      [
        "Next native execution",
        d.task.available ? dateTime(d.task.next_run) : "Not available",
      ],
      [
        "Last native execution",
        d.task.available ? dateTime(d.task.last_run) : "Not available",
      ],
      [
        "Last native result",
        d.task.available
          ? d.task.last_result === 0
            ? "Completed successfully"
            : String(d.task.last_result)
          : "Not available",
      ],
    ]),
  );
  const controls = el("div", null, "button-row section-space");
  controls.append(
    button("Pause", async () => {
      await api("/api/runtime", { action: "pause" });
      await ctx.refresh(["config", "runtime", "queue"]);
      toast("Discovery paused. Schedules retained.");
    }),
    button("Resume paused work", async () => {
      await api("/api/runtime", { action: "resume" });
      await ctx.refresh(["config", "runtime", "queue"]);
      toast("Pause cleared. Emergency stop is separate.");
    }),
    button("Clear emergency stop", async () => {
      if (
        !confirm(
          "Clear the local emergency stop? This does not reactivate schedules.",
        )
      )
        return;
      await api("/api/personalization/resume", {});
      await ctx.refresh(["config", "runtime", "queue"]);
      toast("Stop cleared. Review schedule activation separately.");
    }),
  );
  live.append(controls);
  const task = panel(
    "Windows and local AI",
    "Standalone operation · no editor required",
  );
  task.append(
    definition([
      [
        "Windows task",
        d.task.available
          ? d.task.enabled
            ? "Enabled"
            : "Disabled"
          : "Inspection unavailable",
      ],
      [
        "AC power",
        d.task.available
          ? d.task.ac_required
            ? "Required"
            : "Not required"
          : "Not verified",
      ],
      [
        "Missed starts",
        d.task.available
          ? d.task.missed_start
            ? "Recovered when available"
            : "Not enabled"
          : "Not verified",
      ],
      [
        "Overlapping runs",
        d.task.available
          ? d.task.ignore_new
            ? "New duplicate starts ignored"
            : "Inspect task settings"
          : "Not verified",
      ],
      [
        "Local Ollama",
        runtime.ollama?.available
          ? "Available"
          : "Offline · deterministic fallback",
      ],
      ["Models", (runtime.ollama?.models || []).join(", ") || "None reported"],
    ]),
  );
  task.append(
    el("div", null, "section-space"),
    button("Check / start Ollama", async () => {
      await api("/api/runtime", { action: "start_ollama" });
      await ctx.refresh(["config", "runtime", "queue"]);
      toast("Local AI availability refreshed.");
    }),
  );
  if (runtime.recipient_ai_setup) {
    const endpoint = "/api/runtime/local-ai-setup";
    const progress = el("p");
    progress.setAttribute("role", "status");
    const consent = el("input");
    consent.type = "checkbox";
    const label = el("label");
    label.append(consent, document.createTextNode(
      " Allow Windows Package Manager to install Ollama if needed and Ollama to download recommended models. Model licenses apply."
    ));
    const launch = button("Set up optional local AI", async () => {
      if (!consent.checked) return;
      launch.disabled = true;
      try {
        await api(endpoint, { consent: true });
      } catch (error) {
        toast(error.message, true);
      }
      await poll();
    });
    launch.disabled = true;
    let running = false;
    consent.addEventListener("change", () => {
      launch.disabled = running || !consent.checked;
    });
    async function poll() {
      try {
        const result = await api(endpoint, undefined, "GET");
        if (!progress.isConnected) return;
        running = result.state === "running";
        progress.textContent = Number.isInteger(result.layer_percent)
          ? `${result.message} Current layer ${result.layer_percent}%.`
          : result.message;
        if (running) setTimeout(poll, 2600);
      } catch (error) {
        running = false;
        progress.textContent = error.message;
      }
      launch.disabled = running || !consent.checked;
    }
    const licenses = link("Llama model license", "https://www.llama.com/llama3_2/license/");
    const embeddings = link("Nomic model license", "https://huggingface.co/nomic-ai/nomic-embed-text-v1.5");
    task.append(label, launch, progress, licenses, document.createTextNode(" · "), embeddings);
    setTimeout(poll, 0);
  }
  grid.append(live, task);
  container.append(grid);
  const draft = panel(
    "Schedule proposal",
    "Saving a draft does not change the active daily or weekly plan",
  );
  const form = el("div", null, "form-grid"),
    time = field(
      "Daily time · India",
      "time",
      d.queue.schedule_draft?.daily_time || plan.daily_time,
    ),
    limit = field(
      "Maximum CV drafts per run",
      "number",
      d.queue.schedule_draft?.max_cvs_per_run || plan.max_cvs_per_run,
    ),
    cooldown = field(
      "Search cooldown · minutes",
      "number",
      plan.cooldown_minutes,
    ),
    distributed = field("Use distributed preparation", "checkbox"),
    end = field("Window closes · India", "time", plan.daily_end || "22:00"),
    interval = field("Batch interval · minutes", "number", plan.batch_interval_minutes || 30),
    dailyCap = field("Maximum CV drafts per day", "number", plan.max_cvs_per_day || 50);
  distributed.input.checked = Boolean(plan.distributed);
  interval.input.min = "15";
  interval.input.max = "120";
  dailyCap.input.min = "1";
  dailyCap.input.max = "50";
  limit.input.min = "1";
  limit.input.max = "50";
  cooldown.input.min = "15";
  cooldown.input.max = "1440";
  form.append(time.wrap, limit.wrap, cooldown.wrap, distributed.wrap, end.wrap, interval.wrap, dailyCap.wrap);
  draft.append(
    form,
    button("Save inactive proposal", async () => {
      await api("/api/operations/schedule", {
        enabled: false,
        generate_shortlist: false,
        daily_time: time.input.value,
        max_cvs_per_run: Number(limit.input.value),
        cooldown_minutes: Number(cooldown.input.value),
      });
      ctx.dirty = false;
      toast("Inactive proposal saved. Live schedules unchanged.");
      await ctx.refresh(["config", "runtime", "queue"]);
    }),
    button("Review and apply live settings", () => {
      const box = el("div");
      box.append(
        el(
          "div",
          "This changes the active daily plan and native trigger. Weekly settings and individual application consent remain unchanged.",
          "callout",
        ),
        definition([
          ["Daily time", time.input.value + " India time"],
          ["CV draft cap", limit.input.value],
          ["Cooldown", cooldown.input.value + " minutes"],
          ["Distributed window", distributed.input.checked ? `${time.input.value}–${end.input.value} · India time` : "Disabled"],
          ["Distributed batch interval", interval.input.value + " minutes"],
          ["Distributed daily cap", dailyCap.input.value],
        ]),
      );
      const approval = field(
        "I explicitly approve these daily scheduling changes",
        "checkbox",
      );
      box.append(approval.wrap);
      const save = button(
        "Apply approved daily changes",
        async () => {
          if (!approval.input.checked)
            throw Error("Explicit approval is required.");
          await api(
            "/api/config",
            {
              discovery_plan: {
                ...plan,
                daily_time: time.input.value,
                max_cvs_per_run: Number(limit.input.value),
                cooldown_minutes: Number(cooldown.input.value),
                distributed: distributed.input.checked,
                daily_end: end.input.value,
                batch_interval_minutes: Number(interval.input.value),
                max_cvs_per_day: Number(dailyCap.input.value),
              },
            },
            "PUT",
          );
          ctx.dirty = false;
          document.getElementById("workspace-dialog").close();
          await ctx.refresh(["config", "runtime", "queue"]);
          toast("Approved daily changes saved. Weekly schedule unchanged.");
        },
        "primary",
      );
      save.disabled = true;
      approval.input.onchange = () => {
        save.disabled = !approval.input.checked;
      };
      box.append(save);
      dialog("Approve daily schedule changes", box);
    }),
  );
  for (const f of [time, limit, cooldown])
    f.input.oninput = () => {
      ctx.dirty = true;
    };
  container.append(el("div", null, "section-space"), draft);
  const history = panel(
    "Execution history",
    "Stored discovery runs · actual completion states",
  );
  const timeline = el("ul", null, "timeline");
  for (const run of (d.metrics.execution_history || []).slice(0, 12))
    timeline.append(
      el("li", dateTime(run.started * 1000) + " · " + readable(run.state)),
    );
  history.append(
    timeline.children.length
      ? timeline
      : el("p", "No discovery executions are recorded.", "subtle"),
  );
  history.append(
    diagnostics("Advanced execution checkpoints", d.queue.execution || {}),
  );
  container.append(el("div", null, "section-space"), history);
}

export function studio(container, ctx) {
  container.replaceChildren(
    heading(
      "CV Studio",
      "Your verified experience, thoughtfully selected for each opportunity.",
      [
        button("Facts and generation settings", () => ctx.legacy("settings")),
        button(
          "Generate for a job",
          () => ctx.navigate("shortlist"),
          "primary",
        ),
      ],
    ),
  );
  const tabs = el("div", null, "studio-tabs");
  let mode = ctx.studioTab || "personalized";
  const content = el("div");
  for (const [key, label] of [
    ["personalized", "Personalized CVs"],
    ["queue", "Preparation queue"],
    ["originals", "Original resumes"],
    ["history", "Generation history"],
  ]) {
    const b = button(label, () => {
      ctx.studioTab = key;
      studio(container, ctx);
    });
    b.setAttribute("aria-pressed", String(mode === key));
    tabs.append(b);
  }
  tabs.append(
    button("Legacy version library", () => ctx.legacy("resumes")),
    button("Verified experience library", () => ctx.legacy("knowledge-base")),
  );
  container.append(tabs, content);
  if (mode === "queue") {
    const current = (ctx.data.generations.requests || []).filter(
      row => ["queued", "running", "review_required", "cancelled"].includes(row.state),
    );
    const list = panel("Preparation queue", "Changes apply to local CV work.");
    list.append(button("Refresh queue", () => ctx.refresh(["generations", "runtime"])));
    list.append(button("Pause or resume automation", () => ctx.navigate("automation")));
    if (ctx.openPreparationPlan) list.append(button("Suggested jobs", ctx.openPreparationPlan));
    const change = async (id, action) => {
      await api(`/api/personalization/requests/${encodeURIComponent(id)}/${action}`, {});
      await ctx.refresh(["generations", "runtime"]);
    };
    for (const row of current) {
      const item = el("article", null, "action-item");
      item.append(el("strong", `${row.company} · ${row.job_title}`), badge(row.state));
      if (row.note) item.append(el("p", row.note, "subtle"));
      if (row.state === "queued") {
        item.append(button("Prioritize", () => change(row.id, "prioritize")));
        item.append(button("Cancel", () => change(row.id, "cancel")));
      }
      if (row.can_retry) item.append(button("Retry", () => change(row.id, "retry")));
      list.append(item);
    }
    if (!current.length) list.append(el("p", "No CV requests need attention.", "subtle"));
    content.append(list);
    return;
  }
  if (mode === "originals") {
    const grid = el("div", null, "card-grid");
    for (const original of ctx.data.originals) {
      const card = panel(
        original.name,
        original.format + " · original file preserved",
      );
      card.append(
        el(
          "p",
          original.available
            ? "Available on this computer"
            : "File unavailable at configured path",
          "subtle",
        ),
      );
      const view = button("Preview original", async () => {
        const holder = el("div"),
          frame = el("iframe", null, "pdf-frame");
        frame.title = "Original resume";
        frame.src = await authenticatedFileUrl(
          "/api/workspace/originals/" + original.index + "/file",
        );
        holder.append(frame);
        dialog("Original resume", holder);
      });
      view.disabled = !original.available || original.format !== "PDF";
      const download = button("Download original", () =>
        downloadAuthenticatedFile(
          "/api/workspace/originals/" + original.index + "/file",
          original.name,
        ),
      );
      download.disabled = !original.available;
      card.append(el("div", null, "section-space"), view, download);
      grid.append(card);
    }
    content.append(
      grid.children.length
        ? grid
        : empty(
            "No originals configured",
            "Configure your original resume through Personal Profile.",
          ),
    );
    return;
  }
  if (mode === "history") {
    const list = panel(
      "Generation records",
      "State is recorded by the local generation engine",
    );
    for (const row of ctx.data.generations.generations || []) {
      const item = el("div", null, "action-item");
      item.append(
        badge(row.state),
        el(
          "span",
          date(row.started) + " · " + (row.note || "Generated record"),
        ),
      );
      list.append(item);
    }
    if (!(ctx.data.generations.generations || []).length)
      list.append(
        empty(
          "No generation history",
          "A suitable job can be queued from Shortlisted Jobs.",
        ),
      );
    content.append(list);
    return;
  }
  const grid = el("div", null, "card-grid");
  for (const job of ctx.data.queue.jobs.filter((j) => j.cv_id)) {
    const card = el("article", null, "panel job-card");
    card.append(
      badge(job.cv_approved ? "approved" : "manual_review"),
      el("h3", job.job.title),
      el("p", job.job.company),
      el("p", readable(job.generation_engine?.actual || "Not recorded")),
      el(
        "p",
        job.cv_approved
          ? "CV approved locally"
          : "Source facts and two-page formatting need your review",
      ),
    );
    const actions = el("div", null, "button-row");
    actions.append(
      button("Compare & review", () => {
        ctx.selected = job.id;
        ctx.reviewStage = 1;
        ctx.navigate("review");
      }),
      button("Preview PDF", async () => {
        const host = el("div");
        dialog("Personalized CV · " + job.job.title, host);
        await pdfPreview(host, job.cv_id);
      }),
    );
    card.append(
      actions,
      button("Download DOCX", () =>
        downloadAuthenticatedFile(
          "/api/personalization/results/" + job.cv_id + "/docx",
          "personalized-resume.docx",
        ),
      ),
    );
    grid.append(card);
  }
  content.append(
    grid.children.length
      ? grid
      : empty(
          "Your CV studio is ready",
          "Choose a suitable job to prepare a verified, personalized draft.",
          button(
            "Explore shortlist",
            () => ctx.navigate("shortlist"),
            "primary",
          ),
        ),
  );
}

export function profile(container, ctx) {
  const p = ctx.data.config.profile || {};
  container.replaceChildren(
    heading(
      "Personal Profile",
      "The verified foundation of your applications. Only save facts you can support.",
      [button("Experience files", () => ctx.legacy("profile"))],
    ),
  );
  const basics = panel(
      "Personal information",
      "Used only for supported application preparation",
    ),
    grid = el("div", null, "form-grid"),
    inputs = {};
  for (const [key, label, type] of [
    ["first_name", "First name", "text"],
    ["last_name", "Last name", "text"],
    ["email", "Email", "email"],
    ["phone", "Phone", "tel"],
    ["phone_country_code", "Dialling code", "text"],
    ["city", "City", "text"],
    ["state", "State", "text"],
    ["country", "Country", "text"],
    ["years_experience", "Years of experience", "number"],
  ]) {
    const f = field(label, type, p[key]);
    f.input.oninput = () => {
      ctx.dirty = true;
    };
    inputs[key] = f.input;
    grid.append(f.wrap);
  }
  basics.append(
    grid,
    button(
      "Save personal information",
      async () => {
        if (!inputs.email.validity.valid)
          throw Error("Enter a valid email address.");
        const values = Object.fromEntries(
          Object.entries(inputs).map(([k, input]) => [
            k,
            k === "years_experience"
              ? input.value === ""
                ? null
                : Number(input.value)
              : input.value.trim(),
          ]),
        );
        await api("/api/config", { profile: values }, "PUT");
        ctx.dirty = false;
        toast(
          "Personal information saved. Verified facts and schedules retained.",
        );
        await ctx.refresh(["config", "runtime", "queue"]);
      },
      "primary",
    ),
  );
  container.append(basics);
  const facts = panel(
    "Verified experience and qualifications",
    "Source facts are separate from preferences. Edits require factual re-verification.",
  );
  const groups = {};
  for (const fact of p.master_facts || [])
    (groups[fact.section] ??= []).push(fact);
  for (const [section, rows] of Object.entries(groups)) {
    const details = el("details", null, "diagnostics");
    details.append(
      el("summary", readable(section) + " · " + rows.length + " facts"),
    );
    for (const fact of rows) {
      details.append(
        badge(fact.verified ? "approved" : "manual_review"),
        el("p", fact.text, "readable-text section-space"),
      );
    }
    facts.append(details);
  }
  if (!Object.keys(groups).length)
    facts.append(
      el(
        "p",
        "No master facts are stored. Import and verify your original resume before generation.",
        "subtle",
      ),
    );
  facts.append(
    button("Edit and verify source facts", () => ctx.legacy("settings")),
    button("Review evidence gaps", async () => {
      const results = await api("/api/workspace/evidence-audit");
      const body = el("div");
      body.append(definition([["Verified facts", results.verified], ["Linked document fingerprints", results.document_provenance],
        ["Possible duplicates", results.duplicate_groups.length], ["Possible timeline conflicts", results.possible_timeline_conflicts.length]]));
      for (const group of results.duplicate_groups)
        body.append(el("p", "Duplicate fact identifiers: " + group.join(", ")));
      for (const group of results.possible_timeline_conflicts)
        body.append(el("p", "Compare dates for " + group.flat().join(", ")));
      body.append(el("p", results.note, "subtle"));
      dialog("Evidence review", body);
    }),
  );
  const knowledge = el("details", null, "panel section-space");
  const contents = el("div");
  knowledge.append(el("summary", "Application knowledge and shared answers"), contents);
  knowledge.addEventListener("toggle", () => {
    if (knowledge.open && !contents.childElementCount) applicationKnowledge(contents, ctx);
  });
  container.append(el("div", null, "section-space"), facts, knowledge);
}

async function applicationKnowledge(container, ctx) {
  const host = panel("Application knowledge and missing information", "Provide facts once. Generated drafts remain unverified; consents and employer-authored questions stay job specific.");
  container.append(host);
  const draw = async (query = "") => {
    const data = await api("/api/kb/application?q=" + encodeURIComponent(query));
    if (!host.isConnected) return;
    host.replaceChildren(el("h2", "Personal Knowledge Base and Question Bank"));
    host.append(el("p", `${data.forms} observed forms · ${data.observations} question observations · ${data.group_count} normalized groups · ${data.automatically_answerable} groups supported without generation`, "subtle"));
    const search = field("Search employer questions", "search", query);
    host.append(search.wrap, button("Search question bank", () => draw(search.input.value)));
    const controls = el("div", null, "button-row");
    controls.append(button('Group similar questions locally',async()=>{await api('/api/kb/application',{action:'cluster'});toast('Local semantic grouping queued; refresh progress when complete.');}));
    controls.append(button("Collect public questions", async () => { const r=await api('/api/kb/application',{action:'collect'}); toast(`${r.queued} public inspections queued; no applicant data sent`); await draw(query); }), button("Reprocess existing packets", async () => { const r=await api('/api/kb/application',{action:'reprocess'}); toast(`${r.queued} packets queued for inspection and answer preparation`); await draw(query); }), button("Refresh answer progress", () => draw(query)));
    host.append(controls, el("p", data.progress.map(r=>`${readable(r.state)}: ${r.count}`).join(" · "), "subtle"));
    const policy = el("details", null, "section-space");
    host.append(el('p', `${data.semantic_links.length} advisory semantic links; these do not authorize answer reuse.`, 'subtle'));
    policy.append(el("summary", "Daily preparation targets and resources"));
    const target=field("Daily preparation target (1–50)","number",data.policy.target), cap=field("Public form collection limit (1–200)","number",data.policy.inspect_limit), semantic=field("Enable local semantic answer suggestions","checkbox","");
    semantic.input.checked=!!data.policy.semantic;
    policy.append(target.wrap,cap.wrap,semantic.wrap,el('p','Targets are capacity limits, not guarantees. Active CV and scheduling limits change only through their existing settings.'),button('Save preparation targets',async()=>{await api('/api/kb/application',{action:'policy',target:Number(target.input.value),inspect_limit:Number(cap.input.value),semantic:semantic.input.checked});toast('Targets saved. Active CV cap and schedules unchanged.');}));
    const cvBudget=field('CV generation daily budget (separate from per-run cap)','number',ctx.data.config.personalization?.daily_limit??20);
    cvBudget.input.min='0';cvBudget.input.max='200';
    policy.append(cvBudget.wrap,button('Save CV daily budget',async()=>{await api('/api/config',{personalization:{daily_limit:Number(cvBudget.input.value)}},'PUT');ctx.dirty=false;toast('Daily CV budget explicitly updated; schedule and per-run cap unchanged.');await ctx.refresh(['config']);}));
    host.append(policy);
    const context=el('details',null,'section-space');context.append(el('summary','Enter or verify personal context'));
    const text=field('Bulk factual context (one complete fact per line)','textarea',''), category=select('Knowledge category',['professional','technical','academic','behavioural','personal','eligibility','compensation'].map(s=>[s,readable(s)]),'professional');
    const confirm=field('I verify these facts are accurate and may support future answers','checkbox','');
    context.append(text.wrap,category.wrap,confirm.wrap,el('p','State whether each technology was used professionally, in an academic project, or only studied. Include employer/project, dates, duties and evidenced metrics. Saving without confirmation creates unverified context.'),button('Save context',async()=>{const lines=text.input.value.split(/\n+/).map(s=>s.trim()).filter(Boolean);if(!lines.length||lines.length>50)throw Error('Enter 1–50 complete factual statements');for(const line of lines)await api('/api/kb/application',{action:'context',text:line,category:category.input.value,confirmed:confirm.input.checked});await draw(query);}));
    for(const fact of data.context){const row=el('div',null,'section-space');row.append(badge(fact.verified?'Verified by you':'Unverified context'));const edit=field('Context statement','textarea',fact.text);row.append(edit.wrap,button('Verify and save statement',async()=>{await api('/api/kb/application',{action:'context',id:fact.id,text:edit.input.value,category:fact.category,confirmed:true});await draw(query);}));context.append(row);}
    host.append(context);
    const inbox=el('details',null,'section-space');inbox.append(el('summary',`Missing Information Inbox (${data.questionnaire.reduce((n,g)=>n+g.questions.length,0)} question groups)`));
    for(const group of data.questionnaire){const row=el('details');row.append(el('summary',`${readable(group.category)} — ${group.questions.length} groups, ${group.frequency} occurrences`));for(const q of group.questions){const item=el('div',null,'section-space');item.append(el('strong',q.question),el('p',q.contexts.map(c=>`${c.employer}: ${c.role}`).join('; '),'subtle'));if(q.authored)item.append(el('p','Employer requires your own words. No generated content.','callout'));row.append(item);}inbox.append(row);}
    host.append(inbox);
    const bank=el('details',null,'section-space');bank.append(el('summary',`Question Bank (${data.group_count}) — original wording, constraints and sources`));
    for(const q of data.groups){const row=el('details');row.append(el('summary',`${q.question} (${q.count})`),el('p',`${q.category} · ${q.field.type} · ${q.field.required?'Required':'Optional'} · ${readable(q.answer.answer_method)}`),diagnostics('Original fields and sources',{field:q.field,contexts:q.contexts}));if(q.answer.answer)row.append(el('p',String(q.answer.answer),'readable-text'));if(!q.authored&&!['legal','sensitive','eligibility','employer-specific'].includes(q.category)&&q.field.type!=='input_file'){const answer=field('Reusable answer','textarea',q.answer.answer||''),source=field('Supporting source or factual context','textarea',''),check=field('I approve this accurate answer for reuse across equivalent questions','checkbox','');row.append(answer.wrap,source.wrap,check.wrap,button('Approve reusable answer',async()=>{await api('/api/kb/application',{action:'approve_answer',field:q.field,answer:answer.input.value,evidence:source.input.value,confirmed:check.input.checked});await draw(query);}));}bank.append(row);}
    host.append(bank);
    const library=el('details',null,'section-space');library.append(el('summary',`Approved Answers (${data.answers.length})`));for(const a of data.answers)library.append(el('p',`${a.question}: ${a.answer}`,'readable-text'),badge(a.stale?'Stale — reapprove against current facts':'Approved reusable answer'));
    host.append(library,el('p',data.semantic_note,'subtle'));
  };
  try {
    await draw();
  } catch (error) {
    if (host.isConnected)
      host.append(el("p", error.message, "callout"), button("Retry question bank", () => draw()));
  }
}

export function settings(container, ctx) {
  container.replaceChildren(
    heading(
      "Settings",
      "Your preferences, privacy and local tools. Nothing changes until you save.",
      [button("Advanced configuration", () => ctx.legacy("settings"))],
    ),
  );
  const grid = el("div", null, "two-column");
  const search = panel(
    "Search preferences",
    "Remote work from Delhi · overseas employer preference",
  );
  search.append(
    el(
      "p",
      "Foreign-currency compensation is a preference, never a mandatory requirement. Unverified employer countries and unknown geographical eligibility remain explicit.",
      "subtle",
    ),
    el("div", null, "section-space"),
    button("Configure eight role profiles", () => ctx.legacy("settings")),
  );
  const local = panel(
    "Local AI and templates",
    "No paid AI service is used in standalone mode",
  );
  const c = ctx.data.config.personalization || {},
    engine = select(
      "Content strategy",
      [
        ["semantic", "Semantic retrieval · Ollama embeddings"],
        ["deterministic", "Deterministic verified selection"],
      ],
      c.retrieval_mode || "semantic",
    ),
    template = select(
      "Document template",
      [
        ["reconstructed", "Reconstructed original design"],
        ["classic", "ATS template"],
        ["compact", "Compact ATS template"],
        ["original", "Original editable template (when available)"],
      ],
      c.template || "reconstructed",
    );
  local.append(
    engine.wrap,
    el("div", null, "section-space"),
    template.wrap,
    el("div", null, "section-space"),
    button(
      "Save generation preferences",
      async () => {
        await api(
          "/api/config",
          {
            personalization: {
              retrieval_mode: engine.input.value,
              template: template.input.value,
            },
          },
          "PUT",
        );
        ctx.dirty = false;
        await ctx.refresh(["config", "runtime", "queue"]);
        toast(
          "Local generation preferences saved. Existing CVs are unchanged.",
        );
      },
      "primary",
    ),
  );
  engine.input.onchange = template.input.onchange = () => {
    ctx.dirty = true;
  };
  const appearance = panel("Appearance", "Preferences stay on this browser");
  appearance.append(
    button("Toggle light / dark theme", ctx.toggleTheme),
    el("div", null, "section-space"),
    el(
      "p",
      "System fonts and locally bundled assets work without a CDN.",
      "subtle",
    ),
  );
  const privacy = panel(
    "Privacy, credentials and recovery",
    "Your profile stays on this Windows account",
  );
  privacy.append(
    el(
      "p",
      "Credentials are managed by the existing local credential vault. Database backups are retained by standalone startup. Whole-profile recovery remains an explicit manual process.",
      "subtle",
    ),
    el("div", null, "section-space"),
    button("Credentials and source configuration", () =>
      ctx.legacy("settings"),
    ),
    button("Backup and recovery instructions", () => {
      const box = el("div");
      box.append(
        el("h3", "Recover carefully"),
        el(
          "p",
          "Pause local work, preserve a complete copy of your profile, and disable the native task before restoring a database snapshot with AutoApply fully stopped. Reconcile history and uncertain submissions before enabling intended schedules.",
        ),
        el(
          "p",
          "See docs/STANDALONE_WINDOWS.md in your application folder for complete startup, backup, restoration and troubleshooting instructions. No automatic restore is performed by this control.",
        ),
      );
      dialog("Backup and recovery", box);
    }),
  );
  const notifications = panel(
    "Notifications",
    "Action-required notifications stay local to this dashboard",
  );
  const count = field("Show pending CV count in the sidebar", "checkbox");
  count.input.checked = recalled("show-review-count", true);
  count.input.onchange = () => {
    remember("show-review-count", count.input.checked);
    document
      .getElementById("review-nav-count")
      .classList.toggle("hidden", !count.input.checked);
    toast("Notification display preference saved on this browser.");
  };
  notifications.append(
    count.wrap,
    el("div", null, "section-space"),
    el(
      "p",
      "Save confirmations, errors and submission safeguards remain visible. No external notification delivery is configured.",
      "subtle",
    ),
    button("Show action-required notifications", () =>
      document.getElementById("notifications-button").click(),
    ),
  );
  grid.append(search, local, appearance, privacy, notifications);
  container.append(grid);
}
