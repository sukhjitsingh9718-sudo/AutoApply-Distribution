"""Existing form inspection, verified profile mapping and reviewed-answer filling."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from urllib.parse import urlsplit

from core.filter import detect_ats


def public_metadata_read(request):
    """Allow only the two anonymous Ashby queries observed loading public forms.

    No challenge requests, applicant variables, mutations or uploads qualify.
    """
    parsed = urlsplit(request.url)
    if parsed.scheme != 'https' or parsed.hostname != 'jobs.ashbyhq.com' or parsed.path != '/api/non-user-graphql' or parsed.username or parsed.password or parsed.port not in (None, 443) or request.method != 'POST':
        return False
    try:
        payload = request.post_data_json
        operation = payload['operationName']
        query = payload['query']
        variables = payload['variables']
        allowed = {'ApiJobPosting', 'ApiOrganizationFromHostedJobsPageName'}
        return bool(operation in allowed and re.match(r'^\s*query\s+' + operation + r'\b', query) and not re.search(r'\bmutation\b', query) and isinstance(variables, dict) and variables and set(variables) <= {'organizationHostedJobsPageName', 'jobPostingId', 'jobPostingIdOrSlug', 'searchContext'} and all((k == 'searchContext' and v is None) or (k != 'searchContext' and isinstance(v, str) and re.fullmatch(r'[\w-]{1,128}', v)) for k, v in variables.items()))
    except (KeyError, ValueError, TypeError):
        return False


def public_employer_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("Use a public HTTPS employer address")
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Nonpublic employer destination blocked")
    return parsed


def applicant_authored(page):
    text = page.locator("body").inner_text(timeout=5000)
    return bool(re.search(r"only (?:my|your) own words|(?:AI|generated content).{0,100}(?:disqualif|prohibit)|(?:do not use|not permitted).{0,80}(?:AI|artificial intelligence)", " ".join(text.split()), re.I))


def field_identity(field):
    return (re.sub(r"[\s*✱✳✻⁎]+", " ", field.get("label", "").lower()).strip(), field.get("type"), json.dumps(field.get("options", []), sort_keys=True), bool(field.get("required")))


def map_observed_fields(fields, profile, previous):
    """Reuse existing verified profile and explicitly reviewed exact answers."""
    aliases = {"first_name": r"(?:first|given) name", "last_name": r"(?:last|family|sur) ?name", "full_name": r"(?:full |legal )?name", "email": r"e.?mail(?: address)?", "phone_full": r"(?:phone|telephone|mobile)(?: number)?", "city": r"(?:current )?city", "state": r"state|province", "country": r"(?:current )?country(?: of residence)?", "location": r"(?:current )?location", "linkedin_url": r"linkedin(?: profile| url)?", "portfolio_url": r"(?:portfolio|website)(?: url)?"}
    result = []
    for observed in fields:
        field = dict(observed, answer="", source="manual_answer_required")
        old = next((f for f in previous if f.get("name") == field["name"] and field_identity(f) == field_identity(field)), None)
        if old and old.get("source") == "user_review":
            field.update(answer=old.get("answer", ""), source="user_review")
        elif field["type"] == "input_file":
            field["source"] = "registered_attachment" if re.search(r"resume|cv\b", field["name"] + " " + field["label"], re.I) else "manual_attachment_required"
        elif not re.search(r"consent|agree|declar|certify|gender|ethnic|race\b|disabil|veteran|own words", field["label"], re.I):
            label = field_identity(field)[0].removeprefix("your ")
            value, evidence = "", ""
            for attr, pattern in aliases.items():
                if re.fullmatch(pattern, label):
                    value, evidence = getattr(profile, attr, ""), "profile." + attr
                    break
            if not value:
                value = next((v for k, v in profile.screening_answers.items() if field_identity({"label": k})[0] == label), "")
                evidence = "Explicit configured screening answer"
            if not value:
                known = {
                    'current_employment_status': r'current company|current employment status',
                    'notice_period': r'(?:what is )?(?:your )?notice period\??',
                    'gitlab_previous_employment_or_consulting': r'have you previously worked at or consulted for gitlab\??',
                    'employment_restrictions': r'are you subject to any employment agreements and/or post-employment restrictions with your current employer or a past employer\??',
                    'currently_based_in_bangalore': r'are you currently based in bangalore\??',
                }
                if profile.country.casefold() == 'india':
                    known['india_visa_sponsorship'] = r'will you now or in the future require sponsorship for a visa to remain in your current location\??'
                for key, pattern in known.items():
                    if re.fullmatch(pattern, label):
                        stored = profile.screening_answers.get(key, '')
                        # A company name cannot be invented from an employed status.
                        if label == 'current company' and not re.search(r'not.*employed|unemployed', str(stored), re.I):
                            continue
                        value, evidence = stored, 'profile.screening_answers.' + key
                        break
                if re.fullmatch(r'what is your current country of residence\??', label):
                    value, evidence = profile.country, 'profile.country'
            if value:
                options = field.get("options", [])
                matched = [str(o["value"]) for o in options if str(value).casefold() in {str(o["label"]).casefold(), str(o["value"]).casefold()}]
                answer = matched[0] if len(matched) == 1 else str(value) if not options else ""
                if answer:
                    field.update(answer=answer, source="verified_profile", evidence=[evidence])
        result.append(field)
    return result


def apply_reviewed_answers(page, packet):
    """Extend the existing hosted performer's callback; adapters fill contacts/files."""
    current = inspect_preparation(page)
    if any(current.get(flag) for flag in ("applicant_authored", "challenge_active", "login_required", "expired")):
        raise ValueError("Employer restrictions require individual manual handling")
    if current.get("duplicate_field_names"):
        raise ValueError("Employer reused field identifiers; verify this form manually")
    intended = {f["name"]: f for f in packet.get("fields", [])}
    for field in current["fields"]:
        old = intended.get(field["name"])
        if not old or field_identity(old) != field_identity(field) or old.get("answer_review_required"):
            continue
        answer = str(old.get("answer", ""))
        if not answer or field["type"] == "input_file" or not answer_within_limits(field, answer):
            continue
        control = page.locator(field["selector"])
        if field["type"] in {"select", "multi_select"}:
            control.select_option(value=json.loads(answer) if field["type"] == "multi_select" else answer)
        elif field["type"] == "radio_group":
            for selector in field["selectors"]:
                if page.locator(selector).get_attribute("value") == answer:
                    page.locator(selector).check()
                    break
        elif field["type"] == "checkbox" and old.get("source") == "user_review":
            control.set_checked(answer.lower() in {"yes", "true", "on", "1"})
        elif field["type"] in {"input_text", "textarea"}:
            control.fill(answer)


def answer_within_limits(field, answer):
    """Never truncate a qualification, declaration or option to make it fit."""
    if not isinstance(answer, str) or not answer.strip():
        return False
    maximum, minimum = field.get('max_length'), field.get('min_length')
    if isinstance(maximum, int) and maximum >= 0 and len(answer) > maximum:
        return False
    if isinstance(minimum, int) and minimum > 0 and len(answer) < minimum:
        return False
    if isinstance(field.get('word_limit'), int) and len(answer.split()) > field['word_limit']:
        return False
    if field.get('type') in {'select', 'combobox', 'radio_group', 'multi_value_single_select'}:
        return answer in {str(o.get('value')) for o in field.get('options', [])}
    if field.get("input_type") == "number":
        from decimal import Decimal, InvalidOperation

        if not re.fullmatch(r"-?\d+(?:\.\d+)?", answer) or len(answer) > 40:
            return False
        try:
            value = Decimal(answer)
            minimum = Decimal(field["min_value"]) if field.get("min_value") else None
            maximum = Decimal(field["max_value"]) if field.get("max_value") else None
            if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
                return False
            if field.get("step") != "any":
                step = Decimal(field.get("step") or "1")
                if step <= 0 or (value - (minimum or 0)) % step:
                    return False
        except (InvalidOperation, TypeError):
            return False
    return True


def draft_screening_answers(fields, profile, *, model="qwen3:8b", timeout=20, description=""):
    """Genuine upstream gap: local selection of complete verified source facts.

    No new prose or qualifications. Every draft needs explicit answer review.
    Existing adapters continue to own browser filling and attachment handling.
    """
    from core.experience_library import build_library
    from core.ollama import rank_facts

    verified = [f.model_dump() for f in profile.master_facts if f.verified]
    bullets = build_library(verified)['bullets'] if verified else []
    attempts = 0
    for field in fields:
        label = field["label"]
        if field.get("answer") or field["type"] not in {"input_text", "textarea"} or not re.search(r"experience|project|technical|responsibil|achievement|problem.{0,35}solved", label, re.I) or re.search(r"why|salary|years|consent|agree|own words|authoriz|sponsor|gender|disabil|ethnic", label, re.I):
            continue
        words = set(re.findall(r"[a-z]{3,}", label.lower())) - {"describe", "experience", "your", "please", "with", "have", "what"}
        if description:
            words |= set(re.findall(r'[a-z]{4,}', description[:3000].lower()))
        candidates = [{"id": f.id, "text": f.text} for f in profile.master_facts if f.verified and f.section in {'experience','project'} and len(f.text) < 1000]
        candidates += [{'id': b['id'], 'text': b['text'], 'source_id': b['source_id']} for b in bullets if not b['header'] and b['section'] in {'experience','project'} and len(b['text']) < 1000]
        candidates.sort(key=lambda f: -len(words & set(re.findall(r'[a-z]{3,}', f['text'].lower()))))
        distinct = {f['text']: f for f in reversed(candidates)}
        facts = [f for f in candidates if distinct.get(f['text']) is f and len(words & set(re.findall(r"[a-z]{3,}", f['text'].lower()))) >= 2][:2]
        retrieved = field.get('retrieved_facts')
        if retrieved:
            # Retrieval is not authority: require byte-identical verified facts.
            allowed = {f['id']: f['text'] for f in candidates}
            facts = [f for f in retrieved if allowed.get(f.get('id')) == f.get('text')][:2]
        if not facts or attempts >= 3:
            continue
        attempts += 1
        field["suggested_facts"] = facts
        try:
            ids, _ = rank_facts(facts, label, model, min(timeout, 20), compact=True)
            chosen = [next(f for f in facts if f["id"] == key) for key in ids]
            field.update(answer="\n".join(f["text"] for f in chosen), source="local_ollama_verified_selection", evidence=chosen, answer_review_required=True)
        except (RuntimeError, OSError):
            field.update(answer='\n'.join(f['text'] for f in facts), source='deterministic_verified_selection', evidence=facts, answer_review_required=True, answer_note='Local model unavailable; complete verified source bullets selected deterministically for your review')
        except ValueError:
            field["answer_note"] = "Local model unavailable or bounded request failed; review the verified facts and write your answer"
        if field.get('answer') and not answer_within_limits(field, field['answer']):
            field.update(answer='', answer_note='Verified evidence does not fit employer length limits; write a concise supported answer', answer_readiness='manual')
        elif field.get('answer'):
            field.update(answer_method=field['source'], answer_readiness='review', factual_validation='verbatim_verified_sources')


def preparation_digest(packet):
    return hashlib.sha256(json.dumps([packet.get("fields", []), packet.get("eligibility"), packet.get("attachment_sha256")], sort_keys=True).encode()).hexdigest()


def inspect_packet(root, config, key, *, performer=None):
    """Bridge an existing packet to the existing public inspector/hosted browser."""
    import copy
    from dataclasses import replace
    from datetime import datetime, timezone

    from bot.search.base import RawJob
    from core.daily_operations import stopped
    from core.operations import LOCK, attachment_valid, blockers, read_queue, save_queue
    from scripts.submit_approved import hosted_performer

    if stopped():
        raise ValueError("Local work is stopped or paused")
    with LOCK:
        packet = copy.deepcopy(next(j for j in read_queue(root)["jobs"] if j["id"] == key))
    before = preparation_digest(packet)
    job = RawJob(**packet["job"])
    url = packet.get("original_employer_url") or packet.get("public_form_inspection", {}).get("url") or job.apply_url
    job = replace(job, apply_url=url)
    observed = (performer or hosted_performer(config, mode="inspect"))(job, None, packet, lambda: (_ for _ in ()).throw(ValueError("Inspection cannot submit")))
    fields = map_observed_fields(observed.get("fields", []) if observed.get("application_form") else packet.get("fields", []), config.profile, packet.get("fields", []))
    from pathlib import Path

    from core.knowledge_base import ApplicationKnowledge
    from db.database import Database

    bank = ApplicationKnowledge(Database(Path(root) / 'autoapply.db'))
    bank.collect(job, observed)
    # PHASE25M_PERSONAL_SCREENING_GATE
    from core.professional_employer_policy import EmployerPolicyRegistry

    personal_screening = Path(root).resolve() == (
        Path.home() / ".autoapply/profiles/personal"
    ).resolve()

    reviewed_policy = "unknown"

    if personal_screening:
        policy_registry = EmployerPolicyRegistry(root)
        reviewed_policy = policy_registry.resolve(job.apply_url, observed)

        if policy_registry.explicit_restriction(observed):
            observed["applicant_authored"] = True

    bank.route(fields, config.profile, authored=bool(observed.get('applicant_authored')),
               allow_reuse=reviewed_policy == "reviewed_no_restriction")
    # PHASE25J_PROFESSIONAL_SCREENING
    # Prepare review-only drafts without changing mapped answers.
    if (
        Path(root).resolve()
        == (
            Path.home()
            / ".autoapply/profiles/personal"
        ).resolve()
        and not observed.get("applicant_authored")
    ):
        try:
            # PHASE25M_EMPLOYER_POLICY_REGISTRY
            from core.professional_screening_adapter import ProfessionalScreeningAdapter

            professional_adapter = (
                ProfessionalScreeningAdapter(root)
            )

            professional_result = professional_adapter.prepare(
                fields,
                employer_policy=reviewed_policy,
                applicant_authored=bool(
                    observed.get("applicant_authored")
                ),
                limit=3
            )

            fields[:] = professional_result["fields"]

        except Exception:
            # Screening must not break existing preparation.
            # Leave original fields unchanged.
            pass
    with bank.db._connect() as conn:
        semantic_enabled = conn.execute('SELECT semantic FROM answer_policy WHERE id=1').fetchone()[0]
    if semantic_enabled and not observed.get('applicant_authored') and reviewed_policy == 'reviewed_no_restriction':
        try:
            bank.semantic_suggestions(fields, config.profile, Path(root) / 'cache/question-embeddings')
            bank.retrieve_facts(fields, config.profile, Path(root) / 'cache/question-embeddings')
        except (ValueError, RuntimeError, OSError):
            pass  # deterministic mapping and explicit missing-information survive offline
    if stopped():
        raise ValueError("Stopped before saving inspection")
    with LOCK:
        queue = read_queue(root)
        current = next(p for p in queue["jobs"] if p["id"] == key)
        if preparation_digest(current) != before:
            raise ValueError("Packet changed during inspection; retry preserves your edits")
        current.update(fields=fields, automatic_inspection=observed, form_verified=bool(observed.get("complete")))
        if observed.get("expired") or observed.get("status") in {404, 410}:
            current["live_status"] = "closed"
        elif observed.get("status") == 200 and observed.get("application_form"):
            current.update(live_status="active_public_feed", checked_at=datetime.now(timezone.utc).isoformat())
        eligibility = observed.get("eligibility", {})
        if eligibility.get("status") == "unknown" and not eligibility.get("snippets") and observed.get("complete"):
            from core.controlled_submission import PLATFORMS
            from core.discovery_policy import assess_job
            from urllib.parse import urlsplit

            if PLATFORMS.get(urlsplit(job.apply_url).hostname) == job.platform:
                listing_status = assess_job(job, config)["eligibility_status"]
                if listing_status in {"india", "worldwide"}:
                    eligibility = {
                        "status": listing_status,
                        "reason": "Remote and country eligibility confirmed by the direct employer posting",
                    }
        if eligibility.get("status") in {"india", "worldwide", "restricted"}:
            if current.get("eligibility", {}).get("status") == "restricted" and eligibility["status"] != "restricted":
                eligibility = {"status": "unknown", "reason": "Conflicting old restriction and new positive evidence"}
            current["eligibility"] = {**eligibility, "source": observed.get("url"), "method": "automatic_employer_inspection"}
        if current["form_verified"]:
            current["blocking_reasons"] = [r for r in current.get("blocking_reasons", []) if r not in {"Employer form and current eligibility require manual verification", "Required application fields and final employer URL need manual verification", "Employer form fields are unverified; open the public listing manually"}]
        if preparation_digest(current) != before:
            current["application_approved"] = False
        if not attachment_valid(root, current):
            current["cv_approved"] = current["application_approved"] = False
        current["preparation_state"] = "review_required" if blockers(root, current) else "ready_for_application_review"
        current["preparation_note"] = observed.get("reason") or "Review the prepared CV and screening answers"
        current["preparation_started"] = 0
        save_queue(root, queue)
        return observed


def inspect_preparation(page) -> dict:
    """Describe visible form requirements without collecting entered values."""
    data = page.evaluate(r"""() => {
      const visible=e=>!!(e.offsetWidth||e.offsetHeight||e.getClientRects().length);
      const fields=[];let index=0;
      const uploadForms=[...new Set([...document.querySelectorAll('input[type=file]')].filter(e=>
        /resume|cv\b/i.test(e.name+' '+e.id+' '+[...(e.labels||[])].map(l=>l.innerText).join(' '))).map(e=>e.form).filter(Boolean))];
      const scope=uploadForms.length===1?uploadForms[0]:document;
      const controls=scope===document?[...document.querySelectorAll('input,select,textarea,[role="combobox"]')]:
        [...new Set([...scope.elements,...scope.querySelectorAll('[role="combobox"]')])].filter(e=>e.matches('input,select,textarea,[role="combobox"]'));
      for(const e of controls){
        if(e.disabled||e.getAttribute('aria-hidden')==='true'||['hidden','submit','button','reset','search'].includes(e.type)||(!visible(e)&&e.type!=='file'))continue;
        if(!e.name&&!e.id&&e.tabIndex===-1&&!e.labels?.length&&!e.getAttribute('aria-label'))continue;
        const key='autoapply-'+index++;e.setAttribute('data-autoapply-field',key);
        const legend=e.closest('fieldset')?.querySelector('legend')?.innerText;
        const lever=e.closest('.application-question')?.querySelector('.application-label')?.innerText;
        const ariaText=name=>(e.getAttribute(name)||'').split(/\s+/).map(id=>document.getElementById(id)?.innerText||'').join(' ').trim();
        const linked=ariaText('aria-labelledby');
        const accessible=(e.type==='radio'&&(legend||lever)?legend||lever:'')||[...(e.labels||[])].map(l=>l.innerText).join(' ')||e.getAttribute('aria-label')||linked||lever||legend;
        const label=(accessible||e.name||e.id||'').trim();
        const kind=e.getAttribute('role')==='combobox'?'combobox':e.tagName==='SELECT'?(e.multiple?'multi_select':'select'):e.tagName==='TEXTAREA'?'textarea':e.type==='file'?'input_file':e.type==='radio'?'radio_group':e.type==='checkbox'?'checkbox':'input_text';
        const name=e.name||e.id||key, selector='[data-autoapply-field="'+key+'"]';
        const option={label:[...(e.labels||[])].map(l=>l.innerText).join(' ').trim()||e.getAttribute('aria-label')||linked||e.value,value:e.value};
        const prior=kind==='radio_group'?fields.find(f=>f.name===name&&f.type===kind):null;
        const required=!!(e.required||e.getAttribute('aria-required')==='true'||/[✱✳✻⁎]|\*\s*$/.test(label));
        if(prior){prior.options.push(option);prior.selectors.push(selector);prior.required ||= required;continue;}
        const field={max_length:e.maxLength>=0?e.maxLength:null,min_length:e.minLength>0?e.minLength:null,word_limit:(label.match(/(?:maximum|max|up to)\s*(\d+)\s*words/i)||[])[1]?Number(label.match(/(?:maximum|max|up to)\s*(\d+)\s*words/i)[1]):null,name,type:kind,input_type:e.type||null,required,label:label.slice(0,2000),label_verified:!!accessible,selector,selectors:[selector],options:e.tagName==='SELECT'?[...e.options].filter(o=>o.value&&!o.disabled&&!o.closest('optgroup[disabled]')).map(o=>({label:o.text,value:o.value})):kind==='radio_group'?[option]:[]};
        const description=ariaText('aria-describedby');
        if(description) field.description=description.slice(0,2000);
        if(e.type==='number') Object.assign(field,{min_value:e.min,max_value:e.max,step:e.step});
        fields.push(field);
      }
      return {title:document.title,fields,
        final_submit:[...scope.querySelectorAll('button,input[type=submit]')].some(e=>visible(e)&&/^(submit(?: application)?|send application|apply)$/i.test((e.innerText||e.value||'').trim())),
        application_form:fields.some(f=>f.type==='input_file'&&/resume|cv\b/i.test(f.name+' '+f.label))||(fields.some(f=>/email/i.test(f.name+' '+f.label))&&[...scope.querySelectorAll('button,input[type=submit]')].some(e=>visible(e)&&/submit application|send application|apply now/i.test(e.innerText||e.value||''))),
        expired:/job (is )?no longer available|position (is |has been )?closed|no longer accepting applications/i.test(document.body.innerText),
        captcha:!!document.querySelector('iframe[src*="captcha"],iframe[src*="challenge"],.g-recaptcha,.h-captcha,#captcha')||/verify you are human|checking your browser/i.test(document.body.innerText),
        challenge_active:[...document.querySelectorAll('#captcha,iframe[src*="bframe"],iframe[src*="challenge"]')].some(visible)||/verify you are human|checking your browser/i.test(document.body.innerText),
        has_next:[...scope.querySelectorAll('button')].some(e=>visible(e)&&/^(next|continue)$/i.test(e.innerText.trim())),
        login_required:!!document.querySelector('input[type="password"]')};
    }""")
    if not isinstance(data, dict):
        raise ValueError('Unable to inspect application form')
    data['platform'] = detect_ats(page.url)
    data['url'] = page.url
    data['submission_performed'] = False
    data['applicant_authored'] = applicant_authored(page)
    return finalize_inspection(data)


def finalize_inspection(data: dict) -> dict:
    """Re-evaluate metadata after a documented public schema supplies options."""
    reasons = [message for flag, message in [("expired", "Vacancy closed"), ("challenge_active", "CAPTCHA requires manual handling"), ("login_required", "Employer login required"), ("has_next", "Additional pages require manual continuation"), ("applicant_authored", "Employer requires applicant-authored content")] if data.get(flag)]
    data['submission_requirements'] = ['Employer CAPTCHA must be completed manually before submission'] if data.get('captcha') else []
    if not data.get("application_form"):
        reasons.append("Application form not exposed on this page")
    elif data.get("final_submit") is False:
        reasons.append("Final application step not exposed; continue manually")
    if data.get("fields") and all(f.get("type") == "input_file" for f in data["fields"]):
        reasons.append("Only upload controls exposed; applicant form needs manual continuation")
    if any(not f.get("label") or f.get("label_verified") is False or (f.get("type") == "combobox" and not f.get('options')) for f in data.get("fields", [])):
        reasons.append("Custom or unlabelled controls require manual handling")
    data["complete"] = bool(data.get("fields")) and not reasons
    data["reason"] = "; ".join(reasons)
    data['review_required'] = True

    # PHASE28I_REQUIRED_CONTROL_READINESS
    fields = data.get("fields", [])
    from collections import Counter

    duplicates = sorted(name for name, count in Counter(f.get("name") for f in fields).items() if name and count > 1)
    data["duplicate_field_names"] = duplicates
    if duplicates:
        data["complete"] = False
        data["reason"] = "; ".join(filter(None, (data["reason"], "Employer reused field identifiers; verify manually")))

    optional_unresolved = []
    required_unresolved = []

    for field in fields:
        unresolved = (
            not field.get("label")
            or field.get("label_verified") is not True
            or (
                field.get("type") == "combobox"
                and not field.get("options")
            )
        )

        if not unresolved:
            continue

        entry = {
            "name": field.get("name"),
            "label": field.get("label"),
            "type": field.get("type"),
        }

        if (
            field.get("required") is False
            and field.get("label_verified") is True
            and field.get("label")
        ):
            optional_unresolved.append(entry)
        else:
            required_unresolved.append(entry)

    hard_blockers = any(
        data.get(flag)
        for flag in (
            "expired",
            "captcha",
            "challenge_active",
            "login_required",
            "has_next",
            "applicant_authored",
        )
    )

    data["optional_unresolved_controls"] = optional_unresolved
    data["required_unresolved_controls"] = required_unresolved

    data["required_control_metadata_ready"] = bool(
        fields
        and any(f.get("required") is True for f in fields)
        and data.get("application_form") is True
        and data.get("final_submit") is True
        and not hard_blockers
        and not duplicates
        and not required_unresolved
    )

    # Metadata readiness is not form verification or submission consent.
    data["browser_selection_verified"] = False
    data["submission_authorized"] = False

    return data


def merge_greenhouse_schema(observed, payload):
    """Match documented schema to observed controls conservatively."""
    # PHASE28G_CONSERVATIVE_SCHEMA_MATCH
    import re
    from collections import Counter, defaultdict

    def normalized_label(value):
        text = str(value or "").strip().casefold()
        text = re.sub(r"[\s*]+$", "", text)
        return re.sub(r"\s+", " ", text)

    by_name = defaultdict(list)
    by_label = defaultdict(list)

    for question in (
        (payload.get("questions") or [])
        + (payload.get("location_questions") or [])
        + (payload.get("compliance") or [])
    ):
        for schema in question.get("fields", []):
            if schema.get("type") == "input_hidden":
                continue

            entry = (question, schema)

            if schema.get("name"):
                by_name[schema["name"]].append(entry)

            label = normalized_label(question.get("label"))

            if label:
                by_label[label].append(entry)

    fields = observed.get("fields", [])

    label_counts = Counter(
        normalized_label(field.get("label"))
        for field in fields
    )

    diagnostics = []

    for field in fields:
        name = field.get("name")
        label = normalized_label(field.get("label"))
        matches = by_name.get(name, [])

        method = "exact_name"

        if (
            not matches
            and field.get("label_verified") is True
            and field.get("type") == "combobox"
            and label
            and label_counts[label] == 1
        ):
            matches = by_label.get(label, [])
            method = "unique_verified_label"

        if len(matches) != 1:
            diagnostics.append({
                "name": name,
                "status": "AMBIGUOUS_OR_UNMATCHED",
            })
            continue

        question, schema = matches[0]

        if method == "unique_verified_label":
            if not schema.get("values"):
                continue

        schema_label = normalized_label(question.get("label"))

        if (
            field.get("label_verified") is True
            and label
            and schema_label
            and label != schema_label
        ):
            diagnostics.append({
                "name": name,
                "status": "LABEL_CONFLICT",
            })
            continue

        values = schema.get("values") or []

        options = [
            {
                "label": str(value["label"]),
                "value": str(value["value"]),
            }
            for value in values
            if isinstance(value, dict)
            and "label" in value
            and "value" in value
        ]

        field.update(
            label=question["label"],
            label_verified=True,
            required=bool(
                field.get("required")
                or question.get("required")
            ),
            group=question["label"],
            schema_match_method=method,
        )

        if options and len(options) == len(values):
            if len({option["value"] for option in options}) == len(options):
                field["options"] = options
                field["options_source"] = (
                    "employer_public_question_api"
                )

        diagnostics.append({
            "name": name,
            "status": "MATCHED",
            "method": method,
            "options": len(field.get("options") or []),
        })

    finalize_inspection(observed)

    if any(
        field.get("type") == "combobox"
        for field in fields
    ):
        observed["submission_requirements"].append(
            "Custom dropdowns require supported browser selection "
            "or manual completion"
        )

    observed["schema_matching_diagnostics"] = diagnostics

    observed["unresolved_comboboxes"] = [
        {
            "name": field.get("name"),
            "label": field.get("label"),
            "required": bool(field.get("required")),
        }
        for field in fields
        if field.get("type") == "combobox"
        and not field.get("options")
    ]

    observed["employer_location"] = (
        payload.get("location") or {}
    ).get("name")

    return observed


def collect_public_questions(job):
    """Documented Greenhouse public GET schema; never a form-readiness claim."""
    import requests

    origin = public_employer_url(job.apply_url)
    parts = origin.path.strip('/').split('/')
    if origin.hostname not in {'boards.greenhouse.io', 'job-boards.greenhouse.io'} or len(parts) != 3 or parts[1] != 'jobs' or not re.fullmatch(r'[\w-]+', parts[0]) or not parts[2].isdigit():
        return None
    with requests.Session() as session:
        session.trust_env = False
        response = session.get(f'https://boards-api.greenhouse.io/v1/boards/{parts[0]}/jobs/{parts[2]}?questions=true', timeout=(4, 12), allow_redirects=False)
        response.raise_for_status()
        payload = response.json()
    if not isinstance(payload, dict) or str(payload.get('id')) != parts[2]:
        raise ValueError('Employer schema identity changed')
    fields = []
    for question in (payload.get('questions') or []) + (payload.get('location_questions') or []) + (payload.get('compliance') or []):
        for field in question.get('fields', []):
            if field.get('type') == 'input_hidden':
                continue
            fields.append({'name': field['name'], 'label': question['label'], 'type': field.get('type', 'input_text'), 'required': bool(question.get('required')), 'options': [{'label': v['label'], 'value': str(v['value'])} for v in field.get('values', [])], 'max_length': field.get('max_length'), 'label_verified': True})
    text = ' '.join([job.description, payload.get('content', ''), *(f['label'] for f in fields)])
    authored = bool(re.search(r'only (?:my|your) own words|(?:AI|generated content).{0,100}(?:disqualif|prohibit)|(?:do not use|not permitted).{0,80}(?:AI|artificial intelligence)', text, re.I))
    return {'fields': fields, 'url': job.apply_url, 'applicant_authored': authored, 'status': response.status_code, 'complete': False, 'reason': 'Public question schema collected; browser form completion not certified', 'method': 'documented_public_question_api', 'submission_performed': False}


REQUIRED_CONTROLS_SCRIPT = '''() => [...document.querySelectorAll('input, select, textarea')]
      .filter(el => !el.disabled && el.type !== 'hidden' &&
        (el.required || el.getAttribute('aria-required') === 'true') &&
        (el.offsetWidth || el.offsetHeight || el.getClientRects().length || el.type === 'file') &&
        ((el.validity && !el.validity.valid) ||
         (!el.value && !['checkbox','radio'].includes(el.type)) ||
         (el.type === 'checkbox' && !el.checked)))
      .map(el => ([...(el.labels || [])].map(l => l.innerText).join(' ') || el.getAttribute('aria-label') || el.name || el.id || 'Required question').trim().slice(0, 160))'''


def unresolved_required(page) -> list[str]:
    """Return labels of invalid required controls; never guess screening answers."""
    fields = page.evaluate(REQUIRED_CONTROLS_SCRIPT)
    if not isinstance(fields, list):
        raise ValueError('Unable to validate required questions')
    result = fields
    # Browser frame APIs permit inspecting employer-embedded forms. Never interact
    # with challenge frames or collect field values.
    frames = getattr(page, 'frames', None)
    if isinstance(frames, list):
        for frame in frames:
            if frame is getattr(page, 'main_frame', None):
                continue
            if any(word in frame.url.lower() for word in ('captcha', 'challenge')):
                result.append('Authentication challenge requires manual review')
                continue
            extra = frame.evaluate(REQUIRED_CONTROLS_SCRIPT)
            if not isinstance(extra, list):
                raise ValueError('Unable to validate embedded form')
            result.extend(extra)
    return result
