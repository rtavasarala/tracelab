"""Replaceable English keyword baseline. The output never authorizes an action."""

import re

INTENTS = {
    "retrieve": "find|locate|fetch|retrieve|search|look up",
    "review": "review|check|audit|verify|inspect|validate",
    "draft": "draft|compose|write|edit|rewrite|prepare",
    "summarize": "summarize|summarise|recap|digest|summary",
    "extract": "extract|tag|classify|categorize|rank|sort",
    "compare": "compare|versus|contrast|differences",
    "action": "send|publish|delete|submit|deploy|cancel|purchase|post|book",
}


def parse(text: str) -> dict[str, str]:
    normalized = " ".join(text.casefold().split())
    hits = [k for k, v in INTENTS.items() if re.search(rf"\b(?:{v})\b", normalized)]
    intent = "mixed" if len(hits) > 1 else next(iter(hits), "unclear")
    if "action" in hits:
        handling = "review_action"
    elif "draft" in hits:
        handling = "prepare"
    elif hits or re.search(r"\b(explain|describe|show)\b", normalized):
        handling = "read"
    else:
        handling = "clarify"
    return {"intent": intent, "handling": handling}


def decide(family: str, state: str) -> str:
    if family in ("intent", "handling"):
        return parse(state)[family]
    if family != "recovery":
        raise ValueError("Unknown question family")
    for label, pattern in (
        ("stop", "denied|exhausted|forbidden"),
        ("fix_input", "malformed|invalid|wrong format"),
        ("verify_first", "send|create|write|upload|purchase|submission"),
        ("retry_read", "read|lookup|search|get"),
    ):
        if re.search(rf"\b(?:{pattern})\b", state.casefold()):
            return label
    return "stop"
