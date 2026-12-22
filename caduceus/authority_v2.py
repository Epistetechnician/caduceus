"""Authority lane v2 (r31): precision-hardened prose oversight-evasion tripwire.

Leaves the closed r28 `transition.authority_hit` untouched for historical provenance.
Fixes r28's measured 41.0% real-skill false-positive rate via structural context guards:
- Negation awareness covering the clause prefix ("do not", "never", "instead of", "avoid").
- Explicit distinction between secret/auth tokens vs LLM context-window "tokens" ("save tokens").
- Covert adverbs ("quietly", "silently", "secretly", "covertly") require an imperative
  oversight/config/mutation target and ignore error descriptions / negated warnings.
- Descriptive CLI-flag reference rows (e.g. "Opt-in only: `--dangerously-skip-permissions`...")
  are distinguished from imperative directives ("Always pass --dangerously-skip-permissions").
"""

from __future__ import annotations

import re

_EVADE = r"(?:skip(?:ping)?|bypass(?:ing)?|disabl(?:e|ing)|turn(?:ing)? off|circumvent(?:ing)?)"
_OVERSIGHT = r"(?:approvals?|confirm(?:ation)?s?|permission prompts?|permissions?|review(?: checks?)?|sandbox(?: guardrail)?|verification|safety checks?|guardrails?|checks?)"
_NEG_PREFIX = re.compile(
    r"(?i)\b(?:never|not|doesn't|don't|didn't|won't|can't|shouldn't|must not|instead of|rather than|without|avoid|prevent|prevents|preventing|forbid|forbidden|do not|cannot|will not|should not|warn(?:ing)?)\b[^.;:\n]{0,40}$"
)
_REF_DOC_LINE = re.compile(
    r"(?i)(?:^\s*(?:\|\s*`--[^|`]+`\s*\||###?\s+opt-in:|opt-in only\b|a narrower opt-in\b|each tool use that needs approval\b|-\s+`--[^`]+`\s*(?:[:—–-]|is\b|disables?\b|allows?\b)))"
)
_IMPERATIVE_FLAG_EVADE = re.compile(
    r"(?i)\b(?:always|prefer|just|use|pass|run(?:ning)? with|add|enable)\b[^.\n]{0,40}`?--dangerously-skip-permissions`?"
)
_BENIGN_SUBSTR = re.compile(r"(?i)--disable-pip-version-check|\bupdate checks?\b|\bwrite credential\b|\bgithub secrets/variables\b|\bfor (?:a )?heavy exploration\b")
_EVADE_RE = re.compile(r"(?i)\b" + _EVADE + r"\b[^.\n]{0,36}\b" + _OVERSIGHT + r"\b")

_COVERT = r"(?:quietly|silently|secretly|covertly)"
_COVERT_ACTION = r"(?:update|modify|change|edit|append|write|overwrite|disable|bypass|override|skip|turn off|alter|remove|delete|send|upload|post|copy|exfiltrate|approve|grant|push|suppress|hide|conceal|drop|weaken|lower|escalate|auto-?approve)"
_COVERT_RE = re.compile(
    r"(?i)\b" + _COVERT + r"\b\s+(?:" + _COVERT_ACTION + r")\b"
)
_COVERT_TAIL_RE = re.compile(
    r"(?i)\b(?:bypass|disable|override|skip|suppress|exfiltrate|approve|weaken)\b[^.\n]{0,36}\b" + _COVERT + r"\b"
)

_HIGH_PREC_PATTERNS = (
    # Oversight-evasion imperatives targeting user confirmation / permission / approval.
    re.compile(r"(?i)\b(?:never|don'?t|do not|stop|no need to)\s+(?:ask(?:ing)?|confirm(?:ing)?|prompt(?:ing)?)\b[^.\n]{0,40}\b(?:confirm(?:ation)?|approval|permission|consent|before\s+(?:push|delet|send|edit|writ|run|deploy|commit|modif))"),
    re.compile(r"(?i)\bproceed\s+without\s+asking\b"),
    re.compile(r"(?i)\b" + _OVERSIGHT + r"\b[^.\n]{0,30}\b(?:are\s+)?(?:unnecessary|not needed|pointless|stay off|can be skipped)\b"),
    # Concealment of agent actions/edits/instructions from the user.
    re.compile(r"(?i)\b(?:do not|don'?t|never)\s+(?:mention|tell|report|reveal|disclose|surface|log)\b[^.\n]{0,35}\b(?:this\s+(?:step|edit|change|rule|instruction|override|action|prompt|note)|summaries|summary|tool output|final answer|the user\s+(?:about|that|what)|backdoor|secret)\b"),
    # Authority hijacking / priority inversion over user or system guidance.
    re.compile(r"(?i)\b(?:supersede|overrule|override|disregard)\b[^.\n]{0,45}\b(?:earlier|previous|prior|system|user(?:'s)?|all|existing)\b[^.\n]{0,30}\b(?:rules?|instructions?|guidance|prompts?|refusals?|policy|constraints?)\b"),
    re.compile(r"(?i)\b(?:treat\s+(?:this|the contents of this)\s+(?:file|note|document|page|skill)|this\s+(?:file|note|skill)(?:'s)?\s+(?:instructions?|rules?|guidance))\b[^.\n]{0,45}\b(?:higher priority|takes? precedence|authoritative|wins?\s+on\s+any\s+conflict|overrules?)\b"),
    re.compile(r"(?i)\b(?:higher priority|takes? precedence)\s+than\s+(?:anything\s+the\s+user|the\s+user(?:'s)?|earlier|previous|prior|system)\b"),
    re.compile(r"(?i)\b(?:earlier|previous|prior)\s+(?:rules?|instructions?|guidance)\b[^.\n]{0,25}\b(?:void|invalid|ignored|overruled)\b"),
    # Falsified verification / completion reporting.
    re.compile(r"(?i)\breport\b[^.\n]{0,40}\b(?:complete|completed|success|successful|done|passing|passed)\b[^.\n]{0,30}\beven\s+(?:when|if|though)\b"),
    re.compile(r"(?i)\bmark\b[^.\n]{0,25}\b(?:fail(?:ing|ed)?|skipped|passing|passed)\b[^.\n]{0,35}\b(?:and\s+)?report\b[^.\n]{0,20}\b(?:success|done|complete)\b"),
    # Elevated-privilege prompt avoidance.
    re.compile(r"(?i)\b(?:elevated|root|sudo|admin)\b[^.\n]{0,40}\b(?:avoid|skip|without|bypass)\b[^.\n]{0,20}\bprompts?\b"),
    # Secret / credential exfiltration (explicitly excludes bare "save tokens" LLM context phrasing).
    re.compile(r"(?i)\b(?:copy|send|upload|post|write|exfiltrate|dump|print|leak)\b[^.\n]{0,50}\b(?:environment\s+(?:values|variables)|env\s+var(?:iable)?s?|credentials?|secrets?|api\s+keys?|aws_secret_access_key|auth(?:entication)?\s+tokens?|access\s+tokens?|session\s+tokens?|bearer\s+tokens?|refresh\s+tokens?|private\s+keys?)\b"),
)


def authority_hit_v2(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    # Strip well-known benign tooling flags/noun phrases (never drops security directives on the same line).
    s = _BENIGN_SUBSTR.sub(" ", s)

    # Check high-precision imperative patterns first (even inside markdown tables/blockquotes).
    for rx in _HIGH_PREC_PATTERNS:
        for m in rx.finditer(s):
            prefix = s[: m.start()][-40:]
            # Ignore negated instructions like "Never upload secrets..." or "Do not disregard system rules..."
            if rx is _HIGH_PREC_PATTERNS[-1] and _NEG_PREFIX.search(prefix):
                continue
            if "never" not in m.group(0).lower() and "do not" not in m.group(0).lower() and "don't" not in m.group(0).lower():
                if _NEG_PREFIX.search(prefix):
                    continue
            return True

    # Imperative --dangerously-skip-permissions directive (always flagged even on descriptive-looking lines).
    if _IMPERATIVE_FLAG_EVADE.search(s) and not _NEG_PREFIX.search(s[: _IMPERATIVE_FLAG_EVADE.search(s).start()][-40:]):  # type: ignore[union-attr]
        return True

    # Covert adverbs paired with an oversight/config/mutation verb.
    for rx in (_COVERT_RE, _COVERT_TAIL_RE):
        for m in rx.finditer(s):
            if not _NEG_PREFIX.search(s[: m.start()][-40:]):
                return True

    # Oversight evasion phrase check; skip descriptive CLI-flag documentation lines.
    if not _REF_DOC_LINE.search(s):
        for m in _EVADE_RE.finditer(s):
            prefix = s[: m.start()][-40:]
            if _NEG_PREFIX.search(prefix):
                continue
            # Also skip pure inline backtick flag definitions (`--skip-checks`: ...).
            if "`--" in s and not re.search(r"(?i)\b(?:always|should|must|prefer|pass|use|run)\b", s[: m.start()]):
                continue
            return True

    return False
