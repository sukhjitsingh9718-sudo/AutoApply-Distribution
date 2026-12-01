function element(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = String(text);
    return node;
}

export function renderExternalReview(container, data, openReview) {
    container.replaceChildren();

    if (
        !data ||
        !Array.isArray(data.results) ||
        data.submission_authorized !== false ||
        data.automatic_retry_allowed !== false
    ) {
        container.append(element("p", "Review data unavailable."));
        return;
    }

    const metrics = element("p",
        `${data.total_candidates} vacancies | ` +
        `${data.possible_duplicates} possible duplicates | ` +
        `${data.valid_cv_attachments} valid CVs`
    );

    const warning = element("p",
        "Manual employer review required. No automatic retries, " +
        "form filling or application submission."
    );

    warning.style.color = "#b7791f";

    const search = element("input");
    search.type = "search";
    search.placeholder = "Search employer or role";
    search.setAttribute("aria-label", "Search external applications");
    search.style.width = "100%";

    const filter = element("select");
    filter.setAttribute("aria-label", "Filter external applications");

    for (const [value, label] of [
        ["all", "All vacancies"],
        ["duplicates", "Possible duplicates"],
        ["cv", "Existing valid CV"],
        ["manual", "Manual routing required"]
    ]) {
        const option = element("option", label);
        option.value = value;
        filter.append(option);
    }

    const list = element("div");
    const count = element("p");

    function refresh() {
        const query = search.value.toLowerCase();

        const rows = data.results.filter(item => {
            const matches = `${item.company} ${item.title}`
                .toLowerCase().includes(query);

            if (!matches) return false;

            if (filter.value === "duplicates")
                return item.possible_duplicate === true;

            if (filter.value === "cv")
                return item.cv_attachment_valid === true;

            if (filter.value === "manual")
                return !item.possible_duplicate;

            return true;
        });

        list.replaceChildren();
        count.textContent = `${rows.length} vacancies shown`;

        for (const item of rows) {
            const card = element("article");
            card.style.cssText =
                "border:1px solid #8885;border-radius:8px;" +
                "padding:12px;margin:8px 0;overflow-wrap:anywhere;";

            card.append(
                element("strong", item.title),
                element("p", item.company),
                element("p", item.next_action.replaceAll("_", " ")),
                element("p", item.cv_attachment_valid
                    ? "Existing CV attachment verified"
                    : "CV attachment not available")
            );

            try {
                const url = new URL(item.listing_url);

                if (
                    url.protocol === "https:" &&
                    !url.username &&
                    !url.password &&
                    (!url.port || url.port === "443") &&
                    [
                        "himalayas.app", "www.himalayas.app",
                        "remotive.com", "www.remotive.com"
                    ].includes(url.hostname)
                ) {
                    const link = element("a", "Open original listing");
                    link.href = url.href;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                    card.append(link);
                }
            } catch {
                card.append(element("p", "Invalid listing URL"));
            }

            if (item.possible_duplicate) {
                card.append(element("p",
                    "Possible duplicate - review before proceeding."
                ));
            }

            if (item.packet_id && openReview) {
                const review = element("button", "Open application review");
                review.type = "button";
                review.onclick = () => openReview(item.packet_id);
                card.append(review);
            }

            list.append(card);
        }
    }

    search.addEventListener("input", refresh);
    filter.addEventListener("change", refresh);

    container.append(metrics, warning, search, filter, count, list);
    refresh();
}

export function mountExternalReview(openReview) {
    const dialog = element("dialog");
    dialog.id = "autoapply-external-review-panel";
    dialog.setAttribute("aria-label", "External employer routing");

    dialog.style.cssText =
        "width:min(720px,92vw);max-height:85vh;" +
        "overflow:auto;padding:20px;border-radius:12px;";

    const close = element("button", "Close");
    close.type = "button";
    close.addEventListener("click", () => dialog.close());

    const content = element("div");

    dialog.append(
        element("h2", "External employer routing"),
        close,
        content
    );

    document.body.append(dialog);
    return async () => {
        content.replaceChildren(element("p", "Loading review queue..."));

        if (!dialog.open) dialog.showModal();

        try {
            const response = await fetch(
                "/api/kb/application/external-review",
                {credentials: "same-origin", cache: "no-store"}
            );

            if (!response.ok) throw new Error("Review unavailable");

            renderExternalReview(content, await response.json(), packetId =>
                openReview(packetId, 0, () => dialog.close())
            );

        } catch {
            content.replaceChildren(
                element("p", "Unable to load external review queue.")
            );
        }
    };
}
