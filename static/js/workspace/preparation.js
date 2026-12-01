import { api } from "./ui.js";

const ENDPOINT = "/api/kb/application/preparation-plan";

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function safeEmployerUrl(value) {
    try {
        const url = new URL(value);
        if (
            url.protocol !== "https:" ||
            url.username ||
            url.password
        ) return null;
        return url.href;
    } catch {
        return null;
    }
}

export function renderPreparationPlan(container, data, openReview, openStudio) {
    container.replaceChildren();

    if (
        !data ||
        data.submission_authorized !== false ||
        !Array.isArray(data.queue)
    ) {
        container.append(
            element("p", "Preparation plan unavailable.")
        );
        return;
    }

    const heading = element("h2", "Daily application preparation");
    container.append(heading);

    container.append(element(
        "p",
        "Review candidates individually. No automatic submissions."
    ));

    const stats = element("div");
    stats.style.display = "grid";
    stats.style.gridTemplateColumns =
        "repeat(auto-fit, minmax(130px, 1fr))";
    stats.style.gap = "10px";

    const metrics = [
        ["Candidates", data.queue_size],
        ["Daily target", data.target],
        ["Shortfall", data.capacity_shortfall],
        ["Foreign currency", data.foreign_currency_candidates],
        ["Manual-only", data.applicant_authored_count]
    ];

    for (const [label, value] of metrics) {
        const metric = element("div");
        metric.style.padding = "12px";
        metric.style.border = "1px solid #8885";
        metric.style.borderRadius = "8px";
        metric.append(
            element("small", label),
            element("h3", value ?? 0)
        );
        stats.append(metric);
    }

    container.append(stats);

    const controls = element("div");
    controls.style.display = "flex";
    controls.style.flexWrap = "wrap";
    controls.style.gap = "10px";
    controls.style.margin = "16px 0";

    const search = element("input");
    search.type = "search";
    search.placeholder = "Search company or role";
    search.setAttribute("aria-label", "Search preparation candidates");

    const filter = element("select");
    filter.setAttribute("aria-label", "Preparation action");

    const actions = [
        ...new Set(data.queue.map(item => item.next_action))
    ].sort();

    filter.append(new Option("All actions", ""));

    for (const action of actions) {
        filter.append(new Option(
            String(action).replaceAll("_", " "),
            action
        ));
    }

    const currency = element("select");
    currency.setAttribute("aria-label", "Compensation filter");
    currency.append(
        new Option("All compensation", ""),
        new Option("Foreign currency mentioned", "foreign"),
        new Option("Compensation needs review", "unknown")
    );

    controls.append(search, filter, currency);
    container.append(controls);

    const count = element("p");
    count.setAttribute("aria-live", "polite");

    const list = element("div");
    list.style.display = "grid";
    list.style.gap = "10px";

    container.append(count, list);

    function redraw() {
        list.replaceChildren();

        const query = search.value.trim().toLowerCase();

        const items = data.queue.filter(item => {
            const text = `${item.title || ""} ${item.company || ""}`
                .toLowerCase();

            const foreign = item.compensation_status ===
                "FOREIGN_CURRENCY_MENTIONED";

            return (
                (!query || text.includes(query)) &&
                (!filter.value || item.next_action === filter.value) &&
                (!currency.value ||
                    (currency.value === "foreign" && foreign) ||
                    (currency.value === "unknown" && !foreign))
            );
        });

        count.textContent =
            `${items.length} of ${data.queue.length} candidates`;

        for (const item of items) {
            const card = element("article");

            card.style.padding = "14px";
            card.style.border = "1px solid #8885";
            card.style.borderRadius = "8px";
            card.style.overflowWrap = "anywhere";

            card.append(
                element("h3", item.title || "Unknown role"),
                element("p", item.company || "Unknown employer"),
                element("p", item.location || "Location unverified"),
                element(
                    "p",
                    "Compensation: " +
                    String(item.compensation_status || "UNVERIFIED")
                        .replaceAll("_", " ")
                ),
                element(
                    "p",
                    "Next action: " +
                    String(item.next_action || "REVIEW")
                        .replaceAll("_", " ")
                )
            );

            if (item.applicant_authored_manual_only) {
                const warning = element(
                    "strong",
                    "Applicant-authored answers required. Manual only."
                );
                card.append(warning);
            }

            if (item.recorded_question_count) {
                card.append(element(
                    "p",
                    `${item.recorded_question_count} recorded form fields`
                ));
            }

            if (item.packet_id && openReview) {
                const review = element("button", "Review personalized CV");
                review.type = "button";
                review.onclick = () => openReview(item.packet_id, 1);
                const screening = element("button", "Review screening answers");
                screening.type = "button";
                screening.onclick = () => openReview(item.packet_id, 2);
                card.append(review, screening);
            } else if (openStudio) {
                const studio = element("button", "Open CV Studio");
                studio.type = "button";
                studio.onclick = openStudio;
                card.append(studio);
            }

            if (item.can_generate_cv) {
                const retry = element("button", "Retry CV generation");
                retry.type = "button";
                const status = element("p");
                status.setAttribute("role", "status");
                retry.onclick = async () => {
                    retry.disabled = true;
                    try {
                        await api(ENDPOINT + "/cv", {request_id: item.request_id});
                        status.textContent = "CV generation queued.";
                    } catch (error) {
                        status.textContent = error.message;
                        retry.disabled = false;
                    }
                };
                card.append(retry, status);
            }

            const url = safeEmployerUrl(item.url);

            if (url) {
                const link = element("a", "Open employer application");
                link.href = url;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                link.style.display = "block";
                card.append(link);
            }

            card.append(element(
                "small",
                "Individual review required. Submission not authorized."
            ));

            list.append(card);
        }

        if (!items.length) {
            list.append(element("p", "No matching candidates."));
        }
    }

    search.addEventListener("input", redraw);
    filter.addEventListener("change", redraw);
    currency.addEventListener("change", redraw);

    redraw();
}

export async function loadPreparationPlan(container, openReview, openStudio) {
    container.replaceChildren(element("p", "Loading preparation plan..."));

    try {
        const response = await fetch(ENDPOINT, {
            method: "GET",
            credentials: "same-origin",
            cache: "no-store",
            headers: {Accept: "application/json"}
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        renderPreparationPlan(container, await response.json(), openReview, openStudio);
    } catch {
        container.replaceChildren(element(
            "p",
            "Preparation plan unavailable for the current session."
        ));
    }
}

export function mountPreparationPanel(openReview, openStudio) {
    const panel = element("dialog");
    panel.id = "autoapply-preparation-panel";
    panel.setAttribute("aria-label", "Suggested application preparation");
    panel.style.width = "min(920px, 92vw)";
    panel.style.maxHeight = "85vh";
    panel.style.overflow = "auto";
    panel.style.padding = "20px";

    const content = element("div");
    const closePanel = () => panel.close();
    const load = () => loadPreparationPlan(
        content,
        (packetId, stage) => openReview(packetId, stage, closePanel),
        () => openStudio(closePanel)
    );

    const close = element("button", "Close");
    close.type = "button";
    close.addEventListener("click", () => panel.close());

    const refresh = element("button", "Refresh plan");
    refresh.type = "button";
    refresh.addEventListener(
        "click",
        load
    );

    panel.append(close, refresh, content);

    document.body.append(panel);
    return () => {
        if (!panel.open) panel.showModal();
        load();
    };
}
