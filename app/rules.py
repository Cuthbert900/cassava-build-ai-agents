"""Tier 1: fast, deterministic rule checks loaded from policy/rules.yaml."""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml


_DELIMITED = re.compile(r"^/(.*)/([ims]*)$", re.S)
_FLAGS = {"i": re.IGNORECASE, "m": re.MULTILINE, "s": re.DOTALL}


def _compile(pattern: str) -> re.Pattern:
    """Accept plain regexes and JavaScript-style "/regex/flags". Without this, a
    delimited pattern is read literally (slashes and all) and can never match."""
    flags = re.IGNORECASE
    m = _DELIMITED.match(pattern)
    if m:
        pattern = m.group(1)
        for f in m.group(2):
            flags |= _FLAGS[f]
    return re.compile(pattern, flags)


@dataclass
class RuleHit:
    rule_id: str
    category: str
    action: str  # "block" | "review"
    description: str


class RuleEngine:
    def __init__(self, path: str):
        self.path = path
        self._rules: list[tuple[dict, list[re.Pattern]]] = []
        self.reload()

    def reload(self) -> None:
        data = yaml.safe_load(Path(self.path).read_text()) or {}
        compiled = []
        for rule in data.get("rules", []):
            raw_action = str(rule.get("action", "")).lower()
            if raw_action in ("block", "block_publish", "instant_redact_and_warn", "instant_flag_p0"):
                action = "block"
            elif raw_action in ("review", "quarantine_and_flag", "rate_limit_and_flag"):
                action = "review"
            else:
                raise ValueError(f"Rule {rule.get('id')} has invalid action {rule.get('action')!r}")
            rule["action"] = action
            pats = [_compile(p) for p in rule.get("patterns", [])]
            compiled.append((rule, pats))
        self._rules = compiled

    def check(self, text: str) -> Optional[RuleHit]:
        """Return the most severe hit (block beats review), or None."""
        review_hit = None
        for rule, pats in self._rules:
            if any(p.search(text) for p in pats):
                desc = rule.get("description") or rule.get("name") or rule.get("explanation") or ""
                hit = RuleHit(rule["id"], rule["category"], rule["action"], desc)
                if hit.action == "block":
                    return hit
                review_hit = review_hit or hit
        return review_hit
