import json
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

ATS_DOMAINS = {
    "greenhouse.io": "GREENHOUSE",
    "lever.co": "LEVER",
    "myworkdayjobs.com": "WORKDAY",
    "ashbyhq.com": "ASHBY",
    "smartrecruiters.com": "SMARTRECRUITERS",
    "workable.com": "WORKABLE",
    "icims.com": "ICIMS",
    "jobvite.com": "JOBVITE",
    "bamboohr.com": "BAMBOOHR",
    "recruitee.com": "RECRUITEE",
}

AGGREGATORS = {
    "himalayas.app",
    "remotive.com",
    "linkedin.com",
    "indeed.com",
    "remoteok.com",
}


def matches_domain(host, domain):
    return host == domain or host.endswith("." + domain)


def safe_url(value):
    try:
        parsed = urlsplit(str(value or ""))

        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return None

        return parsed

    except ValueError:
        return None


def classify_destination(url):
    parsed = safe_url(url)

    if not parsed:
        return "INVALID"

    host = parsed.hostname.lower()

    for domain, platform in ATS_DOMAINS.items():
        if matches_domain(host, domain):
            return platform

    if any(matches_domain(host, d) for d in AGGREGATORS):
        return "AGGREGATOR"

    return "EXTERNAL_EMPLOYER_UNVERIFIED"


class ListingParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.structured = []
        self.current_link = None
        self.capture_json = False
        self.json_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == "a":
            self.current_link = {
                "href": attrs.get("href", ""),
                "text": attrs.get("aria-label", ""),
                "rel": attrs.get("rel", ""),
            }

        if (
            tag == "script"
            and attrs.get("type") == "application/ld+json"
        ):
            self.capture_json = True
            self.json_parts = []

    def handle_data(self, data):
        if self.current_link is not None:
            self.current_link["text"] += " " + data

        if self.capture_json:
            self.json_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current_link is not None:
            self.links.append(self.current_link)
            self.current_link = None

        if tag == "script" and self.capture_json:
            self.capture_json = False

            try:
                self.structured.append(
                    json.loads("".join(self.json_parts))
                )
            except (TypeError, ValueError):
                pass


def extract_destinations(html, listing_url):
    parser = ListingParser()
    parser.feed(html)

    candidates = {}

    for link in parser.links:
        label = " ".join(link["text"].lower().split())

        url = urljoin(listing_url, link["href"])

        platform = classify_destination(url)

        if platform in {"INVALID", "AGGREGATOR"}:
            continue

        if not (
            "apply" in label
            or "application" in label
            or "view job" in label
            or "original posting" in label
            or "employer website" in label
        ):
            continue

        candidates[url] = {
            "url": url,
            "platform": platform,
            "link_text": label[:150],
            "identity_verified": False,
            "source": "public_application_link",
        }

    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)

        elif isinstance(value, dict):
            if value.get("@type") == "JobPosting":
                for key in ("applicationUrl", "url"):
                    url = value.get(key)

                    if not isinstance(url, str):
                        continue

                    platform = classify_destination(url)

                    if platform in {"INVALID", "AGGREGATOR"}:
                        continue

                    candidates[url] = {
                        "url": url,
                        "platform": platform,
                        "identity_verified": False,
                        "source": "jobposting_" + key,
                    }

            for item in value.values():
                if isinstance(item, (dict, list)):
                    walk(item)

    for item in parser.structured:
        walk(item)

    return list(candidates.values())


def resolve_listing(item, fetcher):
    result = {
        "request_id": item.get("request_id"),
        "title": item.get("title"),
        "company": item.get("company"),
        "status": "MANUAL_REVIEW",
        "destinations": [],
        "submission_authorized": False,
        "candidate_data_transmitted": False,
        "applications_submitted": 0,
    }

    if item.get("submission_authorized") is not False:
        result["status"] = "UNSAFE_INPUT_BLOCKED"
        return result

    url = item.get("recorded_urls", {}).get(
        "apply_url", {}
    ).get("url")

    parsed = safe_url(url)

    if not parsed or parsed.hostname not in {
        "himalayas.app",
        "www.himalayas.app",
        "remotive.com",
        "www.remotive.com",
    }:
        result["status"] = "UNSUPPORTED_LISTING_SOURCE"
        return result

    try:
        response = fetcher(url)
    except Exception as exc:
        result["status"] = "LISTING_FETCH_FAILED"
        result["error_type"] = type(exc).__name__
        return result

    result["http_status"] = response.status_code

    if response.status_code in {401, 403, 429}:
        result["status"] = "ACCESS_RESTRICTED_STOP"
        return result

    if response.status_code in {404, 410}:
        result["status"] = "LISTING_UNAVAILABLE"
        return result

    if 300 <= response.status_code < 400:
        result["status"] = "REDIRECT_MANUAL_REVIEW"
        result["redirect_present"] = bool(
            response.headers.get("Location")
        )
        return result

    if response.status_code != 200:
        result["status"] = "LISTING_HTTP_REVIEW"
        return result

    html = response.text

    if len(html) > 8000000:
        result["status"] = "RESPONSE_SIZE_REVIEW"
        return result

    lower = html.lower()

    if (
        "verify you are human" in lower
        or "checking your browser" in lower
        or "attention required! | cloudflare" in lower
    ):
        result["status"] = "ACCESS_RESTRICTED_STOP"
        return result

    destinations = extract_destinations(html, url)

    result["destinations"] = destinations

    supported = [
        destination for destination in destinations
        if destination["platform"] in {
            "GREENHOUSE", "LEVER", "WORKDAY", "ASHBY"
        }
    ]

    if len(supported) == 1:
        result["status"] = "SUPPORTED_ATS_CANDIDATE_FOUND"

    elif supported:
        result["status"] = "MULTIPLE_ATS_DESTINATIONS_REVIEW"

    elif destinations:
        result["status"] = "EXTERNAL_DESTINATION_REVIEW"

    else:
        result["status"] = "APPLICATION_LINK_NOT_EXPOSED"

    return result
