"""Account actions, strikes and severity, from the Community Guidelines v2.0
(section 8 and Table 4.1).

The AI never applies these. A moderator chooses an account action when
resolving a review; this module only supplies defaults and a suggested next
step, which the moderator can depart from upward or downward (section 8.1).
"""
from typing import Optional

# Default length of time-limited actions, in days.
DEFAULT_DURATION = {"restriction": 7, "suspension": 30}

# Every action other than content removal on its own counts as a strike,
# unless the moderator says otherwise.
STRIKE_ACTIONS = {"warning", "restriction", "suspension", "ban"}
LADDER = ["warning", "restriction", "suspension", "ban"]

# Table 4.1: severity tier of each report category.
SEVERITY = {
    "hate": "severe", "violence": "severe", "sexual_content": "severe", "other": "severe",
    "harassment": "high_risk", "scam": "high_risk", "impersonation": "high_risk", "misinformation": "high_risk",
    "spam": "standard",
}

# Table 4.1, lower end of the typical enforcement range for each category.
# Severe and high-risk violations may skip ladder steps (section 8.2).
TYPICAL_FLOOR = {
    "sexual_content": "ban",       # immediate permanent ban
    "violence": "ban",             # immediate removal -> permanent ban
    "hate": "suspension",          # removal -> 30-day suspension or ban
    "other": "suspension",         # removal -> suspension or ban
    "scam": "suspension",          # removal -> account lock / ban
    "impersonation": "suspension", # account lock / verification -> ban
    "harassment": "restriction",   # removal + 7-day restriction -> suspension or ban
    "misinformation": "warning",   # removal / correction notice -> warning to suspension
    "spam": "warning",             # removal + warning -> restriction to suspension
}

# Someone flagged for their own distress needs support, not a sanction.
SUPPORT_RULE_IDS = {"VI-SH"}


def _ladder_step(active_strikes: int) -> str:
    """Standard ladder (section 8.1): 0 -> warning, 1 -> 7-day restriction,
    2 -> 30-day suspension, 3 or more -> ban."""
    return LADDER[min(max(active_strikes, 0), 3)]


def suggested_next_action(active_strikes: int, category: Optional[str] = None,
                          rule_id: Optional[str] = None) -> tuple[str, Optional[int], str]:
    """Suggested account action, its default duration, and why.

    Without a category this is the standard ladder. With one, the suggestion is
    the more severe of the ladder step and the category's typical floor."""
    if rule_id in SUPPORT_RULE_IDS:
        return "none", None, "Possible self-harm: offer support; no sanction suggested."
    step = _ladder_step(active_strikes)
    reason = f"{active_strikes} active strike(s): standard ladder step."
    floor = TYPICAL_FLOOR.get(category or "")
    if floor and LADDER.index(floor) > LADDER.index(step):
        step = floor
        reason = f"{SEVERITY[category].replace('_', '-')} category '{category}': typical enforcement starts at {floor}."
    return step, DEFAULT_DURATION.get(step), reason
