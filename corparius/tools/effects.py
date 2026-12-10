"""The business toolbox. Each tool carries a mock `effect` for the MVP; swap the
effect for a real integration (Stripe, Lemlist, GitHub, Meta Ads, ...) to go
live. Tools flagged `hitl` never execute until a human approves them.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .. import (
    company as company_mod,
)
from .. import (
    documents,
    housestyle,
    inbox,
    sitegen,
)
from ..config import cfg
from ..kernel import i18n, paths, text
from ..kernel.records import ToolResult
from ..providers import (
    deploy,
    enrich,
    integrations,
    leadsource,
    mailbox,
    signals,
    sitecheck,
)
from ..sitegen import companions as sitegen_companions
from ..sitegen import critique
from ..sitegen import head as sitegen_head
from .spec import ROLE_TOOL, executable_fields, unrunnable_reason

log = logging.getLogger("corparius.tools")


def _name(ctx) -> str:
    return ctx.company.get("name", "the company")


def _ok(text: str) -> ToolResult:
    return ToolResult(ok=True, output=text)


def _fail(text: str) -> ToolResult:
    return ToolResult(ok=False, output=text)


def _channel(ctx) -> str:
    """The company's first configured channel. icp.channels was written by the
    example and the wizard but read by nobody, so every post claimed LinkedIn
    whatever the config said."""
    channels = (ctx.company.get("icp", {}) or {}).get("channels") or []
    return str(channels[0]) if channels else "linkedin"


def _social_post(ctx) -> str:
    """Reads the validated draft (same shape whatever model wrote it) instead of
    slicing raw text. ctx.structured is set by the executor for schema tools."""
    r = getattr(ctx, "structured", None)
    data = r.data if r else {}
    headline = data.get("headline", "").strip() or "post"
    tags = " ".join(f"#{h.lstrip('#')}" for h in data.get("hashtags", [])[:3])
    note = " (structure recovered)" if r and r.fell_back else ""
    tail = f" {tags}" if tags else ""
    # Write it down. This is the tool that holds the text — schedule_post runs
    # after ctx.structured has been reset, so if the draft is not stored here it
    # is not stored at all, which is exactly what used to happen.
    store = getattr(ctx, "store", None)
    if store is not None:
        body = (data.get("body") or headline).strip()
        store.add_draft(
            ctx.company.get("slug", "company"),
            "social",
            _channel(ctx),
            body + (f"\n\n{tags}" if tags else ""),
        )
    return f"Post drafted for {_channel(ctx)}: {headline[:100]}{tail}{note}"


def _schedule_post(ctx) -> str:
    """Promote the newest draft to the publishing queue, and say how deep it is.

    `draft_social_post` writes the text — it is the tool that has it, and
    ctx.structured is reset between tools, so this one never sees it. Here the
    draft becomes something a publisher can pick up, and the depth of the queue
    is the number that tells an operator whether any of this is reaching anyone.

    Before this, the effect was `f"Post scheduled for +2h on {channel}"` and
    nothing else. Measured on one operator's day, the social agent was the
    largest line in the company's spend — 29 065 tokens — and every post it
    wrote was gone before the next tick wrote another. "Scheduled" was true of
    nothing.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "Draft queue unavailable"
    slug = ctx.company.get("slug", "company")
    # Everything waiting, not just the newest. A draft written by a backlog task
    # runs `draft_social_post` on its own, without the playbook's schedule_post
    # after it — so promoting only the last one leaves those stranded in `draft`
    # for ever, counted by nothing and published by nothing.
    pending = store.list_drafts(slug, state="draft", limit=50)
    if not pending:
        return "Nothing drafted to queue"
    for row in pending:
        store.set_draft_state(row["id"], "queued")
    waiting = store.count_drafts(slug, "queued")
    return (
        f"Queued for {_channel(ctx)}: {waiting} post(s) waiting. "
        "Nothing publishes them yet — read or export them from the console."
    )


def _remember(ctx) -> str:
    """Reads the validated draft, so what gets stored is a fact and a reason
    rather than whatever prose the model happened to produce. The store refuses
    a fact it already holds in other words, so an agent asked this every day
    does not fill the memory with paraphrases of one observation."""
    store = getattr(ctx, "store", None)
    if store is None:
        return "Memory unavailable"
    r = getattr(ctx, "structured", None)
    data = r.data if r else {}
    fact = str(data.get("fact", "")).strip()
    if not fact:
        return "Nothing worth remembering today"
    slug = ctx.company.get("slug", "company")
    kept = store.remember(
        slug,
        getattr(ctx, "role", "") or "ceo",
        fact,
        str(data.get("why", "")).strip(),
        max_rows=cfg.get_int("CORP_MEMORY_MAX", 200),
    )
    if not kept:
        return f"Already known, not stored again: {fact[:90]}"
    return f"Remembered: {fact[:110]}"


def _ask_operator(ctx) -> ToolResult:
    """A backlog task the CEO could only describe, not do. Mapped through
    ROLE_TOOL like any other, so "ask about X" is queued, parked and released by
    the machinery that already exists rather than by a second mechanism."""
    r = getattr(ctx, "structured", None)
    data = r.data if r else {}
    question = str(data.get("question", "")).strip()
    if not question:
        return _fail("Nothing to ask")
    answered = inbox.answer_to(ctx, question)
    if answered:
        return _ok(f"Operator answered: {answered[:120]}")
    ident = inbox.ask(ctx, question, str(data.get("why", "")).strip())
    if not ident:
        return _fail("Cannot reach the inbox")
    return ToolResult(ok=False, output=f"asked: {question}", pending=True, question_id=ident)


def _review_ad_budget(ctx) -> str:
    """budgets.daily_ad_spend_eur was the other write-only field: the log said
    '0 EUR/day, within cap' no matter what the operator had budgeted."""
    cap = (ctx.company.get("budgets", {}) or {}).get("daily_ad_spend_eur", 0)
    try:
        cap = int(cap)
    except (TypeError, ValueError):
        cap = 0
    if cap <= 0:
        return "Ad budget reviewed: no daily cap set, ads stay off"
    return f"Ad budget reviewed: {cap} EUR/day cap, within cap"


def _external_site(company: dict) -> str:
    """The address of a site the operator runs outside corparius, or "".

    Three kinds of site exist now and only this one is nobody's business here. `companies/<slug>/
    site/` holds pages corparius publishes for the operator; a generated page is built from
    `company.yaml`; this is a site that lives elsewhere, is deployed by something else, and is
    declared with `site.external: true` beside its URL.

    One function rather than the same two lines in five effects, for the reason `paths.owned_site`
    is one function: the question "is this site mine to touch" must have exactly one answer.
    """
    site = (company or {}).get("site") or {}
    if not isinstance(site, dict) or not site.get("external"):
        return ""
    return str(site.get("url") or "").strip()


def _build_site(ctx, draft: str) -> str:
    company = ctx.company
    slug = company.get("slug", "company")
    outside = _external_site(company)
    if outside:
        return (
            f"This company's site is {outside}, which it runs itself. Nothing was built: a page "
            "generated here would be a second site nobody asked for, and the design agent's work "
            "belongs in the one that is live."
        )
    owned = paths.owned_site(slug)
    if owned is not None:
        # Generating a competing page here is worse than doing nothing. Measured
        # on a real install: the company had six hand-built pages under
        # `companies/vigil/site/public/` and this tool rewrote a single page from
        # four config fields, every design turn, then reported "Sales site built"
        # — and it was that page the deploy published. Say what the site is, and
        # leave it alone.
        pages = sorted(p.name for p in owned.glob("*.html"))
        return (
            f"This company has its own site at {owned} ({len(pages)} page(s): "
            f"{', '.join(pages[:6])}), so the generator did not overwrite it. "
            "Edit those files to change the site; deploy_site publishes them."
        )
    out_dir = paths.site_dir(ctx.data_path, slug)
    # A mock draft is the echoed prompt, not a headline. Offline is the default
    # first run, so feeding it as the site's H1 makes the product look broken;
    # fall back to the company's own tagline instead.
    headline: str | None = draft.strip()
    if not headline or headline.startswith("[mock:"):
        headline = None
    path = sitegen.build_site(company, str(out_dir), headline=headline, store=ctx.store)
    return f"Sales site built at {path}"


def _record_site_url(slug: str, result: str) -> str:
    """Write the published address into `site.url` if that field is still empty.

    Returns a sentence for the log, or "" when there was nothing to record.

    Only from a provider's own return value, and only into an empty field. An
    operator who set their own domain has decided; overwriting it with whatever the
    last deploy happened to answer would be the console taking the last word away
    from the person running the business.
    """
    url = ""
    for part in str(result or "").split(":", 1)[1:]:
        candidate = part.strip()
        if candidate.startswith("//"):
            candidate = "https:" + candidate
        if candidate.startswith(("http://", "https://")):
            url = candidate
    if not url:
        return ""
    path = company_mod.path_for(slug)
    try:
        raw = company_mod.load(path, slug)
    except Exception:  # noqa: BLE001 - a publish must not fail over a config read
        return ""
    site = dict(raw.get("site") or {})
    if str(site.get("url") or "").strip():
        return ""
    site["url"] = url
    raw["site"] = site
    cfg_out, errors, _ = company_mod.validate(raw)
    if errors:
        return ""
    try:
        company_mod.dump(cfg_out, path)
    except OSError:
        return ""
    return (
        f"site.url was empty and is now {url}, taken from what the provider returned. "
        "The canonical link, og:url, sitemap.xml and robots.txt work from here on."
    )


def _deploy_site(ctx) -> ToolResult:
    """Returns a ToolResult, not a string: a deploy that published nothing used
    to be wrapped in _ok() and recorded in the action log as a success."""
    company = ctx.company
    slug = company.get("slug", "company")
    # Refused rather than skipped, and the distinction is the point: this tool is at the human gate
    # and a "success" that published nothing to somebody else's domain is the exact shape of report
    # this function was rewritten to stop making. A site the operator deploys themselves has a
    # pipeline of its own, and corparius pushing into it would be two things writing one address.
    outside = _external_site(company)
    if outside:
        return ToolResult(
            ok=False,
            output=(
                f"Not published: {outside} is this company's own site and it deploys it itself. "
                "The company editor has the switch, under the site section, if you want corparius "
                "to publish instead."
            ),
        )
    owned = paths.owned_site(slug)
    if owned is not None:
        out_dir = owned
    else:
        out_dir = paths.site_dir(ctx.data_path, slug)
        if not paths.site_index(ctx.data_path, slug).exists():
            sitegen.build_site(company, str(out_dir), store=ctx.store)
    # Before anything leaves: markers a human was supposed to replace, and
    # crawler files naming a different host than site.url. Measured on a real
    # install, publishing would have put `REMPLACER@TON-DOMAINE.fr` on the live
    # contact line and pointed sitemap.xml at a domain five times over. Refused
    # rather than warned: the whole point of the check is that it happens before.
    url = (company.get("site") or {}).get("url", "")
    left_over = sitecheck.placeholders(out_dir, url)
    if left_over:
        inbox.notify(
            ctx.store,
            slug,
            "design",
            "The site still carries placeholders",
            "Publishing was stopped because the site would go live with text left for "
            "a human to replace, or with robots.txt/sitemap.xml naming a different "
            "host than site.url: " + "; ".join(left_over[:8]) + ". Edit those files, "
            "then run the publish again.",
        )
        return _fail(
            f"Site not published: {len(left_over)} placeholder(s) would have gone live — "
            + "; ".join(left_over[:6])
            + ("; …" if len(left_over) > 6 else "")
        )
    res = deploy.deploy_result(str(out_dir))
    if res["ok"]:
        which = "its own site" if owned is not None else "the generated page"
        line = f"Site published ({which}): {res['provider']} -> {res['result']}"
        # The address only exists once something has published. Recorded here rather
        # than asked for: the provider just returned it.
        recorded = _record_site_url(slug, res["result"])
        if recorded:
            line += ". " + recorded
            url = url or (company_mod.load(company_mod.path_for(slug), slug).get("site") or {}).get(
                "url", ""
            )
        if owned is not None and url:
            # The crawler files and the absolute tags are generated infrastructure, and
            # they were naming a host the operator does not own. Rebuilt from the real
            # address and the pages that actually exist, then re-uploaded — a sitemap
            # that disagrees with where the site lives tells a crawler to index
            # somebody else.
            for name, content in sitegen_companions.companions_for_folder(out_dir, url).items():
                (out_dir / name).write_text(content, encoding="utf-8")
            pointed = sitegen_head.point_absolute_tags(out_dir, url)
            again = deploy.deploy_result(str(out_dir))
            line += (
                f". robots.txt, sitemap.xml and {pointed} canonical tag(s) rebuilt for {url}"
                + ("" if again["ok"] else "; the second upload failed, so they are not live yet")
            )
        # And then look, once. A provider that accepts an upload and serves
        # something else — an old cache, a 404, a build error page — used to be
        # indistinguishable from a working publish, because nothing ever fetched
        # the address. Borrowed from NanoCorp's vercel-deploy-verify: one bounded
        # wait, one check, report either way, never a loop of reloads.
        index = out_dir / "index.html"
        local = index.read_text(encoding="utf-8", errors="replace") if index.is_file() else ""
        check = sitecheck.verify(url, local)
        # `ok` qualifies the request, not the verdict: the upload did happen, so
        # this stays ok whatever the live address says, and the sentence carries
        # the difference. A stale CDN is not a failed deploy, and it is not a
        # successful publish either.
        return _ok(f"{line}. {sitecheck.line(check)}")
    if res["errors"]:
        return _fail("Site not published, every provider failed: " + "; ".join(res["errors"]))
    # Not a failure of the agent: it did its part and is missing something only
    # a human has. Recording that as a failed action buried it in the log, and
    # the backlog task behind it churned forever against a wall nobody was told
    # about. So it asks, and the work parks until the operator answers.
    title = "Where should the sales site be published?"
    question = inbox.ask(
        ctx,
        title,
        "No deploy provider is configured. Set one in the console (Providers), then answer "
        "here with its name — netlify, vercel, github-pages — to release this task."
        + (" Skipped: " + "; ".join(res["skipped"]) if res["skipped"] else ""),
    )
    if not question:
        answered = inbox.answer_to(ctx, title)
        return _fail(
            f"Site not published: still no provider after '{answered}'."
            if answered
            else "Site not published: no provider is configured."
        )
    return ToolResult(
        ok=False, output=f"asked the operator: {title}", pending=True, question_id=question
    )


def _find_targets(ctx) -> str:
    company = ctx.company
    icp = company.get("icp", {}) or {}
    query = icp.get("segment", "") or company.get("name", "")
    leads = enrich.enrich_all(leadsource.find_leads(query, 5))
    ctx.leads = leads
    if leads:
        return f"Found {len(leads)} leads via {leads[0].source}: " + ", ".join(
            lead.label() for lead in leads[:5]
        )
    # No source, no leads, no number. This used to answer "Found 5 ICP-matching
    # targets from enriched data (mock)" — five people who do not exist, written
    # into the action log every tick, where the flow metrics read it and the
    # outreach agent then drafted letters to them. It is the same fabrication
    # `triage_inbox` was already caught doing, and the repo's own rule is that
    # every number is Measured, Given or Estimated. That one was none.
    ctx.leads = []
    sources = leadsource.configured_sources()
    configured = ", ".join(sources) or "none"
    if not sources:
        # Established once, in a document every prompt reads back, instead of
        # rediscovered every three hours for the rest of the company's life.
        documents.record_wall(
            ctx.company.get("slug", "company"),
            "no lead source",
            "Every source of prospects is unconfigured, so find_targets can only ever "
            "return nothing and send_outreach has nobody to write to.",
            "Set CORP_LEADS_CSV to a list you own, or CORP_LEAD_SEARCH_URL to let "
            "corparius search — both in Settings, Leads.",
        )
    return (
        "No lead found. Sources configured: "
        f"{configured}. Set CORP_LEADS_CSV for a list you own, or CORP_LEAD_SEARCH_URL "
        "to let corparius search the web itself (Settings, Leads)."
    )


def _no_lead_to_write_to(ctx) -> str:
    """Why there is nothing to draft, or "" when there is somebody to write to.

    `find_targets` runs first in the outreach playbook and puts what it found on
    `ctx.leads`. When it found nobody, the next tool used to draft anyway: a real
    model call, every three hours, producing a letter addressed to `[Nom]` that was
    then queued for the operator's approval as if it were ready to send.

    Two costs in one. The tokens, which is the same waste `draft_support_reply`
    stopped paying on a company with no mailbox. And the letter itself — asked to
    write a cold email to nobody in particular, a placeholder is the honest thing a
    model can produce. The prompt forbids it, and a prompt is a request; not
    drafting is the version that cannot be ignored.
    """
    leads = [lead for lead in (getattr(ctx, "leads", None) or []) if getattr(lead, "email", "")]
    if leads:
        return ""
    configured = ", ".join(leadsource.configured_sources()) or "none"
    return (
        "No lead with an email address, so there is nobody to write to and nothing "
        f"to draft. Sources configured: {configured}. Set CORP_LEADS_CSV for a list "
        "you own, or CORP_LEAD_SEARCH_URL to let corparius search (Settings, Leads)."
    )


def _outreach_prompt(ctx) -> str:
    """Name the person, or say plainly that there is nobody to name.

    The prompt was `Draft a 2-line cold email opener for {company}.` — which
    never mentions a recipient. So every draft came back addressed to
    `Bonjour [nom]`, and that was the model behaving correctly: asked to write
    a cold email to nobody in particular, a placeholder is the only honest
    thing it can produce. Meanwhile `find_targets` had just put five real
    people on `ctx.leads`, and nothing passed them along.

    Naming the lead is what turns a template into a letter, and the
    instruction against placeholders only means something once there is a name
    to use instead.
    """
    name = _name(ctx)
    leads = list(getattr(ctx, "leads", []) or [])
    if not leads:
        # No lead: say so rather than inviting a placeholder. A generic opener
        # the operator will personalise by hand is a usable thing; a letter to
        # `[nom]` presented as ready to send is not.
        return (
            f"Draft a 2-line cold email opener for {name}. No specific recipient is known, "
            "so write it so that it reads correctly with no name at all — never leave a "
            "bracket, a placeholder or a blank to fill in."
        )
    lead = leads[0]
    who = getattr(lead, "label", lambda: "")() or getattr(lead, "name", "") or ""
    role = getattr(lead, "role", "") or getattr(lead, "title", "")
    org = getattr(lead, "company", "") or getattr(lead, "org", "")
    about = ", ".join(part for part in (who, role, org) if part)
    return (
        f"Draft a 2-line cold email opener for {name}, addressed to: {about}. "
        "Use their actual name. Never write a placeholder, a bracket or a blank "
        "to fill in — this is sent as written."
    )


def _scan_signals(ctx) -> str:
    company = ctx.company
    icp = company.get("icp", {}) or {}
    keywords = [k for k in (icp.get("pains", []) + [icp.get("segment", "")]) if k]
    hits = signals.find_signals(keywords or [company.get("name", "")], 5)
    if hits:
        return f"Signals detected ({len(hits)}): " + " | ".join(hits[:3])
    return "No buying signals in configured sources (mock)"


# A bracketed blank a model left for someone to fill in: [Nom], [thème], {{name}}.
# Deliberately narrow — a real sentence rarely carries one, and a false positive
# here refuses a good email.
_PLACEHOLDER = re.compile(r"\[[^\]\n]{1,40}\]|\{\{[^}\n]{1,40}\}\}")


def unfilled_blanks(text: str) -> list[str]:
    """Placeholders a draft still carries, in order, deduplicated.

    The prompt already tells the model never to leave one. That is a request, and
    the draft is sent verbatim — so the instruction was the only thing between a
    prospect and `Bonjour Dr [Nom]`. Measured beats declared here as everywhere:
    this reads the text that is actually about to go out.
    """
    seen: list[str] = []
    for found in _PLACEHOLDER.findall(str(text or "")):
        if found not in seen:
            seen.append(found)
    return seen


def _send_outreach(ctx, draft: str) -> str:
    company = ctx.company
    store = getattr(ctx, "store", None)
    # Never send a letter with a blank in it. `skip_when` stops the common case —
    # no lead, no draft — and this stops the rest: a model given a real name can
    # still leave `[thème de publication]` behind, and nothing else looks at the
    # text before it reaches somebody's inbox.
    blanks = unfilled_blanks(draft)
    if blanks:
        return (
            f"Not sent: the draft still has {len(blanks)} blank(s) to fill in "
            f"({', '.join(blanks[:3])}). It would have gone out as written."
        )
    leads = [lead for lead in getattr(ctx, "leads", []) if lead.email]
    if leads:
        cap = cfg.get_int("CORP_OUTREACH_MAX_PER_RUN", 20)
        subject = f"{company.get('name', 'corparius')} outreach"
        sent, skipped = [], []
        for lead in leads[:cap]:
            res, message_id = integrations.send_email_tracked(lead.email, subject, draft)
            if res is None:
                break  # SMTP not configured, fall back below
            if res == "sent":
                sent.append(lead.email)
                if store is not None:
                    # Remember who we wrote to, or a reply is just another
                    # unread message nobody connects to anything.
                    store.record_outreach(
                        company.get("slug", "company"), lead.email, message_id, subject
                    )
            else:
                skipped.append(lead.email)
        if sent or skipped:
            return f"Outreach: {len(sent)} sent, {len(skipped)} skipped. {', '.join(sent[:3])}"
    return (
        integrations.send_outreach_email(company, draft)
        or f"Cold email sent to 5 targets. Opener: {draft[:90]}"
    )


def _record_no_mailbox(ctx) -> None:
    documents.record_wall(
        ctx.company.get("slug", "company"),
        "no mailbox",
        "No mailbox is connected, so nothing can read what customers sent or answer "
        "them. Support can draft into the void and no further.",
        "Connect an account in Settings, Mail — the console tests it for real before saving it.",
    )


def _no_mailbox(ctx, consequence: str) -> str:
    """Say it once, where it can be acted on, instead of every tick forever.

    Three tools reached this state and each returned its own sentence to the
    action log. Correct, repeated on every run, and pointing at nothing the
    operator could click — the log line was the whole remedy. `add_inbox` is
    idempotent on a deterministic id, so filing it from a tick that runs every
    three hours leaves exactly one item, and the console renders `fix` as a
    button that opens the mail settings.
    """
    store = getattr(ctx, "store", None)
    if store is not None:
        inbox.notify(
            store,
            ctx.company.get("slug", "company"),
            getattr(ctx, "role", "") or "system",
            "No mailbox connected",
            "Outreach replies, inbox triage and support drafts all need one. "
            "Settings, then Mail: pick your provider and follow the steps.",
            fix="mail",
        )
    # And written down where the next turn reads it, so this is established rather
    # than rediscovered. The notice asks the operator; the document tells the agents.
    _record_no_mailbox(ctx)
    return f"No mailbox connected, so {consequence} (filed in the inbox)"


def _scan_replies(ctx) -> str:
    """Match unread mail against the addresses this company wrote to. This is
    the return leg of prospecting: without it the company emails people and
    never learns whether anyone answered."""
    store = getattr(ctx, "store", None)
    if store is None:
        return "Reply tracking unavailable"
    slug = ctx.company.get("slug", "company")
    if not mailbox.configured():
        return _no_mailbox(ctx, "replies cannot be seen")
    pending = store.pending_outreach(slug)
    if not pending:
        return "No outreach awaiting a reply"
    messages = mailbox.fetch(limit=40)
    if not messages:
        stats = store.outreach_stats(slug)
        return (
            f"Inbox read: nothing new. {stats['replied']}/{stats['sent']} outreach answered so far"
        )
    replied = []
    for msg in messages:
        if msg.sender in pending and store.mark_replied(slug, msg.sender, msg.body[:400]):
            replied.append(msg)
    if not replied:
        return f"Inbox read: {len(messages)} unread, none from the {len(pending)} prospects waiting"
    stats = store.outreach_stats(slug)
    who = ", ".join(m.sender for m in replied[:3])
    return (
        f"{len(replied)} prospect(s) replied: {who}. "
        f"Reply rate now {stats['replied']}/{stats['sent']}"
    )


def _triage_inbox(ctx) -> str:
    """Read the real inbox when one is connected, and say nothing when not.

    Half of this was fixed once: the old fixed string claimed '3 support, 1
    sales, 0 urgent' for every company. The replacement kept the numbers and
    called them "sample counts", which is the same three fabricated figures with
    a label on them — and they went into the action log every three hours, where
    the flow metrics read the log. The repo's own rule is to label every number
    Measured, Given or Estimated; these were none of the three.
    """
    if not mailbox.configured():
        return _no_mailbox(ctx, "there is nothing to triage")
    messages = mailbox.fetch(limit=40)
    if not messages:
        return "Inbox read: nothing unread"
    urgent = [
        m
        for m in messages
        if any(
            w in (m.subject + " " + m.body[:200]).lower()
            for w in ("urgent", "asap", "refund", "remboursement", "cancel", "broken")
        )
    ]
    top = messages[0]
    return f"Inbox read: {len(messages)} unread, {len(urgent)} look urgent. Top: {top.label()}"


# --------------------------------------------------------------------------
# What makes a CEO rather than a task generator
# --------------------------------------------------------------------------


def _record_decision(ctx, draft: str) -> str:
    """Write a decision down, or decline to invent one.

    "Nothing decided" is a real answer and has to stay cheap to give: a CEO
    that must produce a decision every turn produces noise, which is how three
    contradicting priorities landed in one afternoon.
    """
    text = " ".join((draft or "").split())
    if not text or text.lower().startswith("nothing decided"):
        return "No decision this turn"
    store = getattr(ctx, "store", None)
    if store is None:
        return "No store, so nothing recorded"
    store.add_decision(ctx.company.get("slug", "company"), text)
    return f"Decided: {text[:120]}"


def _keep(ctx, name: str, text: str, line: str) -> str:
    """Log the line, keep the document.

    The agent wrote several hundred words; the action log holds a hundred and
    twenty characters of them. Everything past that was thrown away at the
    moment of writing — including by the agent that would want it next turn.
    """
    slug = ctx.company.get("slug", "company")
    try:
        documents.write(slug, name, text)
    except OSError as exc:  # a full disk must not fail the turn
        log.warning("could not keep %s for %s: %s", name, slug, exc)
    return line


def _task_subject(ctx) -> str:
    """What the running task asked for, or "" on a playbook turn."""
    task = getattr(ctx, "task", None) or {}
    title = " ".join(str(task.get("title") or "").split())
    why = " ".join(str(task.get("why") or "").split())
    if not title:
        return ""
    return title + (f" — why it was asked for: {why}" if why else "")


def _write_note_prompt(ctx) -> str:
    subject = _task_subject(ctx)
    if not subject:
        return (
            f"Write a short internal note for {_name(ctx)}. `title`: what it is "
            "about, in a few words. `body`: the note itself."
        )
    return (
        f"A task on {_name(ctx)}'s backlog asks for a written document:\n\n{subject}\n\n"
        "Write it. `title`: a few words naming the document, so it can be found "
        "again. `body`: the document — what it decides or records, with the reasons. "
        "Label every figure Measured, Given or Estimated, and leave out any you do "
        "not have rather than inventing one."
    )


def _write_note(ctx) -> str:
    """Write the document the task asked for, and keep it.

    Deliberately general, and deliberately reachable only from a task. On a playbook
    it would produce a note about nothing every turn, which is the queue of drafts
    nobody reads in yet another costume.
    """
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    title = " ".join(str(data.get("title", "")).split())[:80]
    body = str(data.get("body", "")).strip()
    if not body:
        return _empty_draft(ctx, "no note was written")
    name = title or (getattr(ctx, "task", None) or {}).get("title") or "note"
    return _keep(ctx, name, body, f"Note written: {name} ({len(body)} chars) — kept in documents")


def _empty_draft(ctx, consequence: str) -> str:
    """Why a schema tool got nothing: the model said nothing, or none answered.

    Two very different facts, reported as one. `structured.ask` returns the schema
    defaults when no reply validates — empty lists, empty strings — so a tool that
    reads only `.data` cannot tell "it had nothing to add" from "every provider
    refused". Measured on a real run: groq and cerebras both answered 429, the
    harness fell back, and `write_site_content` reported "Nothing usable drafted".
    The operator read that as a bad site generator and had spent 365 026 tokens
    getting there.

    The harness has always carried the answer — `ok`, `fell_back`, `attempts`,
    `source`, `errors` — and this is the fourth caller to read only one field of it.
    """
    result = getattr(ctx, "structured", None)
    if result is not None and (getattr(result, "fell_back", False) or not result.ok):
        why = "; ".join(getattr(result, "errors", []) or []) or "no valid structure came back"
        where = getattr(result, "source", "") or "no provider"
        attempts = getattr(result, "attempts", 0)
        return (
            f"No model returned usable structure after {attempts} attempt(s) "
            f"({where}): {why}. {consequence}. This is a routing problem, not an "
            "empty answer — prove your models in the console (Providers)."
        )
    return f"Nothing to add, so {consequence}"


def _write_site_content(ctx, draft: str) -> str:
    """Turn a drafted plan into the site blocks, in company.yaml.

    The renderer gained `how_it_works`, `privacy` and `pages`, and I filled them
    in by hand to show them working — which is exactly the wrong way round. An
    operator hand-writing YAML is the friction this project exists to remove,
    and a capability nothing can reach is not a capability.

    **What it will write, and what it refuses to.** A company can describe its
    own protocol and its own data handling: those are facts it owns, and drafting
    them is honest work. It cannot invent a customer quote or a study — so
    `proof` and `testimonials` are never written here, and the tool says so
    rather than leaving the operator to wonder why those sections stayed empty.
    That is the same line the renderer already draws, one step earlier.
    """
    store = getattr(ctx, "store", None)
    slug = ctx.company.get("slug", "company")
    data = getattr(ctx, "structured", None)
    fields = data.data if data else {}

    steps = [str(s).strip() for s in (fields.get("steps") or []) if str(s).strip()][:5]
    privacy = [str(s).strip() for s in (fields.get("privacy") or []) if str(s).strip()][:5]
    page_title = str(fields.get("page_title", "")).strip()
    page_body = str(fields.get("page_body", "")).strip()

    if not (steps or privacy or page_body):
        return _empty_draft(ctx, "company.yaml is unchanged")

    path = company_mod.path_for(slug)
    try:
        raw = company_mod.load(path, slug)
    except (FileNotFoundError, ValueError) as exc:
        return f"Cannot read {slug}: {exc}"

    site = dict(raw.get("site") or {})
    wrote = []
    if steps:
        site["how_it_works"] = steps
        wrote.append(f"{len(steps)} step(s)")
    if privacy:
        site["privacy"] = privacy
        wrote.append(f"{len(privacy)} privacy point(s)")
    if page_title and page_body:
        pages = [p for p in (site.get("pages") or []) if isinstance(p, dict)]
        slug_new = text.slugify(page_title) or "more"
        pages = [p for p in pages if p.get("slug") != slug_new]
        pages.append({"slug": slug_new, "title": page_title, "body": page_body})
        site["pages"] = pages[:6]
        wrote.append(f"a page ({slug_new})")
    raw["site"] = site

    cfg_out, errors, warnings = company_mod.validate(raw)
    if errors:
        # Refuse rather than persist: a company.yaml that stops loading takes the
        # whole company down, and this tool runs unattended.
        return f"Refused, the result would not validate: {'; '.join(errors)}"
    company_mod.dump(cfg_out, path)
    if store is not None:
        store.record_action(slug, "design", "write_site_content", {}, "; ".join(wrote), True)
    note = "Wrote " + ", ".join(wrote) + " into company.yaml"
    if not (cfg_out.get("site") or {}).get("proof"):
        note += (
            ". Proof and testimonials are left empty on purpose: a claim needs a source "
            "and a quote needs a name, and neither can be drafted"
        )
    return note


# How much of the real site to put in front of the model, and how many pages.
# A site is unbounded and a prompt is not: Vigil's four pages are 45 000 characters
# of HTML, which is seven times the whole document budget.
SITE_REVIEW_BUDGET = 7000
SITE_REVIEW_PAGES = 4


def _owned_pages(slug: str) -> list:
    """The company's own pages, the home page first, or [] when it has none.

    Ordering matters more than it looks. Sorting by size put Vigil's 7 674-character
    `tech.html` first, it filled the whole budget on its own, and `index.html` — the
    page an operator means when they say "the site" — was never reviewed at all.
    Measured, then fixed: the home page leads, the rest follow by size.
    """
    folder = paths.owned_site(slug)
    if folder is None:
        return []
    pages = sorted(
        folder.glob("*.html"),
        key=lambda p: (p.name.lower() != "index.html", -p.stat().st_size),
    )
    return pages[:SITE_REVIEW_PAGES]


# A phone, in CSS pixels: the iPhone viewport every responsive framework is tuned against, and close
# enough to an Android that a layout working at both is working. Not a device, a width — a page that
# reads at 390 reads at 360 and at 430.
PHONE = (390, 844)


def _produce_mockup(ctx) -> ToolResult:
    """Render the company's own page as somebody on a phone sees it, and keep the picture.

    What this was: `return "Mockup produced: landing hero and one ad variant (mock)"`. No mockup, the
    same sentence every time, on the role whose subject is what things look like.

    What it is now is the view nothing else in the product produces. `review_site` captures at
    1280x800 because that is where a page is *read*; most visitors arrive on a phone, and a hero that
    works at 1280 and stacks into a wall at 390 is the commonest way a sales page fails. The picture
    lands in the company's documents under a stable name, so it is one file an operator can open
    rather than one per run — and `documents.save` strips its metadata on the way in, like every
    other image.
    """
    from .. import documents
    from ..providers import screenshot

    slug = ctx.company.get("slug", "company")
    pages = _owned_pages(slug)
    page = str(pages[0]) if pages else ""
    if not page:
        generated = Path(paths.site_index(getattr(ctx, "data_path", "") or ".", slug))
        page = str(generated) if generated.is_file() else ""
    if not page:
        return _fail("this company has no page yet, so there is nothing to render")
    if not screenshot.available():
        return _fail(
            "no Chromium-family browser on this machine, so the phone view cannot be rendered"
        )
    into = paths.companies_dir() / (slug or "company") / ".shots"
    # `capture_all`, for one page, because it is the one that **serves** the folder. A site links its
    # stylesheet absolutely and `file://` resolves a leading slash to the root of the disk: the first
    # version of this used `capture` directly and produced a picture of the real site with every rule
    # of its CSS missing — which is precisely the confidently wrong input this whole feature exists
    # to avoid handing a design agent.
    made = screenshot.capture_all([page], into, limit=1, width=PHONE[0], height=PHONE[1])
    if not made:
        return _fail(f"the page did not render at {PHONE[0]}x{PHONE[1]}")
    saved, replaced = documents.save(slug, "vue-mobile.png", Path(made[0]).read_bytes())
    return _ok(
        f"{Path(page).name} rendered at {PHONE[0]}x{PHONE[1]} and kept as {saved.name}"
        + (" (replacing the last one)" if replaced else "")
    )


def _broken_app(slug: str):
    """The company's program most in need of attention, or None.

    Not answering beats never started beats newest: a program that used to work and stopped is the
    one an operator is losing something over, and one that has never run is the one whose first
    version was wrong. With everything healthy there is nothing to fix, and saying so is a better
    turn than picking one at random to rewrite.
    """
    from .. import codeapps

    states = codeapps.statuses(slug)
    down = [s for s in states if not s.get("answering")]
    return down[0] if down else None


def _fix_app_prompt(ctx) -> str:
    """The current source and what the program said when it died.

    This is the whole of the fix loop and the reason this tool is not a second `write_app_code`: the
    log is the diagnosis. A model asked to repair a program without being shown its traceback is a
    model rewriting from memory, which is how a working half becomes broken too.
    """
    from .. import codeapps
    from ..providers import apprunner

    slug = ctx.company.get("slug", "company")
    broken = _broken_app(slug)
    if broken is None:
        return (
            f"Every program {_name(ctx)} owns is answering. Return the source of the one you would "
            "improve next, unchanged, and say why in `why` — or leave `source` empty if none needs it."
        )
    app = codeapps.get(slug, broken["name"])
    source = ""
    if app is not None:
        try:
            source = (app.folder / app.entry).read_text(encoding="utf-8", errors="replace")
        except OSError:
            source = ""
    said = apprunner.tail(broken.get("log", ""), limit=1200)
    return (
        f"{_name(ctx)}'s program `{broken['name']}` is not answering on port {broken['port']}.\n\n"
        f"**What it said:**\n{said}\n\n"
        f"**Its current {app.entry if app else 'source'}:**\n{source[:6000]}\n\n"
        "Return the **complete corrected file** in `source` — not a patch, not the changed lines, "
        "the whole thing ready to run. It is started with a `PORT` environment variable and must "
        "listen on 127.0.0.1 at that port. Standard library only. `name` is "
        f"`{broken['name']}`. `why`: one sentence on what was wrong."
    )


def _fix_app(ctx) -> ToolResult:
    """Write the corrected file, restart, and report whether it answers now.

    Same contract as `write_app_code` and for the same reason: the claim worth making is that the
    program runs. A repair that reported "fixed" without starting it would be the mock this replaced.
    """
    from .. import codeapps

    slug = ctx.company.get("slug", "company")
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    source = str(data.get("source", ""))
    why = " ".join(str(data.get("why", "")).split())
    broken = _broken_app(slug)
    if broken is None:
        return _ok(f"every program is answering{'; ' + why if why else ''}")
    name = text.slugify(str(data.get("name") or broken["name"]))
    app = codeapps.get(slug, name)
    if app is None:
        return _fail(f"{name!r} is not one of this company's programs")
    if not source.strip():
        return _fail(f"{app.name} is down and no replacement source was produced")

    (app.folder / app.entry).write_text(source, encoding="utf-8")
    codeapps.halt(slug, app.name)
    started = codeapps.launch(slug, app.name)
    if not started.get("ok"):
        return _fail(f"{app.name} was rewritten and still does not run: {started['error']}")
    return _ok(
        f"{app.name} repaired and answering on {started['url']}" + (f" ({why})" if why else "")
    )


def _publish_code(ctx) -> ToolResult:
    """Commit the company's own source and push it to its repository.

    What this used to be: `return "Merged PR #42 to production (mock)"` — a fixed string, the same
    number for every company on every day, behind a human approval gate. There was no repository
    behind it and no merge.

    What it is now is the true version of the same sentence. A company folder **is** a git
    repository (`companyrepo`), it holds `code/` alongside the config and the documents, and pushing
    it is what puts the company's own programs somewhere other than this machine. That is a real
    thing to ask an operator to approve, which is what the gate on it was always for.
    """
    from .. import codeapps
    from ..providers import companyrepo

    slug = ctx.company.get("slug", "company")
    programs = codeapps.load(slug)
    if not programs:
        return _fail("this company has written no programs yet, so there is nothing to publish")
    if not companyrepo.is_repo(slug):
        # No command in the sentence, which `tests/test_inbox_remedy.py` enforces and which caught
        # the first version of this line naming one. It states what is true and stops: **creating a
        # company repository is not something the console can do yet**, and pointing at a terminal
        # would be the product handing its own work back, so the honest answer is the fact without
        # the instruction until that button exists.
        return _fail(
            f"{slug} is not versioned, so its {len(programs)} program(s) exist only on this machine"
        )
    where = companyrepo.remote_url(slug)
    if not where:
        return _fail(
            f"{slug} has no remote, so its {len(programs)} program(s) stay on this machine"
        )
    # `publish`, not `sync`. The first version called `sync` and reported "nothing had changed since
    # the last publish" for a company whose code had **never** been pushed: `sync` returns early on a
    # clean tree, and a folder whose first commit predates its remote is clean and entirely
    # unpublished. Measured on a throwaway repository, where the remote held no `code/` at all while
    # the tool said everything was fine.
    out = companyrepo.publish(slug, f"{slug}: publish {len(programs)} program(s)")
    if out.get("pushed"):
        if out.get("already"):
            return _ok(f"{len(programs)} program(s) already on {where}, nothing new to send")
        return _ok(f"{len(programs)} program(s) pushed to {where}")
    # Committed and not pushed is the honest half-answer, and the repository work already puts it in
    # the operator's inbox with a button that settles it.
    return _fail(f"committed locally, not pushed: {out.get('error') or 'no reason given'}")


def _write_app_prompt(ctx) -> str:
    """What to build, and the one contract the program has to honour.

    Written as a brief rather than a specification, because the backlog task is the specification:
    `by_task_only` is not set, so this also runs from the playbook, and a playbook turn with no task
    should improve what exists rather than invent a second thing.
    """
    from .. import codeapps

    slug = ctx.company.get("slug", "company")
    have = codeapps.load(slug)
    already = (
        "This company already has: "
        + "; ".join(f"{a.name} ({a.description or a.language})" for a in have)
        + ". Improve one of those by writing it again in full, or add one that is missing.\n\n"
        if have
        else ""
    )
    task = getattr(ctx, "task", None)
    asked = f"The task asking for this: {task['title']}\n\n" if task else ""
    return (
        f"Write one small program {_name(ctx)} owns and runs itself.\n\n"
        f"{asked}{already}"
        "**The contract, and it is the whole of it:** the program is started with a `PORT` "
        "environment variable and must listen on `127.0.0.1` at that port and answer HTTP. Nothing "
        "else is guaranteed — no API key, no database, no network beyond what you open yourself, "
        "and the only environment variables are `PATH` and `PORT`.\n\n"
        "`language`: python is always available. node only if it is installed. "
        "`entry`: the file name to run, `main.py` unless you have a reason. "
        "`source`: the complete file, ready to run, standard library only — a program that needs a "
        "package nobody installed does not start, and this is checked by starting it. "
        "`name`: short, lowercase, hyphenated. `description`: one line for the operator."
    )


def _write_app(ctx) -> ToolResult:
    """Write the program, then **start it**, and report which of those happened.

    A tool that wrote a file and said "code written" would be the mock this replaces with extra
    steps. The claim worth making is that the thing runs, so this makes that claim by running it and
    hands back the log when it does not — the last three hundred characters of a traceback is what
    an operator can act on, where "it failed" is not.

    Written under `code/<name>/`, which is inside the company's git repository, so a program that
    turns out to be wrong is a commit to revert rather than a mess to find.
    """
    import yaml

    from .. import codeapps

    slug = ctx.company.get("slug", "company")
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    name = text.slugify(str(data.get("name", "")))[:40]
    source = str(data.get("source", ""))
    if not name or not source.strip():
        return _fail("nothing to write: the model produced no name or no source")
    language = str(data.get("language", "python")).strip().lower()
    if language not in codeapps.LANGUAGES:
        return _fail(
            f"{language!r} is not a language this can run ({', '.join(codeapps.LANGUAGES)})"
        )
    # **The seventh new app is refused**, and replacing an existing one never is. A model asked
    # daily to write a program does not remember what it called yesterday's, so it invents `demo`,
    # then `demo-v2`, then `retour-vocal` — a folder, a process and a port each, against fifty ports.
    # The refusal names what is already there, which is also the prompt for improving one instead.
    full = codeapps.room_for(slug, name)
    if full:
        return _fail(full)
    entry = Path(str(data.get("entry") or "main.py")).name  # never a path, only a file name
    folder = codeapps.code_dir(slug) / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / entry).write_text(source, encoding="utf-8")
    # **The port is written down, not left to be derived again.** Derivation probes past ports its
    # siblings already hold, so adding a seventh app could otherwise move the address of the second —
    # and the sales page holds that address in its markup. Settled once, at the moment the app is
    # created, and stable from then on however many others arrive.
    port = codeapps.next_port(slug, name)
    (folder / codeapps.MANIFEST).write_text(
        yaml.safe_dump(
            {
                "name": name,
                "language": language,
                "entry": entry,
                "port": port,
                "description": " ".join(str(data.get("description", "")).split())[:160],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    # Restart rather than start: the second time this runs on the same app, the old process is still
    # holding the port and would make a correct program look like a broken one.
    #
    # Through `codeapps`, which builds the four host-shaped arguments a rank-3 supervisor takes. The
    # layer test split those two when this landed and was right to: one says what an app is, the
    # other launches processes and knows nothing about companies.
    codeapps.halt(slug, name)
    started = codeapps.launch(slug, name)
    if not started.get("ok"):
        return _fail(
            f"{name} was written to code/{name}/{entry} but does not run: {started['error']}"
        )
    return _ok(
        f"{name} written to code/{name}/{entry} and answering on {started['url']} "
        f"({len(source)} chars of {language})"
    )


def _edit_site_prompt(ctx) -> str:
    """One wording fix, quoted exactly, on a page that exists.

    The review before it wrote a punch list into `documents/site-review`, which `_files` puts in
    front of this turn like every other document. So the prompt does not repeat the findings: it
    names the pages, states the one rule that matters, and lets the block above it supply the work.
    """
    slug = ctx.company.get("slug", "company")
    pages = _owned_pages(slug)
    if not pages:
        return (
            f"{_name(ctx)} has no site of its own to edit. Leave `find` empty and say so in `why`."
        )
    body, names = _site_text(slug)
    return (
        f"Below is the visible text of {_name(ctx)}'s own site. The site review in the documents "
        "above lists what to change; make **one** of those changes now, the most important one "
        "that is still wrong.\n\n"
        f"`page`: one of {', '.join(p.name for p in pages)}. "
        "`find`: the exact words to replace, copied character for character from the text below — "
        "if they are not on the page word for word the change is refused, so quote and do not "
        "paraphrase. `replace`: what to put there instead; empty deletes the words. "
        "**Neither may contain `<` or `>`**: this changes wording, never markup, and a change that "
        "needs new structure is one to describe in `why` and leave to a person. "
        f"`why`: one sentence.\n\nPages shown: {', '.join(names)}.\n\n{body}"
    )


def _edit_site(ctx) -> ToolResult:
    """Apply it, or refuse it with the reason. Never a rewrite.

    Every refusal below is a fact about the page rather than a policy, and each one is the cheapest
    check for a different way this could go wrong:

      * a page that is not one of this company's own is a path somebody built out of model output;
      * `<` or `>` in either side would let a wording tool change the document's structure, which is
        the objection `_review_site` raises and the reason it writes a list instead of editing;
      * text that is not on the page is a model quoting something it did not read, and guessing at
        what it meant is how a fix lands in the wrong sentence;
      * text that is on the page twice is ambiguous, and picking the first is a coin toss on which
        half of the site changes.

    Nothing here needs a build or a test to be safe, because none of it can alter the markup. And
    the folder is a git repository that `_autocommit` pushes at the end of the run, so the change is
    a commit an operator can read and revert.
    """
    slug = ctx.company.get("slug", "company")
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    want = str(data.get("page", "")).strip()
    find = str(data.get("find", ""))
    swap = str(data.get("replace", ""))
    why = " ".join(str(data.get("why", "")).split())

    pages = _owned_pages(slug)
    if not pages:
        return _fail("this company has no site of its own to edit")
    if not find.strip():
        return _fail(f"nothing to change{': ' + why if why else ''}")
    # By name against the pages actually listed, so a value like `../../company.yaml` never becomes
    # a path. The same rule as everywhere else here: only names that exist are ever opened.
    page = next((p for p in pages if p.name == want), None)
    if page is None:
        return _fail(
            f"{want!r} is not one of this company's pages ({', '.join(p.name for p in pages)})"
        )
    if any(c in find or c in swap for c in "<>"):
        return _fail("this tool changes wording, not markup; describe a structural change instead")

    raw = page.read_text(encoding="utf-8", errors="replace")
    seen = raw.count(find)
    if seen == 0:
        return _fail(f"{page.name} does not contain those words; quote the page exactly")
    if seen > 1:
        return _fail(f"those words appear {seen} times in {page.name}; quote more of the sentence")
    page.write_text(raw.replace(find, swap, 1), encoding="utf-8")
    return _ok(f"{page.name}: {find[:60]!r} -> {swap[:60]!r}" + (f" ({why})" if why else ""))


def _site_is_not_generated(ctx) -> str:
    """Why drafting copy into company.yaml would reach nothing here."""
    slug = ctx.company.get("slug", "company")
    folder = paths.owned_site(slug)
    if folder is None:
        return ""
    return (
        f"this company publishes its own site from {folder}, so copy written into "
        "company.yaml would not appear on it. review_site says what to change instead."
    )


def _site_text(slug: str) -> tuple[str, list[str]]:
    """The visible text of the real pages, bounded, and which pages made it in.

    Tags are stripped rather than sent: a model asked to review a page does not
    need its class names, and 45 000 characters of markup would eat a whole turn
    to say what 7 000 characters of prose says.
    """
    pages = _owned_pages(slug)
    if not pages:
        return "", []
    # A share each, so every page is seen. Whatever one page leaves unused goes to
    # the ones after it, which is why this walks in order and recomputes the share.
    chunks, names = [], []
    spent = 0
    for i, page in enumerate(pages):
        try:
            raw = page.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = " ".join(text.split())
        share = (SITE_REVIEW_BUDGET - spent) // max(1, len(pages) - i)
        if share <= 200:
            break
        piece = text[:share]
        spent += len(piece)
        names.append(page.name)
        cut = "" if len(piece) == len(text) else f", {len(piece)} shown"
        chunks.append(f"--- {page.name} ({len(text)} chars{cut}) ---\n{piece}")
    return "\n\n".join(chunks), names


def _generated_page(ctx) -> tuple[str, str]:
    """The generated page's headline and its visible text, or two empty strings.

    Not `_site_text`, which reads the pages a company **owns**. These are different files with
    different owners: a company that hand-writes its site has no generated page, and reviewing the
    hand-written one under this tool's name would be the fourth time in this repository that two
    surfaces claiming the same job turned out to disagree.

    **Why this text needs no fence, checked rather than assumed.** `tests/test_prompt_injection.py`
    exists because a mail body reaching a prompt is somebody else's instructions arriving inside yours,
    and `kernel/text.fence` is what a document gets for the same reason. This page is neither: it is
    built from `company.yaml` — the operator's own file, already in every system prompt — plus a
    model-written headline and, when `site.faq` lists questions, answers from the company's own app.
    Operator config and model output, no third party. Feeding a model its own words back is a loop, not
    an injection; the day this page starts carrying an inbox question, it needs the fence.
    """
    slug = ctx.company.get("slug", "company")
    if paths.owned_site(slug) is not None:
        return "", ""
    # `getattr`, like every other effect in this file reads `store`. Two suites render every tool's
    # draft prompt against a minimal context to prove a prompt can always be built without a model —
    # `test_prompt_injection` and `test_agent_language` — and a bare `ctx.data_path` made both of them
    # fail on an attribute rather than on the thing they assert. No data path means no generated page,
    # which is the honest answer and not an error.
    data_path = getattr(ctx, "data_path", "")
    if not data_path:
        return "", ""
    page = Path(paths.site_dir(data_path, slug)) / "index.html"
    if not page.is_file():
        return "", ""
    raw = page.read_text(encoding="utf-8", errors="replace")
    found = re.search(r"<h1[^>]*>(.*?)</h1>", raw, flags=re.S | re.I)
    headline = " ".join(re.sub(r"<[^>]+>", " ", found.group(1)).split()) if found else ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = " ".join(re.sub(r"<[^>]+>", " ", text).split())
    return headline, text[:SITE_REVIEW_BUDGET]


def _no_generated_page(ctx) -> str:
    """Why this tool has nothing to do, in the operator's words or "" when it does."""
    outside = _external_site(ctx.company)
    if outside:
        return f"this company's site is {outside} and it runs it itself; corparius generates none"
    if paths.owned_site(ctx.company.get("slug", "company")) is not None:
        return "this company writes its own site, so there is no generated page to review"
    return "" if _generated_page(ctx)[1] else "no generated page yet; build_sales_site makes one"


def _last_action(ctx, tool: str) -> dict:
    """The most recent logged run of `tool` for this company, or {}."""
    store = getattr(ctx, "store", None)
    if store is None:
        return {}
    for row in store.recent_actions(ctx.company.get("slug", "company"), limit=40):
        if row.get("tool") == tool:
            return row
    return {}


def _review_generated_prompt(ctx) -> str:
    """The page, and what was already measured about it.

    The measurements go **into** the prompt rather than being kept back, for the reason the console's
    own sixteen review rounds demonstrated: a judge told "the H1 is 214 characters" stops arguing
    about whether it is long and writes a shorter one. It also stops the model spending its answer on
    what a rule already caught, which is most of what a second opinion wastes itself on.
    """
    headline, body = _generated_page(ctx)
    if not body:
        return (
            f"{_name(ctx)} has no generated page to review. Leave `findings` empty and say so in "
            "`worst`."
        )
    measured = [f.line() for f in critique.copy_findings(headline, body)]
    already = (
        "\n\nAlready measured, so do not repeat these — say something they do not cover:\n"
        + "\n".join(f"- {line}" for line in measured)
        if measured
        else ""
    )
    return (
        f"Below is the visible text of the sales page corparius generated for {_name(ctx)}. You did "
        "not write it. Judge it as the visitor it is aimed at.\n\n"
        "`findings`: concrete changes, each quoting the words to change — not a category, the actual "
        "text. `worst`: the single change that matters most, and why in one sentence. Say nothing "
        "about colour, layout or images: you are reading text, and a judgement about something you "
        f"cannot see is worth nothing.{already}\n\n{body}"
    )


def _review_generated_site(ctx) -> str:
    """What is wrong with the generated page: measured first, judged second.

    **This is the loop.** `build_sales_site` writes a headline; this reads the page back and says what
    to change; the next build's prompt carries the result. The console itself was taken through
    sixteen rounds of exactly this shape, and what made it work was that each review came back as a
    list somebody could act on rather than as a score.

    **The judge is another role, which is why this is a separate tool rather than a second call inside
    the build.** Design writes the page, strategy reviews it. Roles carry their own model pin —
    `coder` is already pinned to `local:qwen2.5-coder:14b` — so pinning the reviewing role to a
    different model makes the judge literally a different model. Without a pin the two turns still
    route independently, which is not a guarantee, so this claims none: it reads `source` off both
    actions and **says when they were the same**, because schema 18 made that a column rather than a
    supposition. A second opinion from the same model is one opinion twice.
    """
    headline, body = _generated_page(ctx)
    if not body:
        return "No generated page to review"
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    judged = [" ".join(str(f).split()) for f in (data.get("findings") or []) if str(f).strip()]
    worst = " ".join(str(data.get("worst", "")).split())
    lines = [f.line() for f in critique.copy_findings(headline, body)] + judged

    wrote = (_last_action(ctx, "build_sales_site") or {}).get("source") or ""
    judge = getattr(result, "source", "") if result else ""
    same = bool(wrote) and wrote == judge

    if not lines and not worst:
        return "Generated page reviewed: nothing to change"
    head = worst or lines[0]
    more = f" (+{len(lines) - 1} more)" if len(lines) > 1 else ""
    note = f" [{judge} also wrote it; pin another model to the reviewing role]" if same else ""
    return f"Generated page reviewed: {head}{more}{note}"


def _build_site_prompt(ctx) -> str:
    """Write the headline — against the last review's findings when there was one.

    The half of the loop that closes it. A review nobody reads is a token bill, and the cheapest
    place for the next draft to read it is the log line the review already wrote: no schema change,
    no new table, and it survives a restart because the action log does.
    """
    base = f"Write one punchy sales headline, under 10 words, for {_name(ctx)}."
    last = _last_action(ctx, "review_generated_site").get("output") or ""
    verdict = last.split("Generated page reviewed:", 1)[-1].strip() if "reviewed:" in last else ""
    if not verdict or verdict.startswith("nothing to change"):
        return base
    return (
        f"{base}\n\nThe last page built for this company was reviewed and this is what came back. "
        f"Write the headline so it is no longer true:\n{verdict}"
    )


def _review_site_prompt(ctx) -> str:
    """Never empty, like every other needs_draft prompt in this file.

    `skip_when` is what stops this tool when the company has no site of its own;
    the prompt's job is to be renderable, and `test_draft_prompts_render_without_a_model`
    holds every tool to that. A prompt that can come back empty is a tool that can
    call a model with nothing in it.
    """
    slug = ctx.company.get("slug", "company")
    body, names = _site_text(slug)
    if not body:
        return (
            f"{_name(ctx)} publishes no site of its own, so there is nothing here to "
            "review. Leave `findings` empty and say so in `worst`."
        )
    return (
        f"Below is the visible text of {_name(ctx)}'s live site, page by page. Review it as "
        "the person responsible for it. `findings`: a list of concrete changes, each naming "
        "the page and quoting the words to change — not a category, the actual text. "
        "`worst`: the single change that matters most, and why in one sentence. "
        "Judge what is there, not what is missing from your view: only part of each page is "
        f"shown ({', '.join(names)}). Say nothing about pages you were not given.\n\n{body}"
    )


def _review_site(ctx) -> str:
    """Read the company's own pages and write down what to change.

    Not a rewrite. Editing hand-written HTML from a prompt, with no build and no
    test, is how a working site becomes a broken one — and corparius publishes what
    a company owns, it does not compile it (see docs/reverse-engineering/nanocorp.md).
    What it can do honestly is read the pages and leave a punch list that names
    files and quotes text, which is what the operator or a later task acts on.
    """
    slug = ctx.company.get("slug", "company")
    pages = _owned_pages(slug)
    if not pages:
        return "No site of its own to review; the generated page is built from company.yaml"
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    findings = [" ".join(str(f).split()) for f in (data.get("findings") or []) if str(f).strip()]
    worst = " ".join(str(data.get("worst", "")).split())
    if not findings and not worst:
        return _empty_draft(ctx, f"{len(pages)} page(s) read, nothing written down")
    lines = [f"- {f}" for f in findings[:12]]
    body = (f"Most important: {worst}\n\n" if worst else "") + "\n".join(lines)
    documents.write(slug, "site-review", body)
    return (
        f"Site reviewed ({', '.join(p.name for p in pages)}): {len(findings)} change(s) "
        f"written to documents. Worst: {worst[:110]}"
        if worst
        else f"Site reviewed: {len(findings)} change(s) written to documents"
    )


def _review_commitments(ctx) -> str:
    """Did the last plan happen? Compare what was promised to what was done.

    The CEO wrote "the absolute priority is to finish and deploy the new site"
    and then never looked again — three different "absolute priorities" in three
    hours in one real run, two of them contradicting each other. A CEO who never
    rereads their own plan is a plan generator.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "No store, so nothing to hold anyone to"
    slug = ctx.company.get("slug", "company")
    plans = store.recent_outputs(slug, "set_daily_plan", 1)
    if not plans:
        return "No plan on record yet, so there is nothing to check against"
    done = [t for t in store.list_tasks(slug) if t["status"] == "done"]
    still_open = [t for t in store.list_tasks(slug) if t["status"] in ("approved", "in_progress")]
    plan = plans[0].replace("Daily plan set: ", "")[:110]
    if not done:
        return (
            f"Last plan: {plan}. Nothing has been completed since. Either it was not "
            f"actionable or the company is blocked ({len(still_open)} task(s) open)."
        )
    return (
        f"Last plan: {plan}. {len(done)} task(s) done since, {len(still_open)} open. "
        f"Most recent: {done[-1]['title'][:60]}."
    )


def _review_kpis(ctx) -> str:
    """The real numbers, or the honest absence of them.

    This returned "KPIs reviewed: signups flat, conversion 2.1%" for every
    company on every run — two fabricated figures that then fed the CEO's own
    decisions, while `reconcile_stripe` read a live balance three lines below in
    the same log. The rule this repo set itself is that every number is
    Measured, Given or Estimated, and those were none.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "No store, so no numbers"
    slug = ctx.company.get("slug", "company")
    stats = store.outreach_stats(slug)
    flow = store.flow_metrics(slug)
    spend = sum(int(row.get("tokens", 0) or 0) for row in store.spend_by_agent(slug))
    # Both reconcilers, because a company paid by transfer has all of its revenue in the bank one
    # and none in the Stripe one. Reading only Stripe here would have had the KPI review report "no
    # revenue reading" to the CEO on the same day the bank reconcile found money, which is worse
    # than silence: it is a measured-looking zero.
    revenue = store.recent_outputs(slug, "reconcile_stripe", 1) or store.recent_outputs(
        slug, "reconcile_qonto", 1
    )
    parts = [f"{flow['throughput']} task(s) completed, {flow['wip']} in progress"]
    if stats.get("sent"):
        parts.append(f"outreach {stats['replied']}/{stats['sent']} answered")
    else:
        parts.append("no outreach sent, so there is no reply rate to report")
    parts.append(f"{spend} tokens spent")
    parts.append(
        revenue[0].replace("Stripe reconciled: ", "revenue ") if revenue else "no revenue reading"
    )
    return "KPIs: " + "; ".join(parts)


def _reconcile_qonto(ctx) -> ToolResult:
    """What landed in the bank, or why nothing could be read.

    The counterpart to `reconcile_stripe`, and unlike it there is no mock fallback. A reconcile that
    invents "MRR 27 EUR" when the provider is unreachable is the fabricated-number defect this file
    already carries a docstring about, three functions up: `review_kpis` used to report two invented
    figures that then fed the CEO's decisions. A number about money is Measured or it is absent.

    `ok=False` when the read failed, so it counts as a failure the way anything else does rather
    than as a successful report of nothing.
    """
    from ..providers import qonto

    lang = str((ctx.company or {}).get("language") or "en")
    if not qonto.configured():
        return _fail(
            i18n.pick(
                lang,
                "No Qonto account connected, so there is no bank to reconcile.",
                "Aucun compte Qonto connecté, donc pas de banque à rapprocher.",
            )
        )
    answer = qonto.reconcile(lang=lang)
    return _ok(answer["detail"]) if answer.get("ok") else _fail(answer.get("detail", ""))


def _stop_useless_work(ctx) -> str:
    """Stand down whatever produces into a void, and say so once.

    A real run drafted ten LinkedIn posts nobody could publish while the agent
    stood itself down and the CEO kept queueing "Publish a post today" for it.
    The stand-down was a patch on the agent; deciding what is worth producing is
    the CEO's job, and the CEO can now act on it.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "No store, so nothing to weigh"
    slug = ctx.company.get("slug", "company")
    already = {d["target"] for d in store.directives(slug, "pause")}
    stopped, restarted = [], []

    unpublished = store.count_unpublished(slug)
    cap = cfg.get_int("CORP_SOCIAL_QUEUE_MAX", 5)
    if unpublished >= cap and "social" not in already:
        store.add_directive(
            slug, "pause", "social", f"{unpublished} drafts and nothing publishes them"
        )
        stopped.append(f"social ({unpublished} unpublished)")
    elif unpublished < cap:
        for d in store.directives(slug, "pause"):
            if d["target"] == "social" and "publishes them" in (d.get("note") or ""):
                store.clear_directive(d["id"])
                restarted.append("social, its queue drained")

    if not mailbox.configured() and "support" not in already:
        store.add_directive(slug, "pause", "support", "no mailbox connected")
        stopped.append("support (no mailbox)")

    # Outreach with no source of leads at all. This is the loop the operator
    # reported, in its purest form: one real run logged `find_targets: No lead
    # found. Sources configured: none.` **more than forty times**, while the CEO
    # queued a fresh outreach task every cycle on top of it. Every line was true
    # and every one was rediscovered.
    #
    # NanoCorp's worker handles the same shape once and then stops: on a blocked
    # channel it recorded the exact blocker and wrote "so the next task can focus
    # narrowly on account access instead of rediscovery". Same idea, through the
    # mechanism this file already has — a stand-down the CEO can see, cleared the
    # moment a source appears.
    # Measured, not declared: the trigger is a run of real turns that found
    # nobody, not merely an empty configuration. My first version stood outreach
    # down the moment no source was configured, and it fired on the first tick of
    # a fresh company — a role stood down before it has had a chance, which is a
    # different and worse mistake. `tests/test_tasks.py` caught it.
    sources = leadsource.configured_sources()
    tried = store.recent_outputs(slug, "find_targets", TRIES_BEFORE_STAND_DOWN)
    fruitless = [o for o in tried if "no lead found" in (o or "").lower()]
    if not sources and len(fruitless) >= TRIES_BEFORE_STAND_DOWN and "outreach" not in already:
        store.add_directive(slug, "pause", "outreach", NO_LEAD_SOURCE)
        stopped.append(f"outreach ({len(fruitless)} turns found nobody, and no source is set)")
    elif sources:
        for d in store.directives(slug, "pause"):
            if d["target"] == "outreach" and (d.get("note") or "") == NO_LEAD_SOURCE:
                store.clear_directive(d["id"])
                restarted.append(f"outreach, {', '.join(sources)} now configured")

    if stopped:
        return "Stood down: " + ", ".join(stopped) + ". Nothing consumes what they produce."
    if restarted:
        return "Restarted: " + ", ".join(restarted)
    return "Every role still has somewhere for its work to go"


def _check_providers(ctx) -> str:
    """React when a tier keeps failing, instead of watching it fail.

    One run logged twenty-odd `429 Too Many Requests` from one provider and two
    `claude CLI exited 1`, and nothing anywhere reacted. The preflight knows how
    to answer this; what was missing was anybody asking.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "No store, so no history to read"
    slug = ctx.company.get("slug", "company")
    failures = [o for o in store.recent_failures(slug, 40) if o]
    if not failures:
        return "No provider failure in the recent log"
    limited = [o for o in failures if "429" in o or "Too Many Requests" in o]
    # The measured fact, and only that. The remedy used to be spelled out here as
    # "run `corparius preflight`" — a terminal command told to somebody reading a
    # web console, in English, on a page that may be in French, while the console
    # has had a button doing exactly that all along. What to press is the console's
    # sentence to write, in the operator's own language; what happened is this
    # function's. `fix` is the seam between the two.
    note = f"{len(failures)} failed call(s) recently"
    if limited:
        note += f", {len(limited)} of them rate limits"
    note += "."
    inbox.notify(store, slug, "ceo", "Providers are failing", note, fix="preflight")
    return note


# What `_set_roster` writes when it stands a role down, and the only note it is
# allowed to clear. The operator's own stand-down, set in the CEO chat, carries a
# different one — and the whole reason this project grew standing directives was
# that a role the operator stood down kept being re-armed.
CEO_STAND_DOWN = "stood down by the CEO"

# The note that marks the one stand-down `_stop_useless_work` writes for outreach,
# and the only one it is allowed to clear. Exact-matched rather than searched for,
# so an operator's own pause of the same role is never mistaken for this one.
NO_LEAD_SOURCE = "no lead source configured, so there is nobody to find"

# How many consecutive fruitless searches before outreach is stood down. Three,
# not one: the evidence for this was forty identical lines in one session, and a
# role stood down on its first empty turn is a role that never got a chance.
TRIES_BEFORE_STAND_DOWN = 3


def _set_roster(ctx, draft: str = "") -> str:
    """Hire and fire. The most CEO decision there is, and it lived in a YAML file.

    `design -social` turns design on and social off. A role nobody has is
    dropped rather than promised.

    **It cannot undo the operator.** Turning a role back on clears only the
    stand-downs this tool wrote. Left as it was, putting this on the CEO's playbook
    would have had the CEO clearing the operator's own pauses twice a day — the
    exact failure standing directives were introduced to end, arriving through the
    tool meant to respect them.
    """
    store = getattr(ctx, "store", None)
    slug = ctx.company.get("slug", "company")
    words = [w.strip().lower() for w in re.split(r"[,\s]+", draft or "") if w.strip()]
    roles = set(company_mod.ROLES)
    off = [w.lstrip("-") for w in words if w.startswith("-") and w.lstrip("-") in roles]
    on = [w for w in words if not w.startswith("-") and w in roles]
    if not on and not off:
        return "No role named, so the roster is unchanged"
    kept: list[str] = []
    if store is not None:
        for role in off:
            store.add_directive(slug, "pause", role, CEO_STAND_DOWN)
        for role in list(on):
            paused = [d for d in store.directives(slug, "pause") if d["target"] == role]
            mine = [d for d in paused if (d.get("note") or "") == CEO_STAND_DOWN]
            theirs = [d for d in paused if (d.get("note") or "") != CEO_STAND_DOWN]
            if theirs:
                # Said, not silently ignored: a CEO that reports turning a role
                # back on while it stays off is the empty promise again.
                on.remove(role)
                kept.append(role)
                continue
            if not mine:
                # Already running. Reporting "on: coder" for a role that was never
                # off is a change that did not happen — measured on a real run, the
                # CEO announced exactly that on four consecutive turns.
                on.remove(role)
                continue
            for d in mine:
                store.clear_directive(d["id"])
    parts = []
    if on:
        parts.append("on: " + ", ".join(on))
    if off:
        parts.append("off: " + ", ".join(off))
    if not parts:
        # A refusal is not a change. This reported "Roster changed — left off, you
        # stood them down: social" on turn after turn while the roster was exactly
        # as the operator left it, which reads as the CEO doing something.
        if kept:
            return "Roster unchanged: " + ", ".join(kept) + " stays off, you stood them down"
        return "Roster unchanged"
    if kept:
        parts.append("left off, you stood them down: " + ", ".join(kept))
    return "Roster changed — " + "; ".join(parts)


def _weekly_review(ctx) -> str:
    """Spent against produced, promised against delivered, over seven days.

    The end-of-day summary is a paragraph a model wrote. This is arithmetic: it
    can be wrong, but it cannot flatter.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "No store, so no account to give"
    slug = ctx.company.get("slug", "company")
    week = store.week_summary(slug)
    if not week["actions"]:
        return "Nothing happened this week"
    line = (
        f"Seven days: {week['actions']} actions, {week['done']} task(s) finished, "
        f"{week['tokens']} tokens, {week['failed']} failed call(s)."
    )
    if not week["done"]:
        return line + " Nothing was finished, so every token this week bought nothing."
    return line + f" {week['tokens'] // max(1, week['done'])} tokens per finished task."


def _create_tasks(ctx) -> str:
    """Data-driven: the CEO reads what the company observed (buying signals,
    leads, KPIs) from the action log and queues targeted tasks, deduped against
    what is already open, plus a light baseline."""
    store = getattr(ctx, "store", None)
    if store is None:
        return "Backlog unavailable"
    slug = ctx.company.get("slug", "company")
    enabled = ctx.company.get("agents", {}) or {}
    open_pairs = {
        (t["target"], t.get("tool") or "")
        for t in store.list_tasks(slug)
        if t["status"] in ("approved", "in_progress")
    }
    created: list[str] = []
    wip_limit = cfg.get_int("CORP_WIP_LIMIT", 4)

    # What the operator told the CEO. A paused role must not be re-armed by the
    # CEO's own baseline: the run log shows `social stood down: 9 post(s)
    # queued` and, three lines later, the CEO queueing "Publish a post today"
    # for that same role. Standing a role down has to mean the whole company
    # stops asking it for work, not only that the agent skips its turn.
    paused = {d["target"] for d in store.directives(slug, "pause") if d.get("target")}
    focus = next((d["note"] for d in store.directives(slug, "focus") if d.get("note")), "")

    def queue(title, target, tool, priority):
        if target in paused:
            return
        if not enabled.get(target) or (target, tool) in open_pairs:
            return
        if store.wip_count(slug, target) >= wip_limit:
            return  # pull system: do not overproduce past the WIP limit
        store.add_task(slug, title, target, priority, "approved", "ceo", tool=tool)
        open_pairs.add((target, tool))
        created.append(target)

    signals = [o for o in store.recent_outputs(slug, "scan_signals", 3) if "detected" in o.lower()]
    if signals:
        queue(f"Act on buying signal: {signals[0][:60]}", "outreach", "send_outreach", 3)
    leads = store.recent_outputs(slug, "find_targets", 1)
    if leads and "found" in leads[0].lower() and "mock" not in leads[0].lower():
        queue("Contact the freshly found leads", "outreach", "send_outreach", 2)
    kpis = store.recent_outputs(slug, "review_kpis", 1)
    if kpis and ("flat" in kpis[0].lower() or "conversion" in kpis[0].lower()):
        # write_site_content, not build_sales_site: rebuilding the page from copy
        # nobody changed produces the same page and reports success. See ROLE_TOOL.
        queue("Refresh the landing page to lift conversion", "design", "write_site_content", 2)
    # The baseline is what fills a quiet day. Under a stated priority it is the
    # wrong thing to fill it with: an operator who said "focus on the prototype"
    # does not want two housekeeping tasks queued on top of it every cycle.
    if focus:
        queue(f"Priority: {focus[:70]}", "ceo", "set_daily_plan", 3)
    else:
        queue("Publish a post today", "social", "draft_social_post", 1)
        queue("Clear the support inbox", "support", "draft_support_reply", 1)

    if not created:
        return "CEO backlog review: nothing new to queue"
    return f"CEO queued {len(created)} data-driven task(s): {', '.join(created)}"


def _held_tasks(store, slug: str) -> list[dict]:
    """Tasks nothing can run: held because no tool on their role could carry them.

    `park_task` writes `approval:` or `question:` into the note; `_hold_untooled`
    writes a sentence starting "no tool". That prefix is the discriminator, so a
    task waiting on the operator's approval is never re-owned behind their back.
    """
    return [
        t
        for t in store.list_tasks(slug, "waiting")
        if str(t.get("note") or "").startswith("no tool")
    ]


def _roster_menu(ctx) -> str:
    """Every enabled role and what it can actually do, for a prompt.

    The playbook, not the whole tool catalogue: a tool that is not on a role's
    playbook is one that role never runs, so offering it would produce an assignment
    that looks valid and does nothing — the untooled task again.
    """
    from ..roster import ROSTER

    enabled = ctx.company.get("agents", {}) or {}
    lines = []
    for role, spec in ROSTER.items():
        if not enabled.get(role.value):
            continue
        lines.append(f"- {role.value}: {', '.join(spec.playbook)}")
    return "\n".join(lines)


def _assign_held_prompt(ctx) -> str:
    store = getattr(ctx, "store", None)
    slug = ctx.company.get("slug", "company")
    held = _held_tasks(store, slug) if store is not None else []
    if not held:
        return (
            "No task is held for want of an owner. Return an empty `assignments` "
            "list and say so in `note`."
        )
    rows = "\n".join(
        f"#{t['id']} (currently {t['target']}): {t['title']}"
        + (f" — why: {t['why']}" if t.get("why") else "")
        for t in held[:8]
    )
    return (
        "These tasks were approved and then held, because no tool on the role they "
        "were given can carry them out. You own the backlog: give each one the role "
        "whose job it really is, and one tool from that role's own list.\n\n"
        f"Roles and what each can do:\n{_roster_menu(ctx)}\n\n"
        f"Held tasks:\n{rows}\n\n"
        "`assignments`: one entry per task you can place, as `id|role|tool` — use "
        "exactly those three fields separated by a vertical bar. Leave out any task "
        "that no role on this list can genuinely do; it stays held for the operator, "
        "which is better than a tool that would run and change nothing. "
        "`note`: one sentence on what you did."
    )


def _assign_held(ctx) -> str:
    """Apply what the CEO decided, and refuse anything the roster cannot honour."""
    from .. import inbox
    from ..roster import ROSTER

    store = getattr(ctx, "store", None)
    if store is None:
        return "Backlog unavailable"
    slug = ctx.company.get("slug", "company")
    held = {t["id"]: t for t in _held_tasks(store, slug)}
    if not held:
        return "No task is held for want of an owner"
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    enabled = ctx.company.get("agents", {}) or {}
    playbooks = {r.value: set(s.playbook) for r, s in ROSTER.items()}
    placed, refused = [], []
    for entry in data.get("assignments") or []:
        parts = [p.strip() for p in str(entry).split("|")]
        if len(parts) != 3:
            refused.append(f"{str(entry)[:40]} (not id|role|tool)")
            continue
        raw_id, role, tool = parts
        try:
            task_id = int(raw_id.lstrip("#"))
        except ValueError:
            refused.append(f"{raw_id} (not a task id)")
            continue
        if task_id not in held:
            refused.append(f"#{task_id} (not held)")
            continue
        if not enabled.get(role) or tool not in playbooks.get(role, set()):
            # Named rather than silently dropped: an assignment the roster cannot
            # honour is exactly the mistake that produced the held task.
            refused.append(f"#{task_id} -> {role}/{tool} (not on that role's playbook)")
            continue
        store.update_task(task_id, target=role, tool=tool)
        store.set_task_status(task_id, "approved", f"re-owned by the CEO: {role}/{tool}")
        # The notice existed to ask the operator. It has its answer.
        store.resolve_inbox(
            inbox.item_id(
                slug,
                inbox.NOTIFICATION,
                held[task_id]["target"],
                f"Task #{task_id} is waiting for an owner",
            ),
            f"{role}/{tool}",
        )
        placed.append(f"#{task_id} -> {role}/{tool}")
    # Any `backlog` notice still pending while nothing is held any more has had its
    # answer. This also sweeps notices filed before they carried a task id at all —
    # the operator was looking at two of those, pointing at tasks already re-owned.
    if len(placed) == len(held):
        for item in store.list_inbox(slug, "pending"):
            if item.get("fix") == "backlog":
                store.resolve_inbox(item["id"], "re-owned by the CEO")
    left = len(held) - len(placed)
    if not placed:
        return (
            f"{len(held)} task(s) held and none placed"
            + (f". Refused: {', '.join(refused[:3])}" if refused else "")
            + ". They stay with the operator."
        )
    line = f"Re-owned {len(placed)}: {', '.join(placed)}"
    if refused:
        line += f". Refused: {', '.join(refused[:3])}"
    if left:
        line += f". {left} still held for the operator."
    return line


# How much of a document to put in front of the CEO, and how many. A document is
# unbounded and a prompt is not; the newest ones are the ones worth acting on.
PLAN_FROM_DOCS_BUDGET = 4000
PLAN_FROM_DOCS_COUNT = 2


# What the CEO wrote itself. Planning from your own end-of-day summary is a mirror,
# and it is rewritten on every CEO turn — so by mtime it is *always* the newest
# document, and it would crowd out every finding another agent made. Measured: the
# first version of this read the summary and a scoping note while a design review
# naming sixteen changes sat fourth in the list and never entered the window.
CEO_OWN_DOCUMENTS = ("end-of-day",)


def _agent_documents(slug: str) -> list:
    """What this company's *other* agents wrote, newest first.

    Only `written/`: a file the operator dropped in is theirs, and turning their
    price list into a backlog of tasks nobody asked for would be the product
    deciding what their documents mean.
    """
    docs = [
        d
        for d in documents.load(slug, max_chars=0)
        if documents.WRITTEN in d.label.split("/") and d.path.stem not in CEO_OWN_DOCUMENTS
    ]
    return sorted(docs, key=lambda d: d.path.stat().st_mtime, reverse=True)


def _already_queued(open_titles: list) -> str:
    """What is already on the backlog, so the model does not propose it again.

    Shared by both rounds: the second round asks for the tasks, and it needs this as much as the
    first did. Written once because a prompt that says "do not repeat these" in round one and forgets
    in round two is a prompt that taught the model a rule and then withdrew it.
    """
    if not open_titles:
        return ""
    return "\n\nAlready on the backlog, so do not repeat them:\n" + "\n".join(
        f"- {title}" for title in open_titles[:12]
    )


def _plan_from_docs_refine(ctx, result) -> str:
    """The sections the first round asked for, as the second round's context.

    Returns "" when the first answer named nothing — which is a real answer. A model that looked at
    the map and wanted none of it should not be charged for a second call to say so again, and the
    executor leaves the first result standing.

    Section names are matched against what was actually offered rather than trusted: a model naming a
    heading that does not exist would otherwise produce an empty second round and a turn that spent
    two calls to do nothing. Unmatched names are dropped silently — the map was in front of it, and
    the ones it got right are still worth reading.
    """
    wanted = [str(s).strip() for s in ((result.data or {}).get("sections") or []) if str(s).strip()]
    if not wanted:
        return ""
    slug = ctx.company.get("slug", "company")
    sections = documents.sections(_agent_documents(slug)[:PLAN_FROM_DOCS_COUNT])
    by_title = {s.title: s for s in sections if s.title}
    chosen = [by_title[name] for name in dict.fromkeys(wanted) if name in by_title]
    if not chosen:
        return ""

    spent = 0
    blocks: list[str] = []
    for section in chosen:
        room = PLAN_FROM_DOCS_BUDGET - spent
        if room <= 200:
            break
        body = section.text[:room]
        spent += len(body)
        blocks.append(f"--- {section.label} ---\n{body}")

    store = getattr(ctx, "store", None)
    open_titles = (
        [
            row["title"]
            for row in store.list_tasks(slug)
            if row["status"] in ("proposed", "approved", "in_progress", "waiting")
        ]
        if store is not None
        else []
    )
    return (
        "Here are the sections you asked for.\n\n"
        + "\n\n".join(blocks)
        + _already_queued(open_titles)
        + "\n\nNow `tasks`: at most four, each as `role|tool|title` with a vertical bar between "
        "them. The title must name the change, not the category — quote the words to fix when the "
        "document quotes them. Use only a role from the list you were given and one of that role's "
        "own tools. `note`: one sentence on what you queued. `sections` is no longer needed."
    )


def _plan_from_docs_prompt(ctx) -> str:
    slug = ctx.company.get("slug", "company")
    docs = _agent_documents(slug)[:PLAN_FROM_DOCS_COUNT]
    if not docs:
        return (
            f"{_name(ctx)}'s agents have written no documents yet. Return an empty "
            "`tasks` list and say so in `note`."
        )
    store = getattr(ctx, "store", None)
    open_titles = (
        [
            t["title"]
            for t in store.list_tasks(slug)
            if t["status"] in ("proposed", "approved", "in_progress", "waiting")
        ]
        if store is not None
        else []
    )
    # **The map, not an even slice.** This divided `PLAN_FROM_DOCS_BUDGET` equally across the newest
    # four documents and sent the first N characters of each — so a two-page note and a thirty-page
    # review got the same room, and the useful half of the long one was never reached.
    #
    # When the documents have headings, the first round sends only the table of contents and asks
    # which sections matter. `Behaviour.refine` then puts those sections in front of the model for a
    # second round. That is PageIndex's descend, bounded to two calls by the executor rather than
    # looped — and the only reason it can be done at all is that the executor now supports it.
    #
    # With no headings there is nothing to descend, so the even slice stays. That is the right answer
    # for a corpus of short unstructured notes, which is what a young company actually has.
    #
    # **And the corpus has to be bigger than the budget**, which is the second half and was missing.
    # Two tests caught it: `# site-review` followed by one line is *a* heading, so the map fired on a
    # 60-character document — one call spent choosing the only option on offer, then a second call
    # sending text the first one had room for. Two calls to do one call's work, which is the exact
    # waste the no-headings branch exists to avoid, arriving through a different door. The map only
    # pays when something has to be left out.
    sections = documents.sections(docs)
    corpus = sum(len(d.text or "") for d in docs)
    if any(s.title for s in sections) and corpus > PLAN_FROM_DOCS_BUDGET:
        from .. import docindex

        return (
            "Your own agents wrote these. Below is what they contain — headings only, so you can say "
            "what is worth reading before anything is read to you.\n\n"
            f"Roles and what each can do:\n{_roster_menu(ctx)}\n\n"
            f"{docindex.toc(sections)}"
            + _already_queued(open_titles)
            + "\n\n`sections`: name at most six headings from the list above, exactly as written, "
            "that you need in order to turn this into work. Leave `tasks` empty for now — you will "
            "be shown those sections and asked for the tasks next."
        )

    spent = 0
    chunks: list[str] = []
    for doc in docs:
        room = (PLAN_FROM_DOCS_BUDGET - spent) // max(1, len(docs) - len(chunks))
        if room <= 200:
            break
        text = " ".join((doc.text or "").split())[:room]
        spent += len(text)
        chunks.append(f"--- {doc.label} ---\n{text}")
    already = (
        "\n\nAlready on the backlog, so do not repeat them:\n"
        + "\n".join(f"- {t}" for t in open_titles[:12])
        if open_titles
        else ""
    )
    return (
        "Your own agents wrote these. Turn what they found into work, or return an "
        "empty list if there is nothing worth queueing — a task nobody needed costs "
        "a real turn.\n\n"
        f"Roles and what each can do:\n{_roster_menu(ctx)}\n\n"
        + "\n\n".join(chunks)
        + already
        + "\n\n`tasks`: at most four, each as `role|tool|title|source` with a vertical bar "
        "between them. The title must name the change, not the category — quote the "
        "words to fix when the document quotes them. Use only a role from the list "
        "and one of that role's own tools. **`source` is the name of the document above "
        "this came from**, exactly as it is headed; a task nobody can trace back to a "
        "paragraph is one nobody can correct. `note`: one sentence on what you queued."
    )


def _plan_from_docs(ctx) -> str:
    """Queue what the CEO drew out of its own agents' documents."""
    store = getattr(ctx, "store", None)
    if store is None:
        return "Backlog unavailable"
    slug = ctx.company.get("slug", "company")
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    from ..roster import ROSTER

    enabled = ctx.company.get("agents", {}) or {}
    playbooks = {r.value: set(s.playbook) for r, s in ROSTER.items()}
    existing = {t["title"].strip().lower() for t in store.list_tasks(slug)}
    paused = {d["target"] for d in store.directives(slug, "pause") if d.get("target")}
    wip_limit = cfg.get_int("CORP_WIP_LIMIT", 4)
    queued, refused = [], []
    for entry in (data.get("tasks") or [])[:4]:
        parts = [p.strip() for p in str(entry).split("|")]
        # **Three or four.** The source arrived after the format did, and refusing every
        # three-field answer would throw away a whole round because a model omitted the newest
        # field — which is a tool that stops working the day a weaker tier answers it. A task with
        # no source is queued and says so, which is a worse task and not a lost one.
        if len(parts) not in (3, 4):
            refused.append(f"{str(entry)[:40]} (not role|tool|title|source)")
            continue
        role, tool, title = parts[:3]
        source = parts[3] if len(parts) == 4 else ""
        if not title:
            continue
        if not enabled.get(role) or tool not in playbooks.get(role, set()):
            refused.append(f"{role}/{tool} (not on that role's playbook)")
            continue
        if role in paused:
            refused.append(f"{role} (stood down)")
            continue
        if title.strip().lower() in existing:
            refused.append(f"{title[:40]} (already on the board)")
            continue
        if store.wip_count(slug, role) >= wip_limit:
            refused.append(f"{role} (at its work-in-progress limit)")
            continue
        # The provenance, on the row the operator reads. Taken from docling-graph, where every
        # extracted node carries a `__provenance__` back to its chunk and page — and it is the rule
        # this codebase already applies to everything else it publishes: `proof_html` refuses a
        # claim with no source, and every number is Measured, Given or Estimated. A task drawn out
        # of a document was the one thing arriving with no origin at all.
        #
        # Named rather than trusted: the model is asked for a heading it was shown, so a source that
        # is not one of the documents sent is worth saying out loud rather than recording as fact.
        known = {d.label for d in _agent_documents(slug)[:PLAN_FROM_DOCS_COUNT]}
        if source and source not in known:
            source = f"{source} (not one of the documents read)"
        store.add_task(
            slug,
            title[:90],
            role,
            2,
            "approved",
            "ceo",
            tool=tool,
            why=(f"From {source}" if source else "From the documents; the source was not named"),
        )
        existing.add(title.strip().lower())
        queued.append(f"{role}/{tool}: {title[:50]}")
    if not queued:
        return "Nothing queued from the documents" + (
            f". Refused: {', '.join(refused[:3])}" if refused else ""
        )
    line = f"Queued {len(queued)} from the documents: " + "; ".join(queued)
    if refused:
        line += f". Refused: {', '.join(refused[:3])}"
    return line


def _review_proposals(ctx) -> str:
    store = getattr(ctx, "store", None)
    if store is None:
        return "Backlog unavailable"
    slug = ctx.company.get("slug", "company")
    proposals = store.list_tasks(slug, "proposed")
    cap = cfg.get_int("CORP_CEO_APPROVE_CAP", 3)
    approved = rejected = modified = unrunnable = 0
    for i, task in enumerate(proposals):
        if i < cap:
            fields: dict[str, object] = {}  # priority is int, tool is str
            if task["priority"] < 2:
                fields["priority"] = 2  # CEO re-prioritises the suggestion
            fields.update(executable_fields(task))  # make it executable
            # And if nothing can, reject it saying why. Approving a task no tool will pick up is
            # how 22 of 24 rows closed "done (no tool mapped)": the work was never done, the
            # condition survived, and the agent proposed it again next cadence. A rejection with
            # a cause is the only version of this an operator can act on.
            why = unrunnable_reason({**dict(task), **fields})
            if why:
                store.set_task_status(task["id"], "rejected", f"cannot run: {why}")
                rejected += 1
                unrunnable += 1
                continue
            if fields:
                store.update_task(task["id"], **fields)
                modified += 1
            store.set_task_status(task["id"], "approved", "validated by CEO")
            approved += 1
        else:
            store.set_task_status(task["id"], "rejected", "declined by CEO")
            rejected += 1
    tail = f", {unrunnable} of them because nothing would run them" if unrunnable else ""
    return (
        f"CEO reviewed {len(proposals)}: {approved} approved ({modified} modified), "
        f"{rejected} rejected{tail}"
    )


def _already_proposing(ctx) -> str:
    store = getattr(ctx, "store", None)
    if store is None:
        return ""
    role = getattr(ctx, "role", "agent")
    open_ones = [
        t
        for t in store.list_tasks(ctx.company.get("slug", "company"), "proposed")
        if t["created_by"] == role
    ]
    return f"{role} already has an idea waiting with the CEO" if open_ones else ""


def _propose_task(ctx) -> str:
    """One open idea per role, and the idea has to say what it is.

    Support runs every three hours and filed "Idea from support" each time —
    five identical rows in one measured session, none carrying a tool, all
    completed "(symbolic)". Capping it at one per role stopped the pile from
    growing, which left one unreadable row instead of five: the title was
    generated from the role, so the proposal never contained the proposal. The
    CEO approved it blind and the operator could not tell one from another.

    So the agent writes it: a title that names the work, a sentence of why, and
    the tool that would do it. A backlog row that does not say what it is has
    nothing to review.
    """
    store = getattr(ctx, "store", None)
    if store is None:
        return "Backlog unavailable"
    slug = ctx.company.get("slug", "company")
    role = getattr(ctx, "role", "agent")
    result = getattr(ctx, "structured", None)
    fields = result.data if result else {}
    title = " ".join(str(fields.get("idea", "")).split())[:90]
    if not title:
        # Better nothing than a row that says "Idea from support": an empty
        # backlog is readable, a backlog of placeholders is not.
        return f"{role} had nothing specific to propose"
    why = " ".join(str(fields.get("why", "")).split())[:200]

    existing = store.list_tasks(slug)
    if any(t["created_by"] == role and t["status"] == "proposed" for t in existing):
        return f"{role} already has an idea waiting with the CEO"
    if any(t["title"].lower() == title.lower() for t in existing):
        # Already proposed once, whatever the CEO did with it. Re-filing it is
        # how five identical rows happened in the first place.
        return f"{role} already proposed that: {title}"

    owner, note = _owner_for(ctx, role, fields.get("owner"))
    store.add_task(
        slug,
        title,
        owner,
        priority=1,
        status="proposed",
        created_by=role,
        why=why,
        # No tool, deliberately. The title is now model-written text, and an idea
        # is not an instruction: `_review_proposals` attaches the tool when the
        # CEO approves it, so nothing an agent writes arrives executable.
    )
    return f"{role} proposed to the CEO{note}: {title}"


def _owner_for(ctx, role: str, asked) -> tuple[str, str]:
    """Which role the proposal is for, and what to say about it.

    The proposer used to be the owner, always. Support therefore owned "remove the
    unverified badge from the landing page" — and support's tool drafts a support
    reply, so the badge stayed and the task was marked done. Six times.

    A role the company has switched off is refused rather than silently swapped:
    the agent asked for something, and a proposal quietly retargeted to whoever
    happens to be running is a decision nobody made.
    """
    owner = " ".join(str(asked or "").split()).lower().strip(",.;:")
    if not owner or owner == role:
        return role, ""
    if owner not in company_mod.ROLES:
        return role, f" (asked for '{owner[:20]}', which is not a role, so it stays with {role})"
    if not (ctx.company.get("agents", {}) or {}).get(owner):
        return role, f" (asked for {owner}, which this company has off, so it stays with {role})"
    return owner, f" for {owner}"


def _kaizen(ctx) -> str:
    store = getattr(ctx, "store", None)
    if store is None:
        return "Backlog unavailable"
    slug = ctx.company.get("slug", "company")
    fm = store.flow_metrics(slug)
    bottleneck = fm.get("bottleneck")
    if bottleneck and fm["by_target"].get(bottleneck, 0) >= 2:
        store.add_task(
            slug,
            f"Kaizen: unblock {bottleneck} ({fm['by_target'][bottleneck]} open)",
            bottleneck,
            priority=2,
            status="proposed",
            created_by="strategy",
            tool=ROLE_TOOL.get(bottleneck, ""),
        )
        return f"Kaizen: bottleneck {bottleneck}, proposed an improvement to the CEO"
    return (
        f"Kaizen: flow healthy (throughput {fm['throughput']}, wip {fm['wip']}, "
        f"{fm['tokens_per_completed_task']} tokens/task)"
    )


# Risk classes below describe the effect, not the subject. Drafting a pricing
# note is READ because nothing leaves the process; sending one cold email is
# EXTERNAL because a stranger receives it. Tools whose mock effect will become a
# real integration are classed for the integration, not for the mock, so
# swapping the effect does not silently widen what runs unattended.


# --- writing a skill from what went wrong ------------------------------------
#
# The producing half of the skill system, which did not exist: `write_skill`, `create_skill`
# and `save_skill` had zero occurrences in the package while all of `skills.py` — parse, tool
# scoping, per-company loading, code-side selection, a character budget — waited for an author.
# Only the operator could be one. See docs/reverse-engineering/hermes-agent.md for where the
# shape comes from, and what was deliberately not taken from it.
#
# `remember` does not cover this. A fact is declarative ("the market wants X"); a skill is
# procedural ("when doing X, do it this way, and here is the trap"). The company had a place
# for the second and no way to fill it.

# Frontmatter marker: this skill was written by the company, not by the operator. The curator
# reads it to know what it may archive, and an operator reading the folder can tell at a
# glance. Nothing in the loader looks at it — `parse` ignores an unknown key.
AGENT_AUTHOR = "corparius"

# How many skills the company may write for itself before it has to consolidate. A cap rather
# than a rate: what matters is the size of the library, not how fast it grew, and Hermes'
# curator exists because a library of narrow one-session skills is the failure mode. Past this,
# the tool stops and says so instead of adding the next one.
SKILL_WRITE_MAX = 12

# A failure has to happen twice before it is worth a procedure. Once is noise — a rate limit, a
# network blip, the kind of thing the guardrail below says never to record. Twice is a pattern,
# and it is also what makes this tool self-limiting: once the skill works the failure stops
# recurring, and the tool goes quiet on its own.
FAILURES_BEFORE_A_SKILL = 2

# What must never be written down, in the words that make the reason clear. Taken from
# `agent/background_review.py` in hermes-agent, and it is the single most transferable thing in
# that repository: this project has been bitten by the same shape twice — the
# `promesse-clinique` constraint riding all 36 tool calls of a playbook pass (66 423
# characters), and TRIES_BEFORE_STAND_DOWN, which exists because a loop kept retrying something
# the environment did not allow.
NEVER_RECORD = (
    "Do NOT write down anything that depends on this machine or this moment: a server being "
    "down, a rate limit, a missing key, a network error, a one-off timeout. Those become "
    "permanent self-imposed constraints that bite later when the environment changes. Write "
    "only what would still be true and useful next month."
)


def _agent_skills(slug: str) -> list[Path]:
    """The skill folders this company wrote for itself, newest first.

    Identified by the frontmatter marker rather than by location: an operator may well keep
    their own skills in the same folder, and those are not the curator's to touch.
    """
    folder = paths.company_skills_dir(slug)
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*/SKILL.md")):
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:400]
        except OSError:
            continue
        if f"author: {AGENT_AUTHOR}" in head:
            found.append(path.parent)
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _repeated_failure(ctx) -> tuple[str, list[str]]:
    """(tool, its recent failure outputs) for the tool that failed most, or ("", []).

    Reads `recent_actions` rather than `recent_failures` because the *tool* is the load-bearing
    part: it becomes the skill's `allowed-tools`, which is what makes the skill scoped. The
    other function returns outputs only.
    """
    store = getattr(ctx, "store", None)
    if store is None or not hasattr(store, "recent_actions"):
        return "", []
    failures: dict[str, list[str]] = {}
    for row in store.recent_actions(ctx.company.get("slug", ""), limit=60):
        if row.get("ok"):
            continue
        tool = str(row.get("tool") or "")
        # Not itself, and not the tool whose whole job is to report a problem: a skill about
        # how to fail at writing a skill is a joke the library does not need.
        if not tool or tool in ("write_skill", "ask_operator"):
            continue
        failures.setdefault(tool, []).append(str(row.get("output") or ""))
    if not failures:
        return "", []
    tool = max(sorted(failures), key=lambda t: len(failures[t]))
    if len(failures[tool]) < FAILURES_BEFORE_A_SKILL:
        return "", []
    return tool, failures[tool][:6]


def _nothing_to_learn(ctx) -> str:
    """Why this turn writes no skill. A reason rather than a boolean, so the log says which."""
    slug = ctx.company.get("slug", "company")
    if len(_agent_skills(slug)) >= SKILL_WRITE_MAX:
        return (
            f"{SKILL_WRITE_MAX} skills already written for this company; archive or "
            "consolidate some before writing another"
        )
    tool, _ = _repeated_failure(ctx)
    if not tool:
        return (
            f"nothing has failed {FAILURES_BEFORE_A_SKILL} times recently, so there is no "
            "pattern to write down"
        )
    return ""


# How many times one wording has to be corrected before it is worth a rule. Three, the same number
# `write_skill` uses for a repeated failure, and for the same reason: twice is a coincidence and a
# charter that grows on coincidences is a charter nobody can read.
CORRECTIONS_BEFORE_A_RULE = 3
# A ceiling on what agents may add. An operator's own rules are not counted: theirs are a decision,
# these are an inference, and the two should not compete for the same room.
RULE_WRITE_MAX = 12


def _repeated_wording(ctx) -> list[str]:
    """Wordings this company's charter has flagged at least `CORRECTIONS_BEFORE_A_RULE` times.

    Reads the action log, which is where the executor records a style violation, so this needs no
    table of its own. Exactly the shape `_repeated_failure` uses two functions up: the history the
    product already keeps is the history a pattern is found in.
    """
    store = getattr(ctx, "store", None)
    if store is None or not hasattr(store, "recent_actions"):
        return []
    if not hasattr(store, "recent_parameters"):
        return []
    seen: dict[str, int] = {}
    for params in store.recent_parameters(ctx.company.get("slug", ""), "style_violation"):
        for word in params.get("wording") or []:
            text = str(word).strip()
            # A single character is punctuation, and punctuation already has a rule. What is worth
            # learning is a *word* this company keeps writing and correcting.
            if len(text) > 3:
                seen[text.lower()] = seen.get(text.lower(), 0) + 1
    return sorted(w for w, n in seen.items() if n >= CORRECTIONS_BEFORE_A_RULE)


def _nothing_to_rule(ctx) -> str:
    """Why this turn writes no rule. A reason, so the log says which."""
    slug = ctx.company.get("slug", "company")
    style = housestyle.load(slug)
    written = [r for r in style.rules if r.name.startswith(_AGENT_RULE_PREFIX)]
    if len(written) >= RULE_WRITE_MAX:
        return f"{RULE_WRITE_MAX} rules already written for this company; prune some first"
    if not _repeated_wording(ctx):
        return (
            f"no wording has been corrected {CORRECTIONS_BEFORE_A_RULE} times, so there is no "
            "pattern to write down"
        )
    return ""


_AGENT_RULE_PREFIX = "learned-"


def _write_style_rule_prompt(ctx) -> str:
    words = _repeated_wording(ctx)
    listed = "\n".join(f"- {w}" for w in words[:12])
    return (
        "This company's editorial rules keep catching the same wording. Below is what has "
        "been flagged at least three times.\n\n"
        + listed
        + "\n\n`phrase`: the exact wording to forbid, copied from the list, nothing else. "
        "`why`: one short clause an operator will read next to it, saying what to write "
        "instead. Pick the one worth a permanent rule, not the one that appears most: a word "
        "that is wrong in this company's voice, never one that happened to appear in a bad week."
    )


def _write_style_rule(ctx) -> str:
    """Add one deterministic rule to the company's charter.

    **The pattern is built here, from a literal, and never taken from the model.** A model-authored
    regular expression is a model authoring code that runs on every draft forever, and one nested
    quantifier is a check that hangs the company. `re.escape` on a phrase removes the entire class,
    the same way `write_skill` sets its own scope rather than letting the model choose it.
    """
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    phrase = " ".join(str(data.get("phrase") or "").split())
    if len(phrase) < 4:
        return "No rule written: the phrase was empty or too short to forbid."
    if phrase.lower() not in {w.lower() for w in _repeated_wording(ctx)}:
        # It has to be one of the wordings actually corrected. Otherwise this is a model deciding
        # the company's editorial policy from whatever it had in mind, which is the opposite of a
        # rule learned from what happened.
        return f"No rule written: {phrase!r} is not one of the wordings that keep being corrected."
    why = " ".join(str(data.get("why") or "").split())[:120] or "corrected repeatedly"
    rule = housestyle.Rule(
        name=f"{_AGENT_RULE_PREFIX}{text.slugify(phrase)[:32]}",
        find=re.escape(phrase),
        why=why,
    )
    slug = ctx.company.get("slug", "company")
    if not housestyle.add_rule(slug, rule):
        return f"Already a rule for {phrase!r}."
    return f"Rule written: {phrase!r} is now checked on every draft. {why}"


def _write_skill_prompt(ctx) -> str:
    tool, outputs = _repeated_failure(ctx)
    if not tool:
        return ""
    seen = "\n".join(f"- {o[:200]}" for o in outputs)
    return (
        f"`{tool}` has failed {len(outputs)} times for {_name(ctx)}. What it said:\n{seen}\n\n"
        f"Write the procedure that would avoid this next time: what to check before running "
        f"`{tool}`, what to do instead, and how to tell it worked. Address whoever runs that "
        "tool next — they will read this and nothing else about it.\n\n"
        f"{NEVER_RECORD}\n\n"
        "If the only honest answer is that this failure is not something a procedure can "
        "prevent, say exactly that in one sentence and write no instructions."
    )


def _write_skill(ctx) -> str:
    """Write a SKILL.md the company reads back on the next turn of the failing tool.

    Three guards, and only the third is a prompt instruction:

    1. **Scope is set here, not by the model.** `allowed-tools` is the tool that actually
       failed. An agent-written skill therefore *cannot* be unscoped, so it cannot join the
       block that rides on every prompt of every turn — the cost
       `SkillLoader.always_on_chars()` exists to measure, and the one this feature could
       plausibly have made worse.
    2. **The name is slugified and has to survive it.** It becomes a directory name, and this
       project has been here before: `_load_company` guards a slug against the glob that
       produced it, `kernel/dotenv.merge` refuses a newline in a value. A name that does not
       round-trip is refused rather than repaired.
    3. The negative guardrail is in the prompt (NEVER_RECORD), because no code can tell
       "check the mailbox is connected first" from "the mailbox was down".

    An operator's own skill of the same name is never overwritten: the marker is what
    distinguishes them, so the person running the business keeps the last word by
    construction, exactly as `EXTRA_DIRS` already promises for plugin skills.
    """
    tool, _ = _repeated_failure(ctx)
    if not tool:
        return "Nothing had failed twice, so no skill was written"
    result = getattr(ctx, "structured", None)
    data = result.data if result else {}
    instructions = str(data.get("instructions", "")).strip()
    if not instructions:
        return _empty_draft(ctx, "no skill was written")
    raw_name = str(data.get("name", "")).strip() or f"avoid-{tool}-failure"
    name = text.slugify(raw_name)
    if not name:
        return f"refused to write a skill: {raw_name!r} leaves nothing usable as a folder name"
    slug = ctx.company.get("slug", "company")
    folder = paths.company_skills_dir(slug) / name
    target = folder / "SKILL.md"
    if target.is_file():
        head = target.read_text(encoding="utf-8", errors="replace")[:400]
        if f"author: {AGENT_AUTHOR}" not in head:
            return f"refused to overwrite {name}/SKILL.md, which the operator wrote"
    description = " ".join(str(data.get("description", "")).split())[:120] or (
        f"What to check before running {tool}."
    )
    body = (
        f"---\nname: {name}\ndescription: {description}\n"
        f"allowed-tools: {tool}\nauthor: {AGENT_AUTHOR}\n---\n{instructions}\n"
    )
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    except OSError as exc:  # a full disk must not fail the turn
        log.warning("could not write skill %s for %s: %s", name, slug, exc)
        return f"could not write the skill: {exc}"
    return (
        f"Skill written: {name} ({len(instructions)} chars), scoped to {tool}. "
        f"The next {tool} turn reads it."
    )


@dataclass(frozen=True)
class Behaviour:
    """The three callables a tool needs at run time, paired with a `ToolSpec` by name in
    `tools/registry.py`.

    Split out of `Tool` so that the forty declarations can live in `tools/spec.py` with
    no import of this module — which is what stops a name lookup from loading an SMTP client.
    A tool with no `prompt` never drafts; one with no `skip_when` never skips.
    """

    effect: Callable
    prompt: Callable | None = None
    # Checked before the model is called, and it returns the reason rather than a boolean so
    # the log says why nothing happened. Without it, a needs_draft tool spends a real call
    # before its effect can discover there was nothing to do: `draft_support_reply` wrote a
    # reply to nobody every three hours on a company with no mailbox connected.
    skip_when: Callable | None = None
    # **One extra round, and only one.** Given the first structured answer, this returns text to put
    # in front of the model for a second call — or "" when one round was enough.
    #
    # The capability belongs to the executor rather than to the tool because a tool effect reaches
    # `company`, `data_path`, `leads`, `store` and `structured` and deliberately **not** a model
    # handle: the executor owns routing, the token budget, the breaker, the usage log and the
    # per-role model pin. A tool calling a model itself would escape all five, which is the reason
    # `review_generated_site` was built as a second tool on another role rather than as a loop inside
    # the first one.
    #
    # Bounded at one on purpose. PageIndex's agentic retrieval spends 2–4 calls per question, and an
    # open loop is a token bill with no ceiling — this project has already paid 365 026 tokens for a
    # misread failure once. Two rounds is where structure-then-content lands: the first answer names
    # what it needs, the second reads it. A third round has unproven value and a certain cost.
    refine: Callable | None = None


BEHAVIOUR: dict[str, Behaviour] = {
    "set_daily_plan": Behaviour(
        prompt=lambda c: (
            f"Yesterday: {c.memory[0] if getattr(c, 'memory', None) else 'no prior summary'}. "
            f"In one sentence, set today's top priority for {_name(c)}."
        ),
        effect=lambda c, d: _ok(f"Daily plan set: {d[:140]}"),
    ),
    "write_eod_summary": Behaviour(
        prompt=lambda c: f"In one sentence, summarise the day for {_name(c)}.",
        effect=lambda c, d: _ok(_keep(c, "End of day", d, f"EOD summary: {d[:140]}")),
    ),
    "remember": Behaviour(
        prompt=lambda c: (
            f"What did {_name(c)} learn today that is still true next month? "
            "One fact about the market, the offer or the customers — not today's numbers."
        ),
        effect=lambda c, d: _ok(_remember(c)),
    ),
    "write_skill": Behaviour(
        skip_when=lambda c: _nothing_to_learn(c),
        prompt=lambda c: _write_skill_prompt(c),
        effect=lambda c, d: _ok(_write_skill(c)),
    ),
    "write_style_rule": Behaviour(
        skip_when=lambda c: _nothing_to_rule(c),
        prompt=lambda c: _write_style_rule_prompt(c),
        effect=lambda c, d: _ok(_write_style_rule(c)),
    ),
    "write_note": Behaviour(
        prompt=lambda c: _write_note_prompt(c),
        effect=lambda c, d: _ok(_write_note(c)),
    ),
    "ask_operator": Behaviour(
        prompt=lambda c: (
            f"In one sentence, ask the operator of {_name(c)} for the one piece of "
            "information or access this task cannot proceed without."
            + (f" The task: {_task_subject(c)}" if _task_subject(c) else "")
        ),
        effect=lambda c, d: _ask_operator(c),
    ),
    "plan_from_documents": Behaviour(
        # Nothing written, nothing to read: paying a model call to discover that is
        # the waste `skip_when` exists for.
        skip_when=lambda c: (
            ""
            if _agent_documents(c.company.get("slug", "company"))
            else "the agents have written no documents yet"
        ),
        prompt=lambda c: _plan_from_docs_prompt(c),
        # The first user of the executor's refine round: round one reads the map and names what it
        # needs, round two reads those sections and produces the tasks.
        refine=_plan_from_docs_refine,
        effect=lambda c, d: _ok(_plan_from_docs(c)),
    ),
    "create_tasks": Behaviour(
        effect=lambda c, d: _ok(_create_tasks(c)),
    ),
    "assign_held_tasks": Behaviour(
        # Checked before the call: with nothing held there is nothing to decide, and
        # paying a model call to discover that is the waste `skip_when` exists for.
        skip_when=lambda c: (
            (
                ""
                if _held_tasks(getattr(c, "store", None), c.company.get("slug", "company"))
                else "no task is held for want of an owner"
            )
            if getattr(c, "store", None) is not None
            else "backlog unavailable"
        ),
        prompt=lambda c: _assign_held_prompt(c),
        effect=lambda c, d: _ok(_assign_held(c)),
    ),
    "review_proposals": Behaviour(
        effect=lambda c, d: _ok(_review_proposals(c)),
    ),
    "propose_task": Behaviour(
        # Checked before the call, not after: the cap is one open idea per role,
        # and support reaches this tool every three hours. Without this the model
        # writes a proposal that the effect then throws away, every time.
        skip_when=lambda c: _already_proposing(c),
        prompt=lambda c: (
            f"Propose one concrete task for {_name(c)}, drawn from what you have just seen "
            "in your own work. `idea`: the task itself, as an instruction someone could act "
            "on — name the thing, not the category. `why`: one sentence on what prompted it. "
            f"`owner`: which role should carry it out, one of {', '.join(company_mod.ROLES)} — "
            "the role whose job it is, not necessarily yours. "
            "If nothing in this turn warrants a task, leave `idea` empty rather than "
            "inventing something to file."
        ),
        effect=lambda c, d: _ok(_propose_task(c)),
    ),
    "kaizen": Behaviour(
        effect=lambda c, d: _ok(_kaizen(c)),
    ),
    "draft_social_post": Behaviour(
        prompt=lambda c: f"Draft one short {_channel(c)} post for {_name(c)}.",
        effect=lambda c, d: _ok(_social_post(c)),
    ),
    "schedule_post": Behaviour(
        effect=lambda c, d: _ok(_schedule_post(c)),
    ),
    "find_targets": Behaviour(
        effect=lambda c, d: _ok(_find_targets(c)),
    ),
    "send_outreach": Behaviour(
        # Checked before the draft, like draft_support_reply with no mailbox. With
        # nobody to write to there is nothing to write, and paying a model call to
        # find that out is the exact waste that check was added for — on the tool
        # next to it, three hours apart.
        #
        # It also removes the letter to `[Nom]` at the root. Asked to write a cold
        # email to nobody, a model produces a placeholder; the prompt forbids it and
        # a prompt is a request. Not drafting at all is the only version that cannot
        # be ignored.
        skip_when=lambda c: _no_lead_to_write_to(c),
        prompt=lambda c: _outreach_prompt(c),
        effect=lambda c, d: _ok(_send_outreach(c, d)),
    ),
    "triage_inbox": Behaviour(
        effect=lambda c, d: _ok(_triage_inbox(c)),
    ),
    "scan_replies": Behaviour(
        effect=lambda c, d: _ok(_scan_replies(c)),
    ),
    "draft_support_reply": Behaviour(
        prompt=lambda c: f"Draft a one-line support reply for a {_name(c)} user.",
        skip_when=lambda c: (
            "" if mailbox.configured() else _no_mailbox(c, "there is no ticket to reply to")
        ),
        effect=lambda c, d: _ok(f"Reply drafted: {d[:110]}"),
    ),
    "review_ad_budget": Behaviour(
        effect=lambda c, d: _ok(_review_ad_budget(c)),
    ),
    "adjust_bids": Behaviour(
        prompt=lambda c: f"Write one ad headline for {_name(c)}.",
        effect=lambda c, d: _ok(f"Bid variant written: {d[:90]}"),
    ),
    "reconcile_stripe": Behaviour(
        effect=lambda c, d: _ok(
            integrations.stripe_reconcile() or "Stripe reconciled: MRR 27 EUR, 3 active subs (mock)"
        ),
    ),
    "reconcile_qonto": Behaviour(effect=lambda c, d: _reconcile_qonto(c)),
    "send_financial_transaction": Behaviour(
        effect=lambda c, d: _ok("Paid infrastructure invoice 12 EUR (mock)"),
    ),
    "review_commitments": Behaviour(
        effect=lambda c, d: _ok(_review_commitments(c)),
    ),
    "stop_useless_work": Behaviour(
        effect=lambda c, d: _ok(_stop_useless_work(c)),
    ),
    "check_providers": Behaviour(
        effect=lambda c, d: _ok(_check_providers(c)),
    ),
    "set_roster": Behaviour(
        prompt=lambda c: (
            "Name only the roles that should change, prefixing with - the ones to "
            "stand down, e.g. `coder -social`. Answer with role names only, and "
            "answer with nothing at all if the roster is right as it is — naming "
            "every role every turn is how a decision becomes noise."
        ),
        effect=lambda c, d: _ok(_set_roster(c, d)),
    ),
    "weekly_review": Behaviour(
        effect=lambda c, d: _ok(_weekly_review(c)),
    ),
    "decide": Behaviour(
        prompt=lambda c: (
            "State one decision the company is taking now, in a sentence, and why. "
            "A decision binds the future; an observation does not. If nothing has "
            "been decided, answer exactly: nothing decided."
        ),
        effect=lambda c, d: _ok(_record_decision(c, d)),
    ),
    "edit_site_page": Behaviour(
        # The same gate as the review it acts on, and for the same reason: a company whose page is
        # generated from `company.yaml` is edited by writing that file, not by patching the output.
        skip_when=lambda c: (
            ""
            if _owned_pages(c.company.get("slug", "company"))
            else "this company has no site of its own; its page is generated from company.yaml"
        ),
        prompt=lambda c: _edit_site_prompt(c),
        effect=lambda c, d: _edit_site(c),
    ),
    "review_site": Behaviour(
        # Nothing to review when the page is generated from company.yaml — that is
        # what write_site_content is for, and the two are exclusive by design.
        skip_when=lambda c: (
            ""
            if _owned_pages(c.company.get("slug", "company"))
            else "this company has no site of its own; its page is generated from company.yaml"
        ),
        prompt=lambda c: _review_site_prompt(c),
        effect=lambda c, d: _ok(_review_site(c)),
    ),
    "write_site_content": Behaviour(
        # A company that publishes hand-written HTML gets nothing from copy written
        # into company.yaml, and once deploy_site started publishing the real folder
        # this tool became a turn spent on a file nothing renders. Skipped with the
        # reason, and review_site is the one that has something to say.
        skip_when=lambda c: _site_is_not_generated(c),
        prompt=lambda c: (
            f"Write the sales-site content for {_name(c)}, which sells: "
            f"{(c.company.get('offer') or {}).get('product', '')[:200]}. "
            "`steps`: three to five short steps describing how it actually works, in order. "
            "`privacy`: up to four sentences on what happens to the customer's data, only "
            "what is true of this product. "
            "`page_title` and `page_body`: one secondary page the buyer would want — the "
            "method, the architecture, who it is for — two or three paragraphs separated "
            "by a blank line. "
            "Never invent a customer quote, a statistic or a study; those are not yours to "
            "write. Leave a field empty rather than filling it with something you do not know."
        ),
        effect=lambda c, d: _ok(_write_site_content(c, d)),
    ),
    "review_kpis": Behaviour(
        effect=lambda c, d: _ok(_review_kpis(c)),
    ),
    "update_pricing": Behaviour(
        prompt=lambda c: f"Suggest one pricing tweak for {_name(c)} in a sentence.",
        effect=lambda c, d: _ok(_keep(c, "Pricing note", d, f"Pricing note: {d[:120]}")),
    ),
    "scan_competitors": Behaviour(
        prompt=lambda c: f"Name one competitor risk for {_name(c)} in a sentence.",
        effect=lambda c, d: _ok(_keep(c, "Competitor scan", d, f"Competitor scan: {d[:120]}")),
    ),
    "scan_signals": Behaviour(
        effect=lambda c, d: _ok(_scan_signals(c)),
    ),
    "write_app_code": Behaviour(
        prompt=_write_app_prompt,
        effect=lambda c, d: _write_app(c),
    ),
    # Was: a prompt asking for one sentence, and that sentence returned. It repairs a program that
    # has stopped answering now, which is the half of the loop `write_app_code` does not cover —
    # writing something new is not the same job as reading a traceback and correcting it.
    "generate_code": Behaviour(
        skip_when=lambda c: (
            ""
            if _broken_app(c.company.get("slug", "company"))
            else "every program this company owns is answering, so there is nothing to repair"
        ),
        prompt=_fix_app_prompt,
        effect=lambda c, d: _fix_app(c),
    ),
    # Was: `return "Merged PR #42 to production (mock)"`. It commits the company's own source and
    # pushes it to the company's repository, which is the true version of the sentence its name has
    # always made — and a real thing to ask an operator to approve.
    "publish_production_code": Behaviour(
        effect=lambda c, d: _publish_code(c),
    ),
    "draft_design_brief": Behaviour(
        prompt=lambda c: f"Describe a visual direction for {_name(c)} in one sentence.",
        effect=lambda c, d: _ok(_keep(c, "Design brief", d, f"Design brief drafted: {d[:120]}")),
    ),
    # Was: a fixed sentence, on the role whose subject is what things look like. It renders the page
    # at phone width now — the view nothing else produces, and where most visitors arrive.
    "produce_mockup": Behaviour(effect=lambda c, d: _produce_mockup(c)),
    "build_sales_site": Behaviour(
        prompt=_build_site_prompt,
        effect=lambda c, d: _ok(_build_site(c, d)),
    ),
    "review_generated_site": Behaviour(
        prompt=_review_generated_prompt,
        effect=lambda c, d: _ok(_review_generated_site(c)),
        skip_when=_no_generated_page,
    ),
    "deploy_site": Behaviour(
        effect=lambda c, d: _deploy_site(c),
    ),
}
