"""Explicit one-application hosted-form execution; never called by daily scheduling."""
import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def hosted_performer(config, *, mode="submit", on_prepared=None):
    if mode not in {"submit", "inspect", "prepare"}:
        raise ValueError("Unknown adapter operation")
    def perform(job, pdf, packet, before_submit):
        import requests
        from playwright.sync_api import sync_playwright

        from bot.bot import APPLIERS
        from bot.browser import _find_system_chrome
        from core.application_preparation import (
            inspect_preparation,
            public_employer_url,
            public_metadata_read,
        )
        from core.controlled_submission import PLATFORMS
        from core.daily_operations import stopped
        from core.filter import ScoredJob

        origin = public_employer_url(job.apply_url)
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(f"https://{origin.netloc}/robots.txt", timeout=(5, 15), allow_redirects=False)
            parser = RobotFileParser()
            parser.parse(response.text.splitlines() if response.status_code == 200 else ["User-agent: *", "Allow: /" if response.status_code == 404 else "Disallow: /"])
            if not parser.can_fetch("AutoApplyPublicReader", job.apply_url):
                raise ValueError("Platform access policy requires manual handling")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=_find_system_chrome(), headless=mode == "inspect")
            try:
                page = browser.new_page(service_workers="block")
                click_authorized = False
                blocked_reads: list[dict] = []

                def guard(route):
                    target = urlsplit(route.request.url)
                    allowed = target.scheme == "https" and not stopped()
                    if route.request.method not in {"GET", "HEAD"}:
                        allowed = allowed and (click_authorized or public_metadata_read(route.request))
                    if route.request.method not in {"GET", "HEAD"} or route.request.is_navigation_request():
                        allowed = allowed and target.hostname == origin.hostname
                    if mode != "submit":
                        try:
                            public_employer_url(route.request.url)
                        except (ValueError, OSError):
                            allowed = False
                        if route.request.is_navigation_request():
                            allowed = allowed and parser.can_fetch("AutoApplyPublicReader", route.request.url)
                    if mode == "submit" and route.request.is_navigation_request() and route.request.frame == page.main_frame:
                        allowed = allowed and target.path.rstrip("/") in {origin.path.rstrip("/"), origin.path.rstrip("/") + "/apply", origin.path.rstrip("/") + "/application"}
                    if not allowed and mode == 'inspect' and len(blocked_reads) < 12:
                        try:
                            payload = route.request.post_data_json or {}
                        except Exception:
                            payload = {}
                        blocked_reads.append({'host': target.hostname, 'path': target.path, 'method': route.request.method, 'operation': payload.get('operationName') if isinstance(payload, dict) else None, 'variable_keys': list((payload.get('variables') or {}).keys()) if isinstance(payload, dict) and isinstance(payload.get('variables'), dict) else []})
                    route.continue_() if allowed else route.abort()

                page.route("**/*", guard)
                if mode == "prepare":
                    page.add_init_script("""document.addEventListener('submit',e=>{e.preventDefault();e.stopImmediatePropagation();},true);
                      document.addEventListener('click',e=>{const b=e.target.closest('button,input[type=submit],[role=button]');
                        if(b&&/submit|send application/i.test((b.innerText||b.value||'')+' '+(b.getAttribute('aria-label')||''))){e.preventDefault();e.stopImmediatePropagation();}},true);""")
                if mode == "inspect":
                    from core.eligibility_enrichment import parse_eligibility

                    url = job.apply_url
                    if origin.hostname == "jobs.lever.co" and not url.rstrip("/").endswith("/apply"):
                        url = url.rstrip("/") + "/apply"
                    inspected_response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    try:
                        page.wait_for_selector('input[type=file],input[type=email],input[name=email],#captcha', state='attached', timeout=6000)
                    except Exception:
                        pass  # An inaccessible or non-form page remains explicitly unverified.
                    page.wait_for_timeout(1200)
                    observed = inspect_preparation(page)
                    if (not observed.get('application_form') or all(f.get('type') == 'input_file' for f in observed.get('fields', []))) and not observed.get('challenge_active'):
                        from urllib.parse import urljoin

                        for anchor in page.locator('a[href]').all():
                            text = (anchor.inner_text() or '').strip().lower()
                            if text not in {'apply', 'apply now', 'apply for this job', 'apply for this position'}:
                                continue
                            destination = urljoin(page.url, anchor.get_attribute('href') or '')
                            target = urlsplit(destination)
                            if target.scheme != 'https' or target.hostname != origin.hostname or destination.split('#')[0] == page.url.split('#')[0] or not parser.can_fetch('AutoApplyPublicReader', destination):
                                continue
                            inspected_response = page.goto(destination, wait_until='domcontentloaded', timeout=30000)
                            page.wait_for_timeout(1500)
                            observed = inspect_preparation(page)
                            observed['followed_public_apply_link'] = True
                            break
                    if origin.hostname in {'boards.greenhouse.io', 'job-boards.greenhouse.io'}:
                        import re

                        parts = origin.path.strip('/').split('/')
                        if len(parts) == 3 and parts[1] == 'jobs' and re.fullmatch(r'[\w-]+', parts[0]) and parts[2].isdigit():
                            from core.application_preparation import merge_greenhouse_schema

                            try:
                                with requests.Session() as public:
                                    public.trust_env = False
                                    metadata = public.get(f'https://boards-api.greenhouse.io/v1/boards/{parts[0]}/jobs/{parts[2]}?questions=true', timeout=(5,15), allow_redirects=False)
                                    payload = metadata.json() if metadata.status_code == 200 else {}
                                    if str(payload.get('id')) == parts[2]:
                                        observed = merge_greenhouse_schema(observed, payload)
                            except (requests.RequestException, ValueError, KeyError, TypeError):
                                pass  # Missing API metadata does not certify unknown controls.
                    observed.update(status=inspected_response.status if inspected_response else None, eligibility=parse_eligibility(page.content()), method="automatic_existing_inspector")
                    observed['blocked_public_resources'] = blocked_reads
                    return observed
                adapters: dict[str, Any] = APPLIERS
                from core.filter import detect_ats

                platform = PLATFORMS.get(origin.hostname) if mode == "submit" else detect_ats(job.apply_url)
                if platform not in adapters:
                    raise ValueError("No existing adapter supports this employer form")
                applier = adapters[platform](page)
                uploaded = False
                upload = applier._safe_upload

                def record_upload(*args, **kwargs):
                    nonlocal uploaded
                    uploaded = upload(*args, **kwargs)
                    return uploaded

                def consent_boundary():
                    nonlocal click_authorized
                    if applier._confirmed_outcome().success:
                        raise ValueError("Confirmation existed before this submission; reconcile manually")
                    if not uploaded:
                        raise ValueError("The exact approved resume was not attached")
                    attachment = page.evaluate("""async expected => {
                      for (const input of document.querySelectorAll('input[type=file]')) {
                        if (!expected.names.includes(input.name)) continue;
                        for (const file of input.files) {
                          const digest = [...new Uint8Array(await crypto.subtle.digest('SHA-256', await file.arrayBuffer()))].map(b=>b.toString(16).padStart(2,'0')).join('');
                          if (digest === expected.sha256 && file.name === expected.name) return true;
                        }
                      } return false;
                    }""", {"names": [f["name"] for f in packet["fields"] if f.get("type") == "input_file" and (f.get("source") == "registered_attachment" or "resume" in f.get("name", "").lower())], "sha256": packet["attachment_sha256"], "name": pdf.name})
                    if attachment is not True:
                        raise ValueError("Browser resume attachment does not match the approved PDF")
                    before_submit()
                    click_authorized = True

                applier._safe_upload = record_upload
                applier.before_submit = consent_boundary
                applier.stop_requested = stopped
                def approved_answers():
                    from core.application_preparation import apply_reviewed_answers

                    apply_reviewed_answers(page, packet)
                applier.before_validation = approved_answers
                # Prepared answers are scoped to this application, never inferred.
                profile = config.profile.model_copy(deep=True)
                profile.screening_answers = {}
                scored = ScoredJob(id="controlled", raw=job, score=0, pass_filter=True, skip_reason=None)
                if mode == "prepare":
                    import time
                    from dataclasses import asdict

                    result = applier.prepare(scored, pdf, "", profile)
                    observed = inspect_preparation(page)
                    attachment = page.evaluate("""async () => { const out=[];for(const e of document.querySelectorAll('input[type=file]'))for(const f of e.files){out.push([...new Uint8Array(await crypto.subtle.digest('SHA-256',await f.arrayBuffer()))].map(b=>b.toString(16).padStart(2,'0')).join(''));}return out;}""")
                    report = {"result": asdict(result), "inspection": observed, "attachment_verified": uploaded and packet["attachment_sha256"] in attachment, "submission_performed": False}
                    if on_prepared:
                        on_prepared(report)
                        until = time.monotonic() + 600
                        while not page.is_closed() and not stopped() and time.monotonic() < until:
                            page.wait_for_timeout(500)
                    return report
                return applier.apply(scored, pdf, "", profile)
            finally:
                browser.close()
    return perform


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True)
    from config.settings import get_data_dir

    parser.add_argument("--profile", type=Path, default=get_data_dir())
    parser.add_argument("--approve-submit", help="Exact current packet SHA256; explicitly authorizes one submission")
    parser.add_argument("--policy-url")
    parser.add_argument("--policy-permits-automation", action="store_true")
    args = parser.parse_args()
    os.environ["AUTOAPPLY_DATA_DIR"] = str(args.profile.resolve())
    from config.settings import load_config
    from core.controlled_submission import authorize, checked_packet, execute, packet_digest
    from db.database import Database

    packet = checked_packet(args.profile, args.id)
    if not args.approve_submit:
        print(json.dumps({"id": args.id, "job": packet["job"]["title"], "company": packet["job"]["company"], "packet_digest": packet_digest(packet), "submission_performed": False}))
        return
    db = Database(args.profile / "autoapply.db")
    token = authorize(args.profile, db, args.id, args.approve_submit, policy_url=args.policy_url or "", policy_permits=args.policy_permits_automation)
    print(json.dumps(execute(args.profile, db, args.id, token, hosted_performer(load_config()))))


if __name__ == "__main__":
    main()
