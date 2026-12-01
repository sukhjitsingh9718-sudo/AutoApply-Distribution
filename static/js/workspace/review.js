// PHASE25M_CURATED_DASHBOARD
import {
  el,
  button,
  badge,
  heading,
  field,
  select,
  definition,
  link,
  readable,
  date,
  diagnostics,
  api,
  toast,
  dialog,
  empty,
} from "./ui.js";
import { authenticatedFileUrl, downloadAuthenticatedFile } from "../auth.js";

const stages = [
  "Job review",
  "CV review",
  "Screening answers",
  "Application review",
  "Submission approval",
];
const fieldSource = (f) =>
  f.source === "verified_profile"
    ? "Verified profile"
    : f.source === "user_review"
      ? "Previously reviewed answer"
      : /consent|agree|declar|privacy|gender|disabil|ethnic|race|veteran|own words/i.test(
            f.label || "",
          )
        ? "Your direct input required"
        : "Manual input needed";
export function missingAnswers(job) {
  return (job.fields || []).filter(
    (f) =>
      f.required && f.type !== "input_file" && !String(f.answer || "").trim(),
  ).length;
}
export function stage(job) {
  const manual = {
    applicant_authored: "Employer requires your own answers",
    captcha_challenge: "Active CAPTCHA · continue on employer site",
    captcha_manual: "CAPTCHA requires manual completion",
    manual_controls: "Employer controls require manual review",
  };
  if (manual[job.application_feasibility?.state]) return manual[job.application_feasibility.state];
  const completion = {
    employer_restriction: "Blocked by employer restrictions",
    awaiting_cv: "Awaiting CV approval",
    awaiting_answers: "Awaiting screening answers",
    manual_form_review: "Employer form needs review",
    ready_for_authorization: "Ready for application authorization",
    awaiting_submission_consent: "Application approved · individual submission consent pending",
  };
  if (completion[job.completion_state]) return completion[job.completion_state];
  return job.application_approved
    ? "Ready for submission review"
    : !job.cv_approved
      ? "CV review"
      : missingAnswers(job)
        ? "Screening answers"
        : job.blockers?.length
          ? "Needs attention"
          : "Awaiting application approval";
}

export function review(container, ctx) {
  container.replaceChildren(
    heading(
      "Review Queue",
      "One opportunity at a time. Every decision stays in your control.",
      [
        button("Refresh queue", ctx.refresh),
        ...(ctx.openExternalReview ? [button("External routing", ctx.openExternalReview)] : []),
      ],
    ),
  );
  const cvCandidates = ctx.data.queue.jobs.filter(
    job => !job.actionable_hold_reason && job.completion_state === "awaiting_cv",
  );
  if (cvCandidates.length) {
    const priority = el("section", null, "panel section-space");
    priority.append(el("h2", `CVs ready for your review (${cvCandidates.length})`));
    for (const job of cvCandidates) {
      priority.append(button(`${job.job.company} · ${job.job.title}`, () => {
        if (!ctx.leave()) return;
        ctx.selected = job.id;
        ctx.reviewStage = 0;
        ctx.render();
        container.querySelector(".review-detail")?.scrollIntoView({ block: "start" });
      }));
    }
    container.append(priority);
  }
  const checklist = el('details', null, 'panel section-space');
  checklist.open = Boolean(ctx.revealChecklist);
  ctx.revealChecklist = false;
  checklist.append(el('summary', `Candidate information needed across applications (${ctx.data.queue.candidate_checklist?.length || 0})`));
  checklist.append(el('p', 'Confirm a shared factual answer for its listed packets. Other questions open the individual application.', 'subtle'));
  const individual = el("details", null, "section-space");
  const questions = ctx.data.queue.candidate_checklist || [];
  individual.append(el("summary", `Individual questions (${questions.filter(q => !q.shareable || q.applications.length < 2).length})`));
  for (const item of questions) {
    const row = el('div', null, 'section-space');
    row.append(el('strong', item.label), el('p', item.applications.map(a => a.company+' — '+a.title).join('; '), 'subtle'));
    if (item.applicant_authored) row.append(el('p', 'Employer requires your own words; generated answers are prohibited.', 'callout'));
    if (item.shareable && item.applications.length > 1) {
      const answer = field("Confirmed factual answer", "text", "");
      const confirm = field("I confirm this answer for the listed packets", "checkbox");
      row.append(answer.wrap, confirm.wrap, button("Save for listed packets", async () => {
        if (!confirm.input.checked) throw Error("Confirm this answer for every listed packet.");
        const result = await api("/api/operations", {
          action: "shared_factual_answer", group_id: item.group_id, answer: answer.input.value, confirmed: true,
        });
        toast(`Saved for ${result.saved} review packets.`);
        await ctx.refresh(["queue"]);
      }));
    } else {
      row.append(button('Review required answer', () => { if (!ctx.leave()) return; ctx.selected=item.applications[0].id; ctx.reviewStage=2; ctx.render(); }));
    }
    (item.shareable && item.applications.length > 1 ? checklist : individual).append(row);
  }
  checklist.append(individual);
  container.append(checklist);
  const layout = el("div", null, "review-layout"),
    list = el("aside", null, "review-list");
  list.setAttribute("aria-label", "Opportunities to review");
  const lh = el("div", null, "review-list-header"),
    search = field("Find an opportunity", "search", ""),
    filter = select(
      "Review status",
      [
        ["", "Actionable opportunities"],
        ["cv", "CV review needed"],
        ["answers", "Missing answers"],
        ["ready", "Ready for approval"],
        ["blocked", "Blocked"],
        ["restricted", "Employer restrictions"],
        ["captcha", "Manual CAPTCHA"],
        ["authored", "Applicant-authored answers"],
        ["controls", "Manual form controls"],
        ["held", "Held or historical"],
      ],
      "",
    );
  lh.append(search.wrap, filter.wrap);
  list.append(lh);
  const items = el("div", null, "review-list-items"),
    detail = el("article", null, "panel review-detail");
  list.append(items);
  layout.append(list, detail);
  container.append(layout);
  function reviewableJobs() {
    const held = filter.input.value === "held";
    return ctx.data.queue.jobs
      .filter(job => Boolean(job.actionable_hold_reason) === held)
      .sort((a, b) =>
        (b.application_feasibility?.score ?? 0) - (a.application_feasibility?.score ?? 0),
      );
  }
  function drawList() {
    const needle = search.input.value.toLowerCase();
    const rows = reviewableJobs().filter(
      (j) =>
        [j.job.company, j.job.title].join(" ").toLowerCase().includes(needle) &&
        (!filter.input.value || filter.input.value === "held" ||
          {
            cv: j.completion_state ? j.completion_state === "awaiting_cv" : !j.cv_approved,
            answers: j.completion_state ? j.completion_state === "awaiting_answers" : missingAnswers(j) > 0,
            ready: j.completion_state ? j.completion_state === "ready_for_authorization" : !j.application_approved && !j.blockers.length,
            blocked: j.blockers.length > 0,
            restricted: j.application_feasibility?.state === "employer_restriction" ||
              (j.completion_state === "employer_restriction" && !j.application_feasibility),
            captcha: ["captcha_manual", "captcha_challenge"].includes(j.application_feasibility?.state),
            authored: j.application_feasibility?.state === "applicant_authored",
            controls: j.application_feasibility?.state === "manual_controls",
          }[filter.input.value]),
    );
    items.replaceChildren();
    for (const job of rows) {
      const item = el("button", null, "review-list-item");
      item.type = "button";
      if (job.preparation_diagnostics?.ready_for_final_review)
        item.append(badge("Ready for final review"));
      item.dataset.packetId = job.id;
      item.setAttribute("aria-current", String(ctx.selected === job.id));
      item.append(
        el("strong", job.job.title),
        el("p", job.job.company),
        badge(job.operational_category),
        el("p", readable(job.eligibility?.status) + " · " + stage(job)),
        ...(job.application_feasibility ? [el("p", `Application feasibility: ${job.application_feasibility.score}/100`)] : []),
        el(
          "p",
          `${missingAnswers(job)} missing answers · ${date(job.reviewed_at || job.checked_at)}`,
        ),
      );
      item.onclick = () => {
        if (!ctx.leave()) return;
        ctx.selected = job.id;
        ctx.reviewStage = 0;
        drawList();
        drawDetail();
      };
      items.append(item);
    }
    if (!rows.length)
      items.append(
        empty(
          "Queue clear",
          "Adjust filters or prepare a suitable new opportunity.",
        ),
      );
  }
  function drawDetail() {
    const jobs = reviewableJobs();
    const job =
      jobs.find((j) => j.id === ctx.selected) || jobs[0];
    detail.replaceChildren();
    if (!job) {
      detail.append(
        empty(
          "Nothing to review yet",
          "Prepare a suitable vacancy from Discover Jobs.",
          button("Discover jobs", () => ctx.navigate("discover"), "primary"),
        ),
      );
      return;
    }
    ctx.selected = job.id;
    if (job.actionable_hold_reason) {
      detail.append(
        el("h2", job.job.title),
        el("p", job.job.company),
        el("p", job.actionable_hold_reason, "callout"),
        el("p", "The original packet and CV remain available in your records.", "subtle"),
      );
      return;
    }
    const top = el("div", null, "panel-header"),
      copy = el("div");
    copy.append(
      el("p", job.job.company, "eyebrow"),
      el("h2", job.job.title),
      el("p", job.job.location || "Location needs review", "subtle"),
    );
    const nextprev = el("div", null, "button-row");
    for (const [label, delta] of [
      ["←", -1],
      ["→", 1],
    ]) {
      const idx = jobs.indexOf(job),
        b = button(label, () => {
          if (!ctx.leave()) return;
          ctx.selected = jobs[idx + delta].id;
          ctx.reviewStage = 0;
          drawList();
          drawDetail();
        });
      b.setAttribute(
        "aria-label",
        delta === 1 ? "Next opportunity" : "Previous opportunity",
      );
      b.disabled = !jobs[idx + delta];
      nextprev.append(b);
    }
    top.append(copy, nextprev);
    detail.append(
      top,
      badge(job.operational_category),
      document.createTextNode(" "),
      badge(job.eligibility?.status || "unknown"),
    );
    const tabs = el("div", null, "review-stages");
    const readiness = job.preparation_diagnostics;
    if (readiness) {
      const notes = el("details", null, "section-space");
      notes.append(el("summary", readiness.ready_for_final_review ? "Locally prepared: final review required" : "Preparation blockers and next actions"));
      for (const [label, values] of [
        ["Employer or eligibility", readiness.employer_or_eligibility],
        ["Technical or unverified", readiness.technical_or_unverified],
        ["Your review", readiness.user_review],
        ["Before submission", readiness.submission_requirements],
      ]) for (const value of values || []) notes.append(el("p", `${label}: ${value}`, "subtle"));
      notes.append(el("p", "Local preparation does not mean candidate data was sent to the employer. Browser preparation and submission retain their separate consent requirements.", "subtle"));
      detail.append(notes);
    }
    tabs.setAttribute("role", "tablist");
    tabs.setAttribute("aria-label", "Application review stages");
    const body = el("div");
    body.setAttribute("role", "tabpanel");
    stages.forEach((text, index) => {
      const tab = el("button", `${index + 1}. ${text}`, "stage-tab");
      tab.type = "button";
      tab.setAttribute("role", "tab");
      tab.setAttribute(
        "aria-selected",
        String((ctx.reviewStage || 0) === index),
      );
      tab.tabIndex = (ctx.reviewStage || 0) === index ? 0 : -1;
      tab.id = "review-stage-" + index;
      tab.setAttribute("aria-controls", "review-stage-body");
      tab.onclick = () => {
        if (!ctx.leave()) return;
        ctx.reviewStage = index;
        drawDetail();
      };
      tab.onkeydown = (e) => {
        if (["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) {
          e.preventDefault();
          const next =
            e.key === "Home"
              ? 0
              : e.key === "End"
                ? 4
                : (index + (e.key === "ArrowRight" ? 1 : 4)) % 5;
          if (!ctx.leave()) return;
          ctx.reviewStage = next;
          drawDetail();
          document.getElementById("review-stage-" + next)?.focus();
        }
      };
      tabs.append(tab);
    });
    body.id = "review-stage-body";
    body.setAttribute(
      "aria-labelledby",
      "review-stage-" + (ctx.reviewStage || 0),
    );
    detail.append(tabs, body);
    switch (ctx.reviewStage || 0) {
      case 0:
        jobReview(body, job, ctx);
        break;
      case 1:
        cvReview(body, job, ctx);
        break;
      case 2:
        screening(body, job, ctx);
        break;
      case 3:
        applicationReview(body, job, ctx);
        break;
      case 4:
        submission(body, job, ctx);
        break;
    }
  }
  search.input.oninput = drawList;
  filter.input.onchange = () => {
    drawList();
    drawDetail();
  };
  drawList();
  drawDetail();
  drawList();
}

function jobReview(body, job, ctx) {
  preparationControls(body, job, ctx);
  body.append(
    el("h3", "Candidate fit"),
    el(
      "p",
      job.ranking_reason ||
        "Review this opportunity against your verified facts.",
      "subtle",
    ),
    el("h3", "Unmet or uncertain requirements"),
  );
  const ul = el("ul", null, "evidence-list");
  for (const r of job.unmet_requirements || [])
    ul.append(el("li", r.requirement || r.source || String(r)));
  if (!ul.children.length)
    ul.append(
      el(
        "li",
        "No specific requirement gaps recorded. Verify the original job description.",
      ),
    );
  body.append(
    ul,
    el("h3", "Eligibility and vacancy evidence"),
    definition([
      ["Eligibility", readable(job.eligibility?.status)],
      [
        "Evidence",
        job.eligibility?.reason ||
          job.eligibility?.source ||
          "Inspect the original employer listing",
      ],
      ["Last checked", date(job.checked_at)],
      ["Vacancy", readable(job.live_status)],
    ]),
    el("div", null, "section-space"),
    link(
      "Open employer listing ↗",
      job.original_employer_url || job.job.apply_url,
    ),
    professionalPolicyPanel(job),
    el("h3", "Job description"),
    el(
      "div",
      job.job.description ||
        "Full description unavailable. Open the source listing.",
      "readable-text",
    ),
  );
  if (job.blockers.length) {
    const block = el("div", null, "callout");
    block.append(el("strong", "Before this application can proceed"));
    for (const reason of job.blockers) block.append(el("p", "• " + reason));
    body.append(block);
  }
  body.append(
    button(
      "Continue to CV review",
      () => {
        ctx.reviewStage = 1;
        ctx.render();
      },
      "primary",
    ),
    diagnostics(
      "Advanced employer inspection",
      job.automatic_inspection || job.public_form_inspection || {
        note: "No automated form inspection recorded",
      },
    ),
  );
}

export async function pdfPreview(host, cvId) {
  const panel = el("div", null, "pdf-panel"),
    tools = el("div", null, "preview-toolbar"),
    frame = el("iframe", null, "pdf-frame");
  frame.title = "Personalized CV PDF preview";
  const page = field("Page", "number", "1");
  page.input.min = "1";
  page.input.max = "2";
  const zoom = select(
    "Zoom",
    [
      ["page-width", "Fit to width"],
      ["75", "75%"],
      ["100", "100%"],
      ["125", "125%"],
      ["150", "150%"],
    ],
    "page-width",
  );
  const url = await authenticatedFileUrl(
    "/api/personalization/results/" + cvId + "/pdf",
  );
  const update = () => {
    page.input.value = String(
      Math.min(2, Math.max(1, Number(page.input.value) || 1)),
    );
    frame.src = url + "#page=" + page.input.value + "&zoom=" + zoom.input.value;
  };
  page.input.onchange = update;
  zoom.input.onchange = update;
  tools.append(
    page.wrap,
    zoom.wrap,
    button("Fullscreen", () => panel.requestFullscreen()),
    button("Download PDF", () =>
      downloadAuthenticatedFile(
        "/api/personalization/results/" + cvId + "/pdf",
        "personalized-resume.pdf",
      ),
    ),
  );
  panel.append(tools, frame);
  host.append(panel);
  update();
  const observer = new MutationObserver(() => {
    if (!panel.isConnected) {
      URL.revokeObjectURL(url);
      observer.disconnect();
    }
  });
  observer.observe(document.body, { subtree: true, childList: true });
  return panel;
}

export function comparison(job) {
  const box = el("div");
  const text = job.comparison_text || "";
  const parts = text.split(/\nPERSONALIZED\n/),
    source = parts[0].replace(/^ORIGINAL\n/, ""),
    personalized = (parts[1] || "Comparison unavailable").split(
      "\nSOURCE FACTS\n",
    )[0];
  const grid = el("div", null, "compare-grid");
  for (const [label, value, cls] of [
    ["Original source", source, ""],
    ["Personalized selection", personalized, "comparison-added"],
  ]) {
    const side = el("div");
    const pre = el("pre", null, cls);
    const reference =
      label === "Original source"
        ? personalized.split("\n")
        : source.split("\n");
    for (const [index, line] of value.split("\n").entries()) {
      const pos = reference.indexOf(line);
      const state =
        pos < 0
          ? label === "Original source"
            ? "diff-removed"
            : "diff-added"
          : pos !== index
            ? "diff-reordered"
            : "diff-retained";
      pre.append(el("span", line + "\n", state));
    }
    side.append(el("h3", label), pre);
    grid.append(side);
  }
  box.append(grid);
  const originalLines = new Set(
      source
        .split("\n")
        .map((t) => t.trim())
        .filter(Boolean),
    ),
    newLines = new Set(
      personalized
        .split("\n")
        .map((t) => t.trim())
        .filter(Boolean),
    );
  const added = [...newLines].filter((t) => !originalLines.has(t)),
    removed = [...originalLines].filter((t) => !newLines.has(t));
  const report = el("div", null, "callout");
  report.append(
    el("strong", "What changed"),
    el(
      "p",
      `${added.length} changed/added lines · ${removed.length} removed lines. Line differences include formatting and reordering; they are not proof of rewriting or new qualifications.`,
    ),
  );
  if ([...newLines].every((t) => originalLines.has(t)))
    report.append(
      el(
        "p",
        "Source content was selected or reordered. No new prose rewriting is demonstrated.",
      ),
    );
  box.prepend(report);
  if (parts[1]?.includes("\nSOURCE FACTS\n"))
    box.append(
      diagnostics(
        "Supporting verified source facts",
        parts[1].split("\nSOURCE FACTS\n")[1],
      ),
    );
  return box;
}

function cvReview(body, job, ctx) {
  body.append(
    el("h3", "Review both pages and the underlying facts"),
    el(
      "p",
      "Selection prioritizes verified experience. It never establishes missing qualifications.",
      "subtle",
    ),
    el(
      "p",
      "Actual engine: " +
        readable(job.generation_engine?.actual || "Not recorded"),
      "subtle",
    ),
  );
  if (!job.cv_id) {
    body.append(
      empty(
        "CV not prepared",
        "Generate a draft only after checking job suitability.",
      ),
    );
    return;
  }
  const controls = el("div", null, "button-row section-space");
  controls.append(
    button("Preview PDF", async () => {
      const holder = el("div");
      dialog("Two-page CV review", holder);
      await pdfPreview(holder, job.cv_id);
    }),
    button("Download editable DOCX", () =>
      downloadAuthenticatedFile(
        "/api/personalization/results/" + job.cv_id + "/docx",
        "personalized-resume.docx",
      ),
    ),
  );
  body.append(controls, comparison(job));
  const explanation = el("section", null, "panel section-space");
  explanation.append(
    el("h3", "Personalization and factual checks"),
    el("p", "Loading recorded generation evidence...", "subtle"),
  );
  body.append(explanation);
  api("/api/personalization/results/" + job.cv_id)
    .then((report) => {
      if (!explanation.isConnected) return;
      explanation.replaceChildren(
        el("h3", "Personalization and factual checks"),
        definition([
          ["Actual engine", readable(report.engine?.actual || report.method)],
          [
            "Factual validation",
            report.composition?.facts_validated
              ? "Source validation passed; human review still required"
              : "Manual validation required",
          ],
          [
            "Generation time",
            typeof report.seconds === "number"
              ? report.seconds + " seconds"
              : "Not recorded",
          ],
          [
            "Rewritten statements",
            report.composition?.comparison?.rewritten_statement_count ??
              "Not recorded",
          ],
        ]),
      );
      explanation.append(
        el(
          "p",
          report.composition?.why_customized ||
            "Verified content selected against the job requirements.",
          "subtle section-space",
        ),
        el("h3", "Relevant keywords"),
        el(
          "p",
          (report.ats?.matched_keywords || []).join(", ") ||
            "No keyword match information recorded.",
          "subtle",
        ),
        el("h3", "Unsupported or missing requirements"),
        el(
          "p",
          (report.ats?.missing_keywords || []).join(", ") ||
            "No missing keyword flags. This does not establish complete eligibility.",
          "subtle",
        ),
        el(
          "p",
          "Keyword matches do not prove qualifications. Additions/removals are textual comparisons; reordering is highlighted in blue.",
          "subtle section-space",
        ),
      );
    })
    .catch(() => {
      explanation.replaceChildren(
        el(
          "p",
          "Detailed generation evidence is unavailable. The original comparison remains accessible.",
          "callout",
        ),
      );
    });
  const bullets = field("Bullets per role", "number", "4");
  bullets.input.min = "1";
  bullets.input.max = "8";
  const regen = el("div", null, "toolbar section-space");
  regen.append(
    bullets.wrap,
    button("Regenerate source selection", async () => {
      if (
        !confirm(
          "Regenerate this selection? A changed PDF requires fresh approvals; an unchanged selection retains approvals.",
        )
      )
        return;
      await api("/api/operations/regenerate", {
        id: job.id,
        bullets_per_role: Number(bullets.input.value),
      });
      toast(
        "Regeneration queued. Progress and completion update automatically.",
      );
      await ctx.refresh(["queue", "generations"]);
    }),
  );
  body.append(
    regen,
    el(
      "p",
      job.regeneration_note ||
        "Downloaded edits are not imported automatically. Changing a registered PDF invalidates its attachment check.",
      "subtle",
    ),
  );
  const approve = button(
    job.cv_approved ? "CV approved" : "Approve this CV",
    async () => {
      await api("/api/operations", { id: job.id, action: "approve_cv" });
      ctx.dirty = false;
      ctx.reviewStage = 2;
      await ctx.refresh();
      toast("CV approved locally. Application approval remains separate.");
    },
    "primary",
  );
  approve.disabled = job.cv_approved;
    body.append(el('p', 'Approving confirms that you reviewed the selected source facts, factual comparison and unmet requirements. It does not confirm qualifications that your evidence does not support.', 'subtle'), approve);
}

export function inputFor(f) {
  const name = f.label || f.name,
    source = fieldSource(f),
    wrap = el("div", null, "field-label");
  if (f.answer_method) wrap.append(el('small', `Method: ${readable(f.answer_method)} · ${readable(f.answer_readiness)}`));
  // PHASE25J_PROFESSIONAL_SCREENING
  const professionalDraft = f.professional_screening;

  if (
      professionalDraft &&
      (professionalDraft.status === 'validated_draft_review' || professionalDraft.status === 'source_review_required') &&
      professionalDraft.draft_answer &&
      professionalDraft.requires_human_review === true &&
      professionalDraft.automatic_reuse === false &&
      !f.reuse_prohibited &&
      !f.applicant_authored &&
      !f.answer
  ) {
      const panel = el('div', '', 'callout');

      panel.append(
          el('strong', 'Evidence-backed screening draft')
      );

      panel.append(
          el('p', professionalDraft.draft_answer)
      );

      panel.append(
          el(
              'small',
              'Review required. This draft has not been approved or filled.'
          )
      );

      const references = professionalDraft.references || [];

      if (references.length) {
          const sourceList = el('div', '');

          sourceList.append(
              el('strong', 'Supporting evidence')
          );

          references.forEach(reference => {
              sourceList.append(
                  el(
                      'p',
                      `${reference.filename || 'Source'} | Lines ${reference.line_start}-${reference.line_end}`
                  )
              );
          });

          panel.append(sourceList);
      }

      const warnings = professionalDraft.warnings || [];

      if (warnings.length) {
          panel.append(
              el(
                  'p',
                  `Review notes: ${warnings.map(readable).join(', ')}`
              )
          );
      }

      const copy = el('button', 'Copy draft');

      copy.type = 'button';

      copy.addEventListener('click', async event => {
          event.preventDefault();
          event.stopPropagation();

          try {
              await navigator.clipboard.writeText(
                  professionalDraft.draft_answer
              );

              copy.textContent = 'Copied';
          } catch {
              copy.textContent = 'Copy unavailable';
          }
      });

      panel.append(copy);

      wrap.append(panel);

  } else if (
      professionalDraft &&
      professionalDraft.status === 'manual_review'
  ) {
      wrap.append(
          el(
              'small',
              `Professional screening: ${readable(professionalDraft.reason || 'manual_review')}`
          )
      );
  }
  if (f.suggested_answer) wrap.append(el('p', `Similar approved answer (verify meaning before use): ${f.suggested_answer}`, 'callout'));
  wrap.append(el("span", name + (f.required ? " *" : "")), el("small", source));
  let input;
  const value = String(f.answer || "");
  if (["radio", "radio_group"].includes(f.type) && f.options?.length) {
    const group = el("fieldset", null, "radio-options");
    group.append(el("legend", name + (f.required ? " *" : "")));
    const controls = [];
    for (const option of f.options) {
      const label = el("label"),
        radio = el("input");
      radio.type = "radio";
      radio.name = "screening-" + f.name;
      radio.value = String(option.value);
      radio.checked = radio.value === value;
      radio.disabled = f.source === "verified_profile";
      label.append(radio, document.createTextNode(option.label || radio.value));
      group.append(label);
      controls.push(radio);
    }
    group.setAttribute("aria-label", name);
    wrap.append(group);
    return {
      wrap,
      input: group,
      value: () => controls.find((r) => r.checked)?.value || "",
    };
  }
  if (f.type === "checkbox") {
    input = el("input");
    input.type = "checkbox";
    input.checked =
      ["true", "yes", "1", "on"].includes(value.toLowerCase()) &&
      ["user_review", "verified_profile"].includes(f.source);
  } else if (f.options?.length) {
    input = el("select", null, "workspace-select");
    const multiple = ["multi_select", "multiselect", "checkbox_group"].includes(
      f.type,
    );
    input.multiple = multiple;
    if (!multiple) {
      const blank = el("option", "Choose your answer");
      blank.value = "";
      input.append(blank);
    }
    let selected = [];
    try {
      selected = JSON.parse(value);
    } catch {
      /* Existing single answers remain strings. */
    }
    for (const option of f.options) {
      const op = el("option", option.label || String(option.value));
      op.value = String(option.value);
      op.selected = multiple
        ? Array.isArray(selected) && selected.includes(op.value)
        : op.value === value;
      input.append(op);
    }
    if (!multiple) input.value = value;
    if (f.options.length > 10 || f.type === "multi_value_single_select") {
      const search = field("Search options for " + name, "search");
      search.input.oninput = () => {
        const query = search.input.value.toLowerCase();
        for (const option of input.options)
          option.hidden =
            !!option.value && !option.textContent.toLowerCase().includes(query);
      };
      wrap.append(search.wrap);
    }
    if (multiple)
      wrap.append(
        el(
          "small",
          "Select all applicable answers. Employer attachment and multi-select handling may require manual preparation.",
        ),
      );
  } else if (
    f.type === "textarea" ||
    /explain|describe|why|own words|cover letter/i.test(name)
  ) {
    input = el("textarea", null, "workspace-textarea");
    input.value = value;
  } else {
    input = el("input", null, "workspace-input");
    input.type =
      f.input_type ||
      (/\bdate\b|\bstart on\b/i.test(name)
        ? "date"
        : /how many|number of|years of/i.test(name)
          ? "number"
          : "text");
    input.value = value;
  }
  input.setAttribute("aria-label", name);
  input.disabled = f.source === "verified_profile";
  input.dataset.answerSource = source;
  wrap.append(input);
  if (f.required) input.setAttribute("aria-required", "true");
  return {
    wrap,
    input,
    value: () =>
      input.multiple
        ? input.selectedOptions.length
          ? JSON.stringify([...input.selectedOptions].map((o) => o.value))
          : ""
        : input.type === "checkbox"
          ? input.checked
            ? "true"
            : ""
          : input.value,
  };
}

function screening(body, job, ctx) {
  preparationControls(body, job, ctx);
  body.append(
    el("h3", "Screening answers"),
    el(
      "p",
      "Use your own words where required. Consent and sensitive questions are never selected for you.",
      "subtle",
    ),
  );
  const total = (job.fields || []).filter(
    (f) => f.required && f.type !== "input_file",
  ).length;
  const progress = el("div", null, "progress-track"),
    fill = el("span");
  fill.style.width =
    (total ? ((total - missingAnswers(job)) / total) * 100 : 0) + "%";
  progress.append(fill);
  body.append(
    el(
      "p",
      `${Math.max(0, total - missingAnswers(job))} of ${total} mandatory answers recorded`,
      "subtle",
    ),
    progress,
  );
  const form = el("form");
  form.onsubmit = (e) => e.preventDefault();
  const groups = new Map(),
    edits = {};
  for (const f of job.fields || []) {
    const title =
      f.source === "verified_profile"
        ? "Personal information"
        : /authoriz|sponsor|visa|eligible|notice|employment/i.test(
              f.label || "",
            )
          ? "Employment eligibility"
          : /consent|privacy|agree|declar|gender|ethnic|disabil|own words/i.test(
                f.label || "",
              )
            ? "Employer declarations · direct input required"
            : /python|technical|experience|years/i.test(f.label || "")
              ? "Technical experience"
              : "Employer questions";
    if (!groups.has(title)) {
      const box = el("div", null, "section-space");
      box.append(el("h3", title));
      const grid = el("div", null, "form-grid");
      box.append(grid);
      groups.set(title, grid);
      form.append(box);
    }
    const group = groups.get(title);
    if (f.type === "input_file") {
      const box = el("div", null, "field-label");
      box.append(
        el("span", (f.label || f.name) + (f.required ? " *" : "")),
        el(
          "small",
          f.name === "resume"
            ? "Registered personalized PDF · attachment hash checked by backend"
            : "Additional file: attach directly in the employer form; manual preparation required.",
        ),
      );
      group.append(box);
      continue;
    }
    const rendered = inputFor(f);
    if (f.answer_review_required) rendered.wrap.append(el("small", "Local AI draft: verify against the source facts, then save your reviewed answer."));
    if (f.evidence?.length || f.suggested_facts?.length) rendered.wrap.append(diagnostics("Supporting candidate facts", f.evidence || f.suggested_facts));
    if (f.answer_note) rendered.wrap.append(el("small", f.answer_note));
    rendered.input.oninput = () => {
      ctx.dirty = true;
    };
    group.append(rendered.wrap);
    if (f.source !== "verified_profile") edits[f.name] = rendered;
  }
  if (!job.fields?.length)
    form.append(
      empty(
        "Employer questions not inspected",
        "Use public form inspection above. Manual metadata entry is an advanced fallback for unsupported forms.",
      ),
    );
  else if (Object.keys(edits).length)
    form.append(
      button(
        "Save answer draft",
        async () => {
          await api("/api/operations", {
            id: job.id,
            action: "answers",
            answers: Object.fromEntries(
              Object.entries(edits).map(([k, v]) => [k, v.value()]),
            ),
          });
          ctx.dirty = false;
          await ctx.refresh();
          toast(
            "Answer draft saved. Application approval requires review again.",
          );
        },
        "primary",
      ),
    );
  const advanced = el("details", null, "section-space");
  advanced.append(el("summary", "Advanced manual form verification"), button("Record employer form check", () => formVerification(job, ctx)), diagnostics("Advanced observed field metadata", job.fields || []));
  body.append(form, advanced);
}

function preparationControls(body, job, ctx) {
  const box = el("section", null, "callout section-space"), active = ["queued", "running"].includes(job.preparation_state);
  box.append(el("strong", "Existing application engine"), el("p", job.preparation_note || "Inspect the public employer form automatically; candidate information stays local."));
  const inspect = button(active ? "Inspection in progress" : "Inspect employer form automatically", async () => { await api(`/api/operations/${job.id}/prepare`, { mode: "inspect" }); await ctx.refresh(["queue", "generations"]); toast("Existing browser inspector queued. No applicant data sent."); }, "primary");
  inspect.disabled = active;
  const fill = button("Prepare in employer browser", () => {
    const panel = el("div"), phrase = `PREPARE ${job.job.title} @ ${job.job.company}`;
    panel.append(el("p", "This transfers the exact approved CV and reviewed answers to a real employer page using the existing adapter. Submission remains disabled. Close the browser when finished; it expires after ten minutes.", "callout"), el("p", phrase));
    const permission = field("I authorize applicant-data transfer for this exact application", "checkbox"), policy = field("I checked that the platform permits this automation", "checkbox"), confirmation = field("Type the exact confirmation above");
    panel.append(permission.wrap, policy.wrap, confirmation.wrap, button("Open preparation browser", async () => { await api(`/api/operations/${job.id}/prepare`, { mode: "fill", allow_data_transfer: permission.input.checked, policy_permits: policy.input.checked, confirmation: confirmation.input.value }); document.getElementById("workspace-dialog").close(); toast("Existing adapter opening. It cannot submit the application."); }, "primary"));
    dialog("Authorize preparation only", panel);
  });
  fill.disabled = !job.cv_approved || !!job.blockers?.filter(r => !["Required screening answers remain unanswered", "Generated screening answers require your review"].includes(r)).length;
  box.append(inspect, fill);
  if (job.browser_preparation) box.append(diagnostics("Browser preparation evidence", job.browser_preparation));
  body.append(box);
}

function formVerification(job, ctx) {
  const box = el("div");
  box.addEventListener("input", () => {
    ctx.dirty = true;
  });
  box.append(
    el(
      "p",
      "Inspect the complete live form and preserve its exact labels, option values and required fields. Known restrictions and employer declarations cannot be removed.",
      "subtle",
    ),
    link(
      "Open employer form ↗",
      job.original_employer_url || job.job.apply_url,
    ),
  );
  const items = el("div");
  const controls = [];
  for (const f of job.fields || []) add(f);
  if (!controls.length) add();
  function add(existing = {}) {
    const row = el("section", null, "panel section-space"),
      grid = el("div", null, "form-grid");
    const name = field("Employer field name", "text", existing.name || ""),
      label = field("Employer question label", "text", existing.label || ""),
      type = select(
        "Control type",
        [
          ["input_text", "Text / number / date"],
          ["textarea", "Long text"],
          ["select", "Dropdown"],
          ["multi_value_single_select", "Searchable dropdown"],
          ["checkbox", "Checkbox / declaration"],
          ["input_file", "File attachment"],
        ],
        existing.type || "input_text",
      ),
      required = field("Required field", "checkbox");
    required.input.checked = !!existing.required;
    const options = field(
      "Options: one label | value per line",
      "textarea",
      (existing.options || []).map((o) => o.label + " | " + o.value).join("\n"),
    );
    grid.append(name.wrap, label.wrap, type.wrap, required.wrap, options.wrap);
    row.append(grid);
    if (
      existing.source === "verified_profile" ||
      /use only my own words/i.test(existing.label || "")
    ) {
      for (const f of [name, label, type, required, options])
        f.input.disabled = true;
      row.append(
        el(
          "p",
          "Verified identity or employer declaration is preserved.",
          "subtle",
        ),
      );
    } else
      row.append(
        button("Remove field", () => {
          row.remove();
          controls.splice(controls.indexOf(record), 1);
        }),
      );
    const record = { existing, row, name, label, type, required, options };
    controls.push(record);
    items.append(row);
  }
  box.append(
    items,
    button("Add observed field", () => add()),
  );
  const evidence = field(
      "Quote the employer’s India/worldwide eligibility evidence",
      "textarea",
      "",
    ),
    scope = select(
      "Confirmed eligibility",
      [
        ["india", "Can work remotely from India"],
        ["worldwide", "Worldwide remote"],
      ],
      job.eligibility?.status === "worldwide" ? "worldwide" : "india",
    ),
    confirmField = field(
      "I personally inspected the active listing, requirements and complete form",
      "checkbox",
    );
  box.append(
    evidence.wrap,
    scope.wrap,
    confirmField.wrap,
    button(
      "Save my form verification",
      async () => {
        if (!confirmField.input.checked)
          throw Error("Confirm that you personally checked the employer form.");
        const fields = controls.map((r) =>
          r.existing.source === "verified_profile" ||
          /use only my own words/i.test(r.existing.label || "")
            ? r.existing
            : {
                ...r.existing,
                name: r.name.input.value.trim(),
                label: r.label.input.value.trim(),
                type: r.type.input.value,
                required: r.required.input.checked,
                options: r.options.input.value
                  .split("\n")
                  .filter(Boolean)
                  .map((s) => {
                    const [label, ...value] = s.split("|");
                    return {
                      label: label.trim(),
                      value: (value.join("|") || label).trim(),
                    };
                  }),
                answer: r.existing.answer || "",
              },
        );
        await api("/api/operations/" + job.id + "/verify", {
          fields,
          evidence: evidence.input.value,
          eligibility: scope.input.value,
          confirmed: true,
        });
        ctx.dirty = false;
        document.getElementById("workspace-dialog").close();
        await ctx.refresh();
        toast("Form evidence saved. Known restrictions remain enforced.");
      },
      "primary",
    ),
  );
  dialog("Verify the employer form", box);
}

function applicationReview(body, job, ctx) {
  preparationControls(body, job, ctx);
  body.append(
    el("h3", "Prepared application"),
    definition([
      ["Employer", job.job.company],
      ["Role", job.job.title],
      [
        "CV",
        job.cv_approved ? "Approved personalized PDF" : "CV approval pending",
      ],
      [
        "Screening answers",
        missingAnswers(job) + " required answers unresolved",
      ],
      [
        "Employer form",
        job.form_verified ? (job.automatic_inspection?.complete ? "Automatically inspected" : "Manually verified") : "Inspection incomplete",
      ],
      ["Eligibility", readable(job.eligibility?.status)],
    ]),
  );
  const note = field("Your review notes", "textarea", job.review_note || "");
  note.input.oninput = () => {
    ctx.dirty = true;
  };
  body.append(
    el("div", null, "section-space"),
    note.wrap,
    button("Save review notes", async () => {
      await api("/api/operations", {
        id: job.id,
        action: "note",
        note: note.input.value,
      });
      ctx.dirty = false;
      await ctx.refresh();
      toast("Review notes saved.");
    }),
  );
  if (job.blockers.length) {
    const blockers = el("div", null, "callout");
    blockers.append(el("strong", "Resolve these items before approval"));
    for (const text of job.blockers) blockers.append(el("p", "• " + text));
    body.append(blockers);
  }
  const approve = button(
    job.application_approved
      ? "Application approved"
      : "Approve prepared application",
    async () => {
      await api("/api/operations", {
        id: job.id,
        action: "approve_application",
      });
      ctx.reviewStage = 4;
      await ctx.refresh();
      toast("Application approved locally. Nothing has been submitted.");
    },
    "primary",
  );
  approve.disabled = job.blockers.length > 0 || job.application_approved;
  body.append(
    el("div", null, "section-space"),
    approve,
    button("Revoke approvals", async () => {
      await api("/api/operations", { id: job.id, action: "revoke" });
      await ctx.refresh();
    }),
  );
  const timeline = el("ul", null, "timeline");
  for (const event of job.review_history || []) {
    const li = el("li");
    li.append(
      el("span", null, "timeline-dot"),
      el("span", readable(event.action) + " · " + date(event.at)),
    );
    timeline.append(li);
  }
  if (job.reviewed_at && !timeline.children.length)
    timeline.append(el("li", "Last review recorded: " + date(job.reviewed_at)));
  body.append(
    el("h3", "Approval history"),
    timeline.children.length
      ? timeline
      : el("p", "No review history recorded.", "subtle"),
  );
}

function submission(body, job, ctx) {
  const attempt = ctx.data.queue.execution?.submission_attempts?.find(
    (a) => a.packet_id === job.id,
  );
  body.append(
    el("h3", "Individual submission approval"),
    el(
      "p",
      "Local CV and application approval never submits a form. Each attempt also requires exact job confirmation and platform permission. There are no automatic retries.",
      "subtle",
    ),
    definition([
      ["CV approval", job.cv_approved ? "Approved" : "Pending"],
      [
        "Application approval",
        job.application_approved ? "Approved" : "Pending",
      ],
      [
        "Execution",
        attempt ? readable(attempt.state) : "No submission attempted",
      ],
      [
        "Confirmation",
        attempt?.state === "submitted"
          ? "Recorded by the adapter"
          : "Not recorded",
      ],
    ]),
  );
  if (attempt?.note) body.append(el("div", attempt.note, "callout"));
  const open = button(
    "Review specific submission",
    async () => {
      const review = await api(
        "/api/operations/" + job.id + "/submission-review",
      );
      const panel = el("div");
      panel.append(
        el(
          "div",
          "This is a real application. Proceed only after reviewing this exact job, attachment, truthful answers and employer rules.",
          "callout",
        ),
        definition([
          ["Role", job.job.title],
          ["Employer", job.job.company],
          ["CV", job.cv_id?.slice(0, 10) + "… · exact registered attachment"],
          ["Application URL", job.job.apply_url],
        ]),
      );
      const policy = field("Public platform permission / policy URL", "url"),
        permission = field(
          "I reviewed the platform rules and this automation is permitted",
          "checkbox",
        ),
        confirmation = field("Type the exact confirmation below");
      panel.append(
        policy.wrap,
        permission.wrap,
        el("p", review.confirmation, "readable-text"),
        confirmation.wrap,
      );
      const submit = button(
        "Submit this exact application once",
        async () => {
          if (
            !permission.input.checked ||
            confirmation.input.value !== review.confirmation
          )
            throw Error(
              "Review permission and enter the exact job confirmation.",
            );
          await api("/api/operations/" + job.id + "/submit", {
            digest: review.digest,
            policy_url: policy.input.value,
            policy_permits: true,
            confirmation: confirmation.input.value,
          });
          document.getElementById("workspace-dialog").close();
          toast("One attempt started. Inspect history before any retry.");
          await ctx.refresh();
        },
        "danger",
      );
      submit.disabled = true;
      const update = () => {
        submit.disabled =
          !permission.input.checked ||
          confirmation.input.value !== review.confirmation ||
          !policy.input.validity.valid ||
          !policy.input.value;
      };
      permission.input.onchange = update;
      confirmation.input.oninput = update;
      policy.input.oninput = update;
      panel.append(
        submit,
        diagnostics("Advanced exact packet evidence", review.packet),
      );
      dialog("Specific real application consent", panel);
    },
    "primary",
  );
  open.disabled =
    !job.application_approved || job.blockers.length > 0 || !!attempt;
  body.append(el("div", null, "section-space"), open);
}


// PHASE25M_POLICY_REVIEW_PANEL
function professionalPolicyPanel(job) {

  const panel = el("details", null, "panel section-space");

  panel.append(
    el("summary", "Employer policy and screening assistance")
  );

  const content = el("div", null, "section-space");

  panel.append(content);

  const endpoint = "/api/kb/application/employer-policy";

  async function call(data) {

    const url = data
      ? endpoint
      : endpoint + "?packet_id=" + encodeURIComponent(job.id);

    const response = await fetch(url, data ? {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(data)
    } : {
      credentials: "same-origin"
    });

    const result = await response.json();

    if (!response.ok) {
      throw new Error(result.error || "Policy request failed");
    }

    return result;
  }

  async function load() {

    content.replaceChildren(
      el("p", "Checking application policy...", "subtle")
    );

    try {

      const state = await call();

      content.replaceChildren(
        el("p", "Current policy: " + readable(state.status)),
        link("Open exact employer form", state.url),
        el("p",
          "Review the full employer instructions. " +
          "Never approve assistance where the employer " +
          "requires applicant-authored responses.",
          "subtle"
        )
      );

      if (state.explicitly_restricted) {
        content.append(
          el("p",
            "Applicant-authored restriction detected. " +
            "Draft generation remains blocked.",
            "callout"
          )
        );
        return;
      }

      const questions = el("details");

      questions.append(
        el("summary",
          "Inspected questions (" + state.questions.length + ")")
      );

      for (const question of state.questions) {
        questions.append(el("p", question));
      }

      content.append(questions);

      if (!state.reviewable) {

        content.append(
          el("p",
            "A complete inspection of the exact employer URL " +
            "is required before policy authorization.",
            "callout"
          )
        );

      } else {

        const evidence = document.createElement("textarea");

        evidence.rows = 5;
        evidence.maxLength = 12000;
        evidence.placeholder =
          "Paste the relevant employer policy wording.";

        evidence.setAttribute(
          "aria-label",
          "Employer policy evidence"
        );

        const confirmation = document.createElement("input");

        confirmation.type = "checkbox";

        const label = document.createElement("label");

        label.append(
          confirmation,
          document.createTextNode(
            " I reviewed the complete employer policy " +
            "and confirmed that screening assistance is not prohibited."
          )
        );

        const save = button(
          "Authorize review-only assistance",
          async () => {

            if (!confirmation.checked) {
              message.textContent = "Confirm your policy review first.";
              return;
            }

            if (evidence.value.trim().length < 20) {
              message.textContent = "Provide relevant policy evidence.";
              return;
            }

            try {

              const result = await call({
                packet_id: job.id,
                action: "record",
                decision: "reviewed_no_restriction",
                policy_text: evidence.value,
                form_digest: state.form_digest,
                confirmed: true,
                reviewed_complete_policy: true
              });

              message.textContent =
                "Saved: " + readable(result.status) +
                ". Reinspect this application and refresh the review.";

              save.disabled = true;

            } catch (error) {
              message.textContent = error.message;
            }
          }
        );

        const message = el("p", "", "subtle");

        message.setAttribute("role", "status");

        content.append(
          evidence,
          label,
          save,
          message
        );
      }

      const revoke = button("Revoke drafting permission", async () => {

        if (!window.confirm(
          "Revoke assistance for this exact application?"
        )) return;

        try {

          await call({
            packet_id: job.id,
            action: "revoke",
            form_digest: state.form_digest,
            confirmed: true
          });

          await load();

        } catch (error) {

          content.append(
            el("p", error.message, "callout")
          );
        }
      });

      content.append(revoke);

      content.append(
        el("p",
          "Policy review does not approve the application, " +
          "fill employer fields or submit anything.",
          "subtle"
        )
      );

    } catch (error) {

      content.replaceChildren(
        el("p", error.message, "callout")
      );
    }
  }

  panel.addEventListener("toggle", () => {
    if (panel.open) load();
  });

  return panel;
}
