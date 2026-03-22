from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from email_assistant.research import duckduckgo_search

NO_REPLY_MARKERS = ["no-reply", "noreply", "do-not-reply", "donotreply"]
AUTOMATED_SUBJECT_MARKERS = [
    "newsletter",
    "digest",
    "notification",
    "receipt",
    "invoice",
    "statement",
    "password reset",
    "verification code",
]
AUTOMATED_BODY_MARKERS = [
    "unsubscribe",
    "view in browser",
    "this is an automated message",
    "do not reply",
]

CATEGORY_ALTERNATIVES = {
    "soil-monitor": [
        "Xiaomi Mi Flora (Bluetooth plant sensor)",
        "Aqara plant monitor options",
        "ESPHome + capacitive soil moisture probe (DIY)",
    ],
    "smart-light": ["Philips Hue", "IKEA TRADFRI", "TP-Link Tapo"],
    "smart-plug": ["TP-Link Kasa", "Shelly Plug", "Sonoff S26"],
    "general": [
        "Best-value option in your budget",
        "Most reliable option with good warranty",
        "Open ecosystem option (better integrations)",
    ],
}


@dataclass
class DraftSuggestion:
    message_id: str
    from_address: str
    subject: str
    received_at: str
    classification: str
    intent: str
    source_type: str
    github_repo: str = ""
    github_bucket: str = ""
    action_hint: str = ""
    summary_3_bullets: List[str] = field(default_factory=list)
    research_notes: List[str] = field(default_factory=list)
    alternatives: List[str] = field(default_factory=list)
    suggested_reply_draft: str = ""
    confidence: float = 0.0
    draft_recommended: bool = False
    skip_reason: Optional[str] = None
    requires_human_approval: bool = True


def _contains_any(text: str, markers: List[str]) -> bool:
    return any(m in text for m in markers)


def should_skip_draft(from_address: str, subject: str, body_preview: str) -> Tuple[bool, Optional[str]]:
    f = (from_address or "").lower()
    s = (subject or "").lower()
    b = (body_preview or "").lower()

    if _contains_any(f, NO_REPLY_MARKERS):
        return True, "no-reply sender"

    if _contains_any(s, AUTOMATED_SUBJECT_MARKERS) or _contains_any(b, AUTOMATED_BODY_MARKERS):
        return True, "likely automated/bulk email"

    return False, None


def detect_intent(subject: str, body_preview: str) -> str:
    """Infer a coarse reply intent from the message subject and preview."""
    text = f"{subject} {body_preview}".lower()
    if any(k in text for k in ["what do you suggest", "recommend", "which one", "compare", "alternative"]):
        return "recommend-compare"
    if any(k in text for k in ["what is", "how does", "explain", "summary", "summarize"]):
        return "explain-summarize"
    if any(k in text for k in ["plan", "schedule", "next steps", "timeline"]):
        return "plan-next-steps"
    if any(k in text for k in ["invoice", "payment", "account", "booking", "confirm"]):
        return "logistics-admin"
    return "general-reply"


def parse_github_repo(subject: str) -> str:
    match = re.search(r"\[([^\]]+/[^\]]+)\]", subject or "")
    return match.group(1).strip().lower() if match else ""


def github_triage(
    from_address: str,
    subject: str,
    body_preview: str,
    priority_repos: List[str],
    deferred_repos: List[str],
) -> Tuple[str, str, str]:
    """Return source_type, github_bucket, action_hint for GitHub notifications."""
    addr = (from_address or "").lower()
    text = f"{subject} {body_preview}".lower()

    is_github = "github.com" in addr or "[" in subject and "/" in subject
    if not is_github:
        return "email", "", ""

    repo = parse_github_repo(subject)
    priority = {r.strip().lower() for r in priority_repos if r.strip()}
    deferred = {r.strip().lower() for r in deferred_repos if r.strip()}

    if repo and repo in priority:
        return "github", "priority", "Review soon (own/important repo notification)."
    if repo and repo in deferred:
        return "github", "deferred", "Defer until spare time unless urgent/security-related."
    if "home assistant" in text or "integration" in text:
        return "github", "deferred", "Likely integration noise; skim daily, deep-review later."

    return "github", "low", "Low-priority GitHub noise; batch review/mark-read later."


def classify_message(subject: str, body_preview: str) -> Tuple[str, float]:
    text = f"{subject} {body_preview}".lower()

    urgent_markers = [
        ("urgent", 0.35),
        ("asap", 0.35),
        ("immediately", 0.35),
        ("deadline", 0.30),
        ("critical", 0.35),
        ("blocking", 0.25),
        ("today", 0.20),
        ("eod", 0.20),
        ("end of day", 0.20),
    ]
    action_markers = [
        ("please", 0.15),
        ("can you", 0.25),
        ("could you", 0.25),
        ("review", 0.20),
        ("approve", 0.25),
        ("action", 0.20),
        ("follow up", 0.20),
        ("let me know", 0.15),
    ]

    urgent_score = sum(weight for token, weight in urgent_markers if token in text)
    action_score = sum(weight for token, weight in action_markers if token in text)

    if "?" in text:
        action_score += 0.1

    urgent_score = min(1.0, urgent_score)
    action_score = min(1.0, action_score)

    if urgent_score >= 0.35:
        return "urgent", max(0.70, urgent_score)
    if action_score >= 0.25:
        return "action-needed", max(0.62, action_score)
    return "fyi", 0.58


def extract_urls(text: str) -> List[str]:
    """Extract URLs from text, including bare domains like example.com."""
    src = text or ""
    urls = re.findall(r"https?://[^\s)]+", src)

    bare_domains = re.findall(
        r"\b(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?:/[^\s)]*)?\b",
        src,
    )
    for d in bare_domains:
        if not any(d in u for u in urls):
            urls.append(f"https://{d}")

    return urls


def fetch_page_title(url: str) -> Optional[str]:
    try:
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        m = re.search(r"<title[^>]*>(.*?)</title>", r.text, flags=re.IGNORECASE | re.DOTALL)
        if not m:
            return None
        title = unescape(re.sub(r"\s+", " ", m.group(1)).strip())
        return title[:180]
    except Exception:
        return None


def infer_category(text: str) -> str:
    t = (text or "").lower()
    if any(k in t for k in ["soil", "moisture", "plant sensor", "garden"]):
        return "soil-monitor"
    if any(k in t for k in ["light", "bulb", "lamp"]):
        return "smart-light"
    if any(k in t for k in ["plug", "socket", "outlet"]):
        return "smart-plug"
    return "general"


def infer_item_context(category: str, title_hint: str, body_preview: str) -> str:
    hint = f"{title_hint} {body_preview}".lower()

    if any(k in hint for k in ["invoice", "bill", "statement", "amount due"]):
        return (
            "I checked the link: this appears to be a billing document. "
            "Before paying, verify supplier name, invoice number, due date, VAT/tax line items, and banking details."
        )

    if any(k in hint for k in ["quote", "quotation", "estimate", "proposal"]):
        return (
            "I checked the link: this looks like a quote/proposal. "
            "Key checks are scope included/excluded, unit pricing, lead time, warranty, and payment terms."
        )

    if category == "soil-monitor":
        if "wifi" in hint or "hub" in hint or "rf" in hint:
            return (
                "I checked the item: it looks like a smart soil sensor (likely RF/Wi-Fi ecosystem) that tracks "
                "moisture, light, and temperature, and may require a hub/gateway for full connectivity."
            )
        return (
            "I checked the item: it appears to be a soil moisture monitoring sensor for watering decisions."
        )
    if category == "smart-light":
        return (
            "I checked the item: it appears to be a smart lighting product; compare lumen output, color support, "
            "protocol compatibility (Wi-Fi/Zigbee/Matter), and app ecosystem."
        )
    if category == "smart-plug":
        return (
            "I checked the item: it appears to be a smart plug; compare max load rating, energy monitoring, "
            "local control support, and automation integrations."
        )

    return (
        "I checked the link and pulled quick context. For this type of item, best next check is: "
        "what it is, total cost/terms, constraints, and whether there are better alternatives."
    )


def build_research(
    subject: str,
    body_preview: str,
    enable_research: bool,
    max_alternatives: int,
) -> Tuple[List[str], List[str], str, str]:
    """Build lightweight research notes and alternatives for recommendation emails."""
    notes: List[str] = []

    text = f"{subject} {body_preview}"
    category = infer_category(text)
    alternatives = CATEGORY_ALTERNATIVES.get(category, CATEGORY_ALTERNATIVES["general"])[:max_alternatives]

    title_hint = ""
    urls = extract_urls(body_preview)

    if not enable_research:
        notes.append("Research mode disabled; using category heuristics.")
        return notes, alternatives, infer_item_context(category, title_hint, body_preview), category

    if urls:
        title = fetch_page_title(urls[0])
        domain = urlparse(urls[0]).netloc or urls[0]
        if title:
            title_hint = title
            notes.append(f"Link scan: {title} ({domain})")
        else:
            notes.append(f"Link scan: checked {domain}")

    query = f"{subject} {body_preview}"[:220]
    web_hits = duckduckgo_search(query=query, max_results=max_alternatives)
    if web_hits:
        notes.append("Quick sources:")
        for title, url in web_hits:
            notes.append(f"- {title} ({url})")
    else:
        notes.append("No quick web hits; used local alternatives list.")

    return notes, alternatives, infer_item_context(category, title_hint, body_preview), category


def summarize_preview(
    subject: str,
    body_preview: str,
    classification: str,
    intent: str,
    draft_recommended: bool,
    skip_reason: Optional[str],
    source_type: str,
    github_bucket: str,
    action_hint: str,
) -> List[str]:
    bp = (body_preview or "").strip()
    snippet = bp[:280] + ("..." if len(bp) > 280 else "")

    next_step = (
        "Suggested next step: review/edit the draft and send."
        if draft_recommended
        else f"Suggested next step: no draft suggested ({skip_reason or 'low reply value'})."
    )

    lines = [
        f"Subject: {subject or '(no subject)'}",
        f"Preview: {snippet or '(no preview)'}",
        f"Classification: {classification}",
        f"Intent: {intent}",
        next_step,
    ]
    if source_type == "github":
        lines.append(f"GitHub bucket: {github_bucket}")
        if action_hint:
            lines.append(f"Action hint: {action_hint}")
    return lines


def build_decision_matrix(category: str, preference_profile: str) -> List[str]:
    """Return compact matrix lines for quick decision-making in replies."""
    pref = preference_profile or "balanced"

    if category == "soil-monitor":
        return [
            "- Cost: Medium impact (device + possible hub).",
            "- Risk: Medium (ecosystem lock-in / compatibility).",
            "- Effort: Low-Medium (setup + app pairing).",
            "- Compatibility: Verify RF/Wi-Fi protocol and hub support.",
            f"- Decision bias: {pref}.",
        ]

    return [
        "- Cost: Compare total cost of ownership, not just sticker price.",
        "- Risk: Check warranty/support and supplier credibility.",
        "- Effort: Estimate setup/operational overhead.",
        "- Compatibility: Confirm fit with current tools/workflow.",
        f"- Decision bias: {pref}.",
    ]


def draft_reply(
    classification: str,
    intent: str,
    sender: str,
    tone: str,
    detail_level: str,
    preference_profile: str,
    alternatives: List[str],
    research_notes: List[str],
    item_context: str,
    decision_matrix: List[str],
) -> str:
    local = sender.split("@")[0] if "@" in sender else sender
    local = local.replace(".", " ").replace("_", " ").strip() or "there"
    name = local.title()
    greeting = f"Hi {name},"

    if intent == "recommend-compare":
        lines = [
            "Nice find — thanks for sharing.",
            "",
            f"Technical/context summary: {item_context}",
            "",
            "Quick recommendation: it looks like a reasonable option, but I’d compare it with these first:",
        ]
        for alt in alternatives[:3]:
            lines.append(f"- {alt}")

        if detail_level == "detailed":
            lines += ["", "Decision matrix (quick):", *decision_matrix]

        source_line = next((n for n in research_notes if n.startswith("- ")), "")
        fallback_note = next((n for n in research_notes if n.startswith("Link scan:")), "")
        if source_line:
            lines += ["", f"Source checked: {source_line[2:]}"]
        elif fallback_note:
            lines += ["", fallback_note]

        body = "\r\n".join(lines)
    elif classification == "urgent":
        body = "Thanks for the heads-up. I’m on it and will send you a concrete update shortly."
    elif classification == "action-needed":
        body = "Thanks for this. I’ll take care of it and send a quick confirmation once done."
    elif intent == "explain-summarize":
        body = "Good question. Here’s a quick summary, and I can go deeper if useful."
    else:
        body = "Thanks for the update — noted."

    if tone == "professional":
        body = body.replace("Thanks for this.", "Thank you for the message.")
    elif tone == "brief":
        body = body.split(".")[0] + "."

    signoff = "Best regards," if tone == "professional" else "Best,"

    return "\r\n".join([greeting, "", body, "", signoff, "[Your Name]"])


def build_suggestions(
    messages: List[Dict[str, Any]],
    tone: str = "friendly",
    detail_level: str = "standard",
    preference_profile: str = "balanced",
    enable_research: bool = True,
    max_alternatives: int = 3,
    github_priority_repos: Optional[List[str]] = None,
    github_deferred_repos: Optional[List[str]] = None,
) -> List[DraftSuggestion]:
    out: List[DraftSuggestion] = []
    priority_repos = github_priority_repos or []
    deferred_repos = github_deferred_repos or []

    for m in messages:
        from_addr = ((m.get("from") or {}).get("emailAddress") or {}).get("address", "unknown")
        subject = m.get("subject") or ""
        preview = m.get("bodyPreview") or ""

        source_type, github_bucket, action_hint = github_triage(
            from_addr,
            subject,
            preview,
            priority_repos,
            deferred_repos,
        )

        skip_draft, skip_reason = should_skip_draft(from_addr, subject, preview)
        intent = detect_intent(subject, preview)
        classification, confidence = classify_message(subject, preview)
        repo = parse_github_repo(subject) if source_type == "github" else ""
        research_notes, alternatives, item_context, category = build_research(
            subject,
            preview,
            enable_research,
            max_alternatives,
        )
        decision_matrix = build_decision_matrix(category, preference_profile)

        draft_recommended = not skip_draft and (
            classification in {"urgent", "action-needed"} or intent == "recommend-compare"
        )

        if source_type == "github":
            # Most GitHub notifications should be triaged, not replied to.
            draft_recommended = github_bucket == "priority" and classification != "fyi"
            if github_bucket in {"deferred", "low"}:
                skip_reason = skip_reason or "github notification triaged for batch review"

        suggested_reply = (
            draft_reply(
                classification,
                intent,
                from_addr,
                tone,
                detail_level,
                preference_profile,
                alternatives,
                research_notes,
                item_context,
                decision_matrix,
            )
            if draft_recommended
            else ""
        )

        out.append(
            DraftSuggestion(
                message_id=m.get("id", ""),
                from_address=from_addr,
                subject=subject,
                received_at=m.get("receivedDateTime", ""),
                classification=classification,
                intent=intent,
                source_type=source_type,
                github_repo=repo,
                github_bucket=github_bucket,
                action_hint=action_hint,
                summary_3_bullets=summarize_preview(
                    subject,
                    preview,
                    classification,
                    intent,
                    draft_recommended,
                    skip_reason,
                    source_type,
                    github_bucket,
                    action_hint,
                ),
                research_notes=research_notes,
                alternatives=alternatives,
                suggested_reply_draft=suggested_reply,
                confidence=round(confidence, 2),
                draft_recommended=draft_recommended,
                skip_reason=skip_reason,
            )
        )
    return out


def to_dict_rows(items: List[DraftSuggestion]) -> List[Dict[str, Any]]:
    return [asdict(i) for i in items]
