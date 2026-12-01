import {api, button, definition, dialog, el, field, select, toast} from "./ui.js";

const formats = [
  ["cover_letter", "Cover letter"], ["introduction", "Recruiter introduction"],
  ["follow_up", "Application follow-up"], ["availability", "Interview availability"],
  ["thank_you", "Thank you"], ["status", "Status request"], ["role", "Role clarification"],
  ["compensation", "Compensation clarification"], ["withdrawal", "Withdrawal"],
];

export async function openCareer(application) {
  const path = "/api/workspace/career/" + application.id;
  const state = await api(path);
  const body = el("div", null, "section-space");

  const interview = el("details", null, "panel section-space");
  interview.append(el("summary", "Interview practice"));
  interview.append(el("p", state.interview.note));
  interview.append(el("p", state.interview.behavioral_prompt));
  if (!state.interview.questions.length)
    interview.append(el("p", "No vacancy description is linked to this record.", "subtle"));
  for (const item of state.interview.questions) {
    interview.append(el("h3", item.question));
    interview.append(el("p", item.requirement));
    interview.append(el("p", item.verified_example ? "Verified example: " + item.verified_example : "Review the evidence gap before answering.", "subtle"));
    interview.append(el("p", item.structure, "subtle"));
  }

  const drafts = el("details", null, "panel section-space"),
    kind = select("Draft type", formats, "introduction"),
    formal = field("Formal tone", "checkbox"),
    short = field("Short message", "checkbox"),
    output = el("div");
  drafts.append(el("summary", "Recruiter message drafts"), kind.wrap, formal.wrap, short.wrap);
  drafts.append(button("Prepare local draft", async () => {
    const draft = await api(path, {
      action: "draft", kind: kind.input.value, formal: formal.input.checked, short: short.input.checked,
    });
    output.replaceChildren(el("strong", draft.subject), el("pre", draft.body, "readable-text"));
  }), output);

  const offer = el("details", null, "panel section-space"),
    recorded = state.offer || {},
    amount = field("Gross compensation", "number", recorded.amount ?? ""),
    currency = field("Currency code", "text", recorded.currency ?? ""),
    period = select("Pay period", [["annual", "Annual"], ["hourly", "Hourly"], ["contract", "Whole contract"]], recorded.period ?? "annual"),
    hours = field("Hours per week", "number", recorded.hours_per_week ?? ""),
    weeks = field("Contract weeks", "number", recorded.weeks ?? ""),
    work = field("Remote arrangement", "text", recorded.work_arrangement ?? ""),
    benefits = field("Benefits", "text", recorded.benefits ?? ""),
    deadline = field("Acceptance deadline", "date", recorded.accept_by ?? ""),
    result = el("p", null, "subtle");
  offer.append(el("summary", "Record an offer"), amount.wrap, currency.wrap, period.wrap, hours.wrap, weeks.wrap, work.wrap, benefits.wrap, deadline.wrap);
  offer.append(button("Save offer", async () => {
    const saved = await api(path, {action: "offer", offer: {
      amount: amount.input.value, currency: currency.input.value.trim().toUpperCase(),
      period: period.input.value, hours_per_week: hours.input.value, weeks: weeks.input.value,
      work_arrangement: work.input.value, benefits: benefits.input.value, accept_by: deadline.input.value,
      notes: recorded.notes ?? "",
    }});
    result.textContent = saved.offer.estimated_gross_contract
      ? "Estimated gross contract total: " + saved.offer.currency + " " + saved.offer.estimated_gross_contract
      : "Offer saved as entered.";
    toast("Offer recorded locally.");
  }), result);

  body.append(interview, drafts, offer);
  dialog(application.job_title + " · Career tools", body);
}

export async function openOffers() {
  const rows = await api("/api/workspace/offers");
  const body = el("div");
  if (!rows.length) body.append(el("p", "Open a recorded application to add its offer."));
  for (const row of rows) {
    const offer = row.offer_json;
    body.append(el("h3", row.company + " · " + row.job_title));
    body.append(definition([
      ["Gross compensation", offer.currency + " " + offer.amount + " · " + offer.period],
      ["Gross contract estimate", offer.estimated_gross_contract == null ? null : offer.currency + " " + offer.estimated_gross_contract],
      ["Remote arrangement", offer.work_arrangement], ["Benefits", offer.benefits], ["Accept by", offer.accept_by],
    ]));
  }
  dialog("Recorded offers", body);
}

export async function openInsights() {
  const body = el("div");
  const period = select("Reporting period", [["7", "7 days"], ["30", "30 days"], ["90", "90 days"]], "30");
  const report = el("div", null, "section-space");
  const load = async () => {
    const summary = await api("/api/workspace/career-insights?days=" + period.input.value);
    report.replaceChildren(
      el("p", summary.note, "subtle"),
      definition([["Observed vacancies", summary.distinct_vacancies], ["Qualified by discovery rules", summary.qualified]]),
      el("h3", "Skills observed in postings"),
      definition(summary.skill_demand.map(row => [row.skill, row.postings + " postings · " + row.evidence])),
      el("h3", "Employer posting observations"),
      definition(summary.observed_employers.map(row => [row.employer, row.postings + " distinct postings"])),
      el("h3", "Recorded application outcomes"),
      definition(Object.entries(summary.recorded_statuses)),
    );
  };
  body.append(period.wrap, button("Update period", load), report);
  await load();
  dialog("Career insights", body);
}
