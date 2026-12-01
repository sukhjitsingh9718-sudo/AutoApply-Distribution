import {
  el,
  button,
  badge,
  heading,
  field,
  select,
  dialog,
  definition,
  date,
  readable,
  api,
  toast,
  link,
  empty,
  recalled,
  remember,
} from "./ui.js";
import { stage } from "./review.js";
import { openCareer, openOffers } from "./career.js";

export function applications(container, ctx) {
  let view = recalled("tracking-view", "table"),
    search = "";
  container.replaceChildren(
    heading(
      "Applications",
      "Your prepared packets and recorded applications, in one place.",
      [
        button("Open review queue", () => ctx.navigate("review")),
        button("Recorded offers", openOffers),
        button("Detailed history", () => ctx.legacy("applications")),
      ],
    ),
  );
  const tools = el("div", null, "toolbar"),
    query = field("Search applications", "search"),
    mode = button(view === "table" ? "Kanban view" : "Table view", () => {
      view = view === "table" ? "kanban" : "table";
      remember("tracking-view", view);
      mode.textContent = view === "table" ? "Kanban view" : "Table view";
      draw();
    }),
    status = select(
      "Stage",
      [
        ["", "All active stages"],
        ["archived", "Archived"],
        ["prepared", "Prepared packets"],
        ["applied", "Submitted"],
        ["interview", "Interview"],
        ["offer", "Offer"],
        ["rejected", "Rejected"],
        ["uncertain", "Uncertain outcome"],
      ],
      "",
    );
  tools.append(query.wrap, status.wrap, mode);
  container.append(tools);
  const content = el("div");
  container.append(content);
  query.input.oninput = () => {
    search = query.input.value.toLowerCase();
    draw();
  };
  status.input.onchange = draw;
  function draw() {
    let rows = [
      ...ctx.data.apps.map((a) => ({
        ...a,
        tracking: ctx.data.tracking.find((t) => t.application_id === a.id),
        kind: "history",
        label: readable(a.status),
        bucket: ["interview", "interviewed", "interviewing", "offer"].includes(
          a.status,
        )
          ? "Responses"
          : ["applied", "accepted", "rejected", "withdrawn"].includes(a.status)
            ? "Submitted / closed"
            : a.status === "uncertain"
              ? "Needs attention"
              : "Preparation",
      })),
      ...ctx.data.queue.jobs
        .filter(
          (j) => !ctx.data.apps.some((a) => a.apply_url === j.job.apply_url),
        )
        .map((j) => ({
          id: j.id,
          job_title: j.job.title,
          company: j.job.company,
          apply_url: j.job.apply_url,
          status: "prepared",
          kind: "packet",
          packet: j,
          label: stage(j),
          bucket: j.blockers.length
            ? "Needs attention"
            : j.application_approved
              ? "Awaiting submission"
              : "Preparation",
        })),
    ];
    rows = rows.filter(
      (r) =>
        (status.input.value === "archived"
          ? r.tracking?.archived
          : !r.tracking?.archived) &&
        (!search ||
          [r.job_title, r.company, r.label]
            .join(" ")
            .toLowerCase()
            .includes(search)) &&
        (!status.input.value ||
          status.input.value === "archived" ||
          r.status === status.input.value ||
          (status.input.value === "interview" &&
            r.status.startsWith("interview"))),
    );
    content.replaceChildren();
    if (!rows.length) {
      content.append(
        empty(
          "No applications in this view",
          "Prepare a shortlisted opportunity or adjust your filters.",
        ),
      );
      return;
    }
    const open = (row) =>
      row.kind === "packet"
        ? ((ctx.selected = row.packet.id),
          (ctx.reviewStage = !row.packet.cv_approved ? 1 : !row.packet.form_verified ? 0 : (row.packet.fields || []).some(f => f.required && f.type !== "input_file" && !f.answer) ? 2 : 3),
          ctx.navigate("review"))
        : historyDetail(row, ctx);
    if (view === "kanban") {
      const board = el("div", null, "kanban");
      for (const name of [
        "Preparation",
        "Awaiting submission",
        "Needs attention",
        "Submitted / closed",
        "Responses",
      ]) {
        const list = rows.filter((r) => r.bucket === name),
          col = el("section", null, "kanban-column");
        col.append(el("h3", name + " · " + list.length));
        for (const row of list) {
          const card = el("article", null, "kanban-card");
          card.tabIndex = 0;
          card.setAttribute("aria-label", `Open ${row.job_title} at ${row.company}`);
          card.onclick = e => { if (!e.target.closest("button,a")) open(row); };
          card.onkeydown = e => { if (e.target === card && ["Enter", " "].includes(e.key)) { e.preventDefault(); open(row); } };
          card.append(
            el("strong", row.job_title),
            el("small", row.company),
            badge(row.label),
            el("div", null, "section-space"),
            button("Open application", () => open(row)),
          );
          col.append(card);
        }
        if (!list.length) col.append(el("p", "No records", "subtle"));
        board.append(col);
      }
      content.append(board);
      return;
    }
    const shell = el("div", null, "table-shell"),
      table = el("table", null, "workspace-table"),
      head = el("thead"),
      header = el("tr");
    for (const h of [
      "Opportunity",
      "Stage",
      "CV / attachment",
      "Follow-up",
      "Last recorded",
      "Review",
    ])
      header.append(el("th", h));
    head.append(header);
    table.append(head);
    const body = el("tbody");
    for (const row of rows) {
      const tr = el("tr"),
        title = el("td"),
        action = el("td");
      title.append(
        el("strong", row.job_title),
        el("span", row.company, "company-name"),
      );
      const state = el("td");
      state.append(badge(row.label));
      const resume = el(
        "td",
        row.kind === "packet"
          ? row.packet.cv_approved
            ? "CV approved"
            : "CV review pending"
          : row.resume_path
            ? "Recorded attachment"
            : "No attachment recorded",
      );
      action.append(button("Open", () => open(row)));
      tr.append(
        title,
        state,
        resume,
        el(
          "td",
          row.tracking?.follow_up ? date(row.tracking.follow_up) : "Not set",
        ),
        el(
          "td",
          date(
            row.updated_at ||
              row.applied_at ||
              row.packet?.reviewed_at ||
              row.packet?.checked_at,
          ),
        ),
        action,
      );
      body.append(tr);
    }
    table.append(body);
    shell.append(table);
    content.append(
      shell,
      el(
        "p",
        `${rows.length} displayed · queue packets are not submitted applications. History shows up to ${ctx.data.apps.length} most recent records.`,
        "subtle section-space",
      ),
    );
  }
  draw();
  const focused = ctx.data.apps.find(row => row.id === ctx.trackingFocusId);
  ctx.trackingFocusId = null;
  if (focused) historyDetail(focused, ctx).catch(error => toast(error.message, true));
}

async function historyDetail(row, ctx) {
  const [tracking, events] = await Promise.all([
    api("/api/workspace/tracking/" + row.id),
    api("/api/applications/" + row.id + "/events"),
  ]);
  const box = el("div");
  box.append(
    definition([
      ["Employer", row.company],
      ["Role", row.job_title],
      ["Recorded status", readable(row.status)],
      ["Application date", date(row.applied_at)],
      [
        "Submission evidence",
        row.status === "applied"
          ? "Recorded as submitted; inspect original confirmation/history"
          : "No new confirmation inferred",
      ],
    ]),
  );
  box.append(link("Employer application link ↗", row.apply_url));
  box.append(button("Interview practice, drafts and offer", () => openCareer(row)));
  const form = el("div", null, "form-grid"),
    status = select(
      "Recorded application state",
      [
        ["accepted", "Accepted"],
        ["reviewed", "Reviewed"],
        ["skipped", "Skipped"],
        ["interviewed", "Interviewed"],
        ["interviewing", "Interview in progress"],
        ["saved", "Saved"],
        ["applied", "Submitted"],
        ["interview", "Interview"],
        ["offer", "Offer"],
        ["rejected", "Rejected"],
        ["withdrawn", "Withdrawn"],
        ["uncertain", "Uncertain · reconcile"],
        ["error", "Failed"],
        ["manual_required", "Manual preparation required"],
      ],
      row.status,
    ),
    note = field("Application notes", "textarea", row.notes || ""),
    follow = field("Follow-up date", "date", tracking.follow_up || ""),
    interview = field("Interview date", "date", tracking.interview_at || ""),
    archived = field("Archive from active tracking", "checkbox");
  archived.input.checked = tracking.archived;
  form.append(
    status.wrap,
    follow.wrap,
    interview.wrap,
    archived.wrap,
    note.wrap,
  );
  box.append(
    form,
    button(
      "Save tracking updates",
      async () => {
        await api(
          "/api/applications/" + row.id,
          { status: status.input.value, notes: note.input.value },
          "PATCH",
        );
        await api(
          "/api/workspace/tracking/" + row.id,
          {
            follow_up: follow.input.value,
            interview_at: interview.input.value,
            archived: archived.input.checked,
          },
          "PATCH",
        );
        ctx.dirty = false;
        document.getElementById("workspace-dialog").close();
        await ctx.refresh(["apps", "tracking"]);
        toast("Tracking saved. This does not submit or retry an application.");
      },
      "primary",
    ),
  );
  for (const f of [status, note, follow, interview, archived])
    f.input.oninput = () => {
      ctx.dirty = true;
    };
  const timeline = el("ul", null, "timeline");
  for (const event of [...events, ...tracking.events]) {
    timeline.append(
      el(
        "li",
        readable(event.event_type || event.action) +
          " · " +
          date(event.created_at || event.at),
      ),
    );
  }
  box.append(
    el("h3", "Recorded timeline"),
    timeline.children.length
      ? timeline
      : el("p", "No detailed timeline is recorded.", "subtle"),
  );
  if (row.error_message) box.append(el("div", row.error_message, "callout"));
  dialog(row.job_title, box);
}
