import {
  el,
  button,
  badge,
  heading,
  empty,
  field,
  select,
  dialog,
  definition,
  link,
  readable,
  date,
  remember,
  recalled,
  api,
  toast,
} from "./ui.js";

const columns = {
  title: "Opportunity",
  employer_country: "Employer country",
  eligibility: "Remote eligibility",
  category: "Category",
  arrangement: "Arrangement",
  experience: "Experience",
  salary: "Salary",
  score: "Suitability",
  classification: "Match",
  source: "Source",
  posted: "Posted",
  vacancy: "Vacancy",
  application: "Application",
};
export function listingRows(data) {
  const all = data.latest.decisions || [
    ...(data.latest.shortlist || []),
    ...(data.latest.manual_review || []),
  ];
  const unique = new Map();
  for (const row of all) {
    const job = row.job || row.raw || {};
    if (!job.title) continue;
    const key = job.apply_url || job.external_id || job.title + job.company;
    unique.set(key, { ...row, job, key });
  }
  return [...unique.values()];
}
function values(row, data) {
  const j = row.job,
    packet = data.queue.jobs.find((p) => p.job.apply_url === j.apply_url),
    applied = data.apps.find((p) => p.apply_url === j.apply_url);
  return {
    title: j.title,
    employer_country: j.employer_country_verified
      ? j.employer_country
      : "Not verified",
    eligibility: readable(
      row.eligibility_status || j.eligibility_evidence?.status || "unknown",
    ),
    category: readable(
      row.profile_id ||
        row.role_profile ||
        j.role_profile ||
        j.category ||
        "Not recorded",
    ),
    arrangement: j.employment_type || j.job_type || "Not specified",
    experience:
      j.required_experience_years !== null &&
      j.required_experience_years !== undefined
        ? j.required_experience_years + "+ years"
        : "Review description",
    salary: j.salary || "Not disclosed",
    score: row.score ?? "—",
    classification: readable(row.category || "manual_review"),
    source: readable(j.platform),
    posted: date(j.posted_at),
    vacancy:
      j.is_active === false ? "Closed" : readable(row.freshness || "unknown"),
    application: applied
      ? readable(applied.status)
      : packet
        ? "Prepared for review"
        : "Not prepared",
  };
}
export function discover(container, ctx, shortlist = false) {
  const key = shortlist ? "shortlist-filters" : "discovery-filters";
  let filters = {
    search: "",
    category: "",
    role: "",
    eligibility: "",
    feasibility: "",
    sort: "score",
    direction: "desc",
    days: "",
    applied: "",
    view: "table",
    overseas: false,
    columns: [
      "title",
      "eligibility",
      "score",
      "classification",
      "source",
      "posted",
    ],
    ...recalled(key, {}),
  };
  let page = 1;
  container.replaceChildren(
    heading(
      shortlist ? "Shortlisted Jobs" : "Discover Jobs",
      shortlist
        ? "Evidence-led matches. Review requirements before preparing an application."
        : "Find your next opportunity. Worldwide and India-eligible remote roles come first.",
      [
        button("Search preferences", () => searchPreferences(ctx)),
        button("Refresh results", () => ctx.refresh("all")),
        button("Run discovery", ctx.runDiscovery, "primary"),
      ],
    ),
  );
  const toolbar = el("div", null, "toolbar");
  const search = field("Search opportunities", "search", filters.search);
  search.wrap.classList.add("search-field");
  search.input.placeholder = "Role, company or keyword";
  const classification = select(
    "Match",
    [
      ["", "All matches"],
      ["strong_match", "Strong match"],
      ["potential_match", "Potential match"],
      ["manual_review", "Manual review"],
      ["rejected", "Rejected"],
    ],
    filters.category,
  );
  const eligibility = select(
    "Remote eligibility",
    [
      ["", "All locations"],
      ["worldwide", "Worldwide remote"],
      ["india", "India eligible"],
      ["unknown", "Needs review"],
      ["restricted", "Restricted"],
    ],
    filters.eligibility,
  );
  const posted = select(
    "Published",
    [
      ["", "Any date"],
      ["7", "Last 7 days"],
      ["30", "Last 30 days"],
    ],
    filters.days,
  );
  const feasibility = select("Application feasibility", [
    ["", "Any destination"],
    ["direct", "Supported direct employer"],
    ["manual", "Needs manual review"],
  ], filters.feasibility);
  const role = select(
    "Professional category",
    [
      ["", "All categories"],
      ...[
        ...new Set(
          listingRows(ctx.data)
            .map(
              (r) =>
                r.profile_id ||
                r.role_profile ||
                r.job.role_profile ||
                r.job.category,
            )
            .filter(Boolean),
        ),
      ]
        .sort()
        .map((r) => [r, readable(r)]),
    ],
    filters.role,
  );
  toolbar.append(
    search.wrap,
    classification.wrap,
    eligibility.wrap,
    posted.wrap,
    role.wrap,
    feasibility.wrap,
  );
  container.append(toolbar);
  const strip = el("div", null, "filter-strip");
  const views = button(
    filters.view === "table" ? "Card view" : "Table view",
    () => {
      filters.view = filters.view === "table" ? "cards" : "table";
      views.textContent = filters.view === "table" ? "Card view" : "Table view";
      draw();
    },
  );
  const overseas = el("button", "Verified overseas employers", "filter-chip");
  overseas.type = "button";
  overseas.setAttribute("aria-pressed", String(filters.overseas));
  overseas.onclick = () => {
    filters.overseas = !filters.overseas;
    overseas.setAttribute("aria-pressed", String(filters.overseas));
    draw();
  };
  const applied = select(
    "Application",
    [
      ["", "Any application state"],
      ["applied", "Previously applied"],
      ["new", "Not yet applied"],
      ["expired", "Expired / closed"],
    ],
    filters.applied,
  );
  const sort = select(
    "Sort by",
    [
      ["score", "Highest suitability"],
      ["feasibility", "Highest application feasibility"],
      ["priority", "Highest opportunity priority"],
      ["newest", "Newest first"],
      ["company", "Company A–Z"],
      ["title", "Title A–Z"],
    ],
    filters.sort,
  );
  const columnPicker = el("details", null, "diagnostics");
  columnPicker.style.margin = "0";
  columnPicker.append(el("summary", "Columns"));
  for (const [id, text] of Object.entries(columns)) {
    const wrap = el("label", null, "field-label");
    const check = el("input");
    check.type = "checkbox";
    check.checked = filters.columns.includes(id);
    check.onchange = () => {
      if (id === "title" && !check.checked) {
        check.checked = true;
        return;
      }
      filters.columns = check.checked
        ? [...filters.columns, id]
        : filters.columns.filter((c) => c !== id);
      draw();
    };
    wrap.append(check, document.createTextNode(text));
    columnPicker.append(wrap);
  }
  const saved = button("Save filters", () => {
    remember(key, filters);
    toast("Filters saved on this browser.");
  });
  const reset = button("Reset", () => {
    remember(key, {});
    discover(container, ctx, shortlist);
  });
  strip.append(
    overseas,
    applied.wrap,
    sort.wrap,
    views,
    columnPicker,
    saved,
    reset,
  );
  container.append(strip);
  const result = el("div"),
    footer = el("div", null, "table-footer");
  container.append(result, footer);
  for (const [input, name] of [
    [search.input, "search"],
    [classification.input, "category"],
    [role.input, "role"],
    [eligibility.input, "eligibility"],
    [feasibility.input, "feasibility"],
    [posted.input, "days"],
    [applied.input, "applied"],
    [sort.input, "sort"],
  ])
    input.addEventListener(input === search.input ? "input" : "change", () => {
      filters[name] = input.value;
      page = 1;
      draw();
    });
  function draw() {
    remember(key, filters);
    let rows = listingRows(ctx.data).filter(
      (r) =>
        !shortlist || ["strong_match", "potential_match"].includes(r.category),
    );
    const needle = filters.search.toLowerCase();
    const appliedUrls = new Set(ctx.data.apps.map(a => a.apply_url));
    rows = rows.filter((r) => {
      const j = r.job,
        geo =
          r.eligibility_status || j.eligibility_evidence?.status || "unknown",
        applied = appliedUrls.has(j.apply_url);
      const timestamp = Date.parse(j.posted_at || "");
      return (
        (!needle ||
          [j.title, j.company, j.description]
            .join(" ")
            .toLowerCase()
            .includes(needle)) &&
        (!filters.role ||
          (r.profile_id || r.role_profile || j.role_profile || j.category) ===
            filters.role) &&
        (!filters.category || r.category === filters.category) &&
        (!filters.eligibility || geo === filters.eligibility) &&
        (!filters.feasibility ||
          (filters.feasibility === "direct"
            ? (r.application_feasibility?.score ?? 0) >= 75
            : (r.application_feasibility?.score ?? 0) < 75)) &&
        (!filters.days ||
          (Number.isFinite(timestamp) &&
            timestamp >= Date.now() - Number(filters.days) * 86400000)) &&
        (!filters.overseas ||
          (j.employer_country_verified &&
            j.employer_country &&
            j.employer_country.toLowerCase() !== "india")) &&
        (!filters.applied ||
          (filters.applied === "applied"
            ? applied
            : filters.applied === "new"
              ? !applied
              : j.is_active === false || r.freshness === "expired"))
      );
    });
    rows.sort((a, b) =>
      filters.sort === "score"
        ? (Number(b.score) || 0) - (Number(a.score) || 0)
        : filters.sort === "priority"
          ? (b.opportunity?.priority ?? -1) - (a.opportunity?.priority ?? -1)
        : filters.sort === "feasibility"
          ? (b.application_feasibility?.score ?? 0) - (a.application_feasibility?.score ?? 0)
        : filters.sort === "newest"
          ? (Date.parse(b.job.posted_at) || 0) -
            (Date.parse(a.job.posted_at) || 0)
          : String(
              a.job[filters.sort === "company" ? "company" : "title"],
            ).localeCompare(
              String(b.job[filters.sort === "company" ? "company" : "title"]),
            ),
    );
    const count = rows.length;
    page = Math.max(1, Math.min(page, Math.ceil(count / 15) || 1));
    const shown = rows.slice((page - 1) * 15, page * 15);
    result.replaceChildren();
    if (!count)
      result.append(
        empty(
          "No opportunities in this view",
          "Try fewer filters, or run discovery. Unverified employer countries are never assumed to be overseas.",
        ),
      );
    else if (filters.view === "cards") {
      const grid = el("div", null, "card-grid");
      for (const row of shown) {
        const card = el("article", null, "panel job-card");
        card.tabIndex = 0;
        card.setAttribute("aria-label", `View ${row.job.title} at ${row.job.company}`);
        card.onclick = e => { if (!e.target.closest("button,a")) detail(row, ctx); };
        card.onkeydown = e => { if (e.target === card && ["Enter", " "].includes(e.key)) { e.preventDefault(); detail(row, ctx); } };
        card.append(
          badge(row.category),
          el("h3", row.job.title),
          el("p", row.job.company),
          el(
            "p",
            values(row, ctx.data).eligibility +
              " · " +
              (row.job.salary || "Salary not disclosed"),
          ),
          button("View opportunity", () => detail(row, ctx)),
        );
        grid.append(card);
      }
      result.append(grid);
    } else {
      const shell = el("div", null, "table-shell"),
        table = el("table", null, "workspace-table");
      table.setAttribute("aria-label", "Discovered opportunities");
      const head = el("thead"),
        tr = el("tr");
      for (const id of filters.columns) tr.append(el("th", columns[id]));
      head.append(tr);
      table.append(head);
      const body = el("tbody");
      for (const row of shown) {
        const line = el("tr"),
          v = values(row, ctx.data);
        for (const id of filters.columns) {
          const td = el("td");
          if (id === "title") {
            const content = el("div", null, "company-cell"),
              avatar = el(
                "span",
                (row.job.company || "?").slice(0, 2).toUpperCase(),
                "company-avatar",
              ),
              copy = el("div"),
              title = button(row.job.title, () => detail(row, ctx));
            title.className = "job-title-button";
            copy.append(title, el("span", row.job.company, "company-name"));
            content.append(avatar, copy);
            td.append(content);
          } else if (id === "classification") td.append(badge(row.category));
          else if (id === "score")
            td.append(el("span", v[id] + "/100", "score"));
          else td.textContent = v[id];
          line.append(td);
        }
        body.append(line);
      }
      table.append(body);
      shell.append(table);
      result.append(shell);
    }
    footer.replaceChildren(
      el(
        "span",
        count
          ? `${(page - 1) * 15 + 1}–${Math.min(page * 15, count)} of ${count} opportunities`
          : "0 opportunities",
      ),
    );
    const controls = el("div", null, "button-row"),
      prev = button("Previous", () => {
        page--;
        draw();
      }),
      next = button("Next", () => {
        page++;
        draw();
      });
    prev.disabled = page <= 1;
    next.disabled = page * 15 >= count;
    controls.append(
      prev,
      el("span", `Page ${page} of ${Math.ceil(count / 15) || 1}`),
      next,
    );
    footer.append(controls);
  }
  draw();
}
export function detail(row, ctx) {
  const j = row.job,
    box = el("div");
  box.append(
    el("p", j.company, "subtle"),
    badge(row.category),
    el("div", null, "section-space"),
  );
  box.append(
    definition(
      Object.entries(values(row, ctx.data))
        .filter(([key]) => !["title", "classification"].includes(key))
        .map(([k, v]) => [columns[k], v]),
    ),
  );
  const reasons = el("ul", null, "evidence-list");
  for (const reason of row.reasons || []) reasons.append(el("li", reason));
  if (row.opportunity) {
    const evidence = el("details", null, "diagnostics");
    evidence.append(el("summary", `Opportunity priority: ${row.opportunity.priority ?? "Needs review"}`));
    evidence.append(definition(Object.entries(row.opportunity.dimensions).map(([key, value]) => [
      readable(key), `${value.score ?? "Unknown"} · ${value.status} · Weight ${value.weight} · ${value.reason}`,
    ])));
    for (const warning of row.opportunity.warnings || [])
      evidence.append(el("p", `Review warning: ${warning.evidence}`, "callout"));
    box.append(evidence);
  }
  if (row.resume_alternatives?.length) {
    box.append(el("h3", "Original CV matches"));
    box.append(definition(row.resume_alternatives.map(option => [
      option.name, `${option.score} relevance points · ${option.requirement_terms} posting terms · ${option.content_available ? "Text available" : "Configured tags only"}`,
    ])));
  }
  box.append(
    el("h3", "Matched skills"),
    el(
      "p",
      (row.matched_skills || []).join(", ") ||
        "No explicit skill matches recorded.",
      "subtle",
    ),
    el("h3", "Missing or unsupported requirements"),
    el(
      "p",
      (row.opportunity?.technical_gaps || row.missing_skills || []).join(", ") ||
        "Inspect the description and candidate facts; absence of recorded gaps does not confirm every requirement.",
      "subtle",
    ),
    el("h3", "Why this job matched"),
    reasons,
    el("h3", "Eligibility evidence"),
    el(
      "p",
      typeof row.eligibility === "string"
        ? row.eligibility
        : j.eligibility_evidence?.reason ||
            "Confirm hiring eligibility with the employer.",
      "subtle",
    ),
    el("h3", "Job description"),
    el(
      "div",
      j.description ||
        "The source did not provide a full description. Open the employer listing.",
      "readable-text",
    ),
  );
  const actions = el("div", null, "button-row section-space");
  actions.append(link("Open original listing ↗", j.apply_url));
  const packet = ctx.data.queue.jobs.find(
    (p) => p.job.apply_url === j.apply_url,
  );
  if (packet)
    actions.append(
      button(
        "Open prepared application",
        () => {
          document.getElementById("workspace-dialog").close();
          ctx.selected = packet.id;
          ctx.reviewStage = !packet.cv_approved ? 1 : !packet.form_verified ? 0 : 2;
          ctx.navigate("review");
        },
        "primary",
      ),
    );
  else if (["strong_match", "potential_match"].includes(row.category))
    actions.append(
      button(
        "Generate CV draft",
        async () => {
          await api("/api/personalization/queue", j);
          toast(
            "CV draft queued. Its application packet and public inspection follow automatically.",
          );
          document.getElementById("workspace-dialog").close();
          await ctx.refresh(["generations", "queue"]);
          ctx.navigate("studio");
        },
        "primary",
      ),
    );
  else
    actions.append(
      el(
        "span",
        "Resolve eligibility and requirements before CV preparation.",
        "subtle",
      ),
    );
  box.append(actions);
  dialog(j.title, box);
}


function searchPreferences(ctx) {
  const criteria = ctx.data.config.search_criteria || {};
  const candidates = listingRows(ctx.data);
  const dimensions = candidates.find(row => row.opportunity)?.opportunity.dimensions || {};
  const presets = {qualification: 4, skills: 4, experience: 3, geography: 4, remote: 2,
    compensation: 2, credibility: 0, freshness: 1, feasibility: 3, effort: 0, response: 0};
  const panel = el("div", null, "form-grid");
  const boards = ["greenhouse", "lever", "ashby"].map(platform => {
    const control = field(readable(platform) + " employer boards", "text", (criteria.employer_boards?.[platform] || []).join(", "));
    panel.append(control.wrap);
    return [platform, control.input];
  });
  const weights = Object.entries(presets).map(([key, fallback]) => {
    const control = field(readable(key) + " weight (0–10)", "number", criteria.opportunity_weights?.[key] ?? dimensions[key]?.weight ?? fallback);
    control.input.min = 0;
    control.input.max = 10;
    panel.append(control.wrap);
    return [key, control.input];
  });
  panel.append(button("Save for next discovery", async () => {
    const output = {...criteria.employer_boards};
    for (const [platform, input] of boards) {
      const values = [...new Set(input.value.split(",").map(token => token.trim()).filter(Boolean))];
      if (values.length > 30 || values.some(token => !/^[A-Za-z0-9_-]{1,100}$/.test(token)))
        throw Error("Enter up to 30 public board names per platform, separated by commas.");
      output[platform] = values;
    }
    if (weights.some(([, input]) => input.value === "" || !input.checkValidity()))
      throw Error("Use whole-number weights from zero to ten.");
    await api("/api/config", {search_criteria: {
      employer_boards: output,
      opportunity_weights: Object.fromEntries(weights.map(([key, input]) => [key, Number(input.value)])),
    }}, "PUT");
    document.getElementById("workspace-dialog").close();
    await ctx.refresh(["config"]);
    toast("Preferences saved. Run discovery to update priority scores.");
  }));
  dialog("Discovery preferences", panel);
}
