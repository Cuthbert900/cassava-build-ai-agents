"""The moderation pipeline: rules -> policy reasoner -> decision -> platform status."""
import re
import time
import uuid
from pathlib import Path
from typing import Optional

from .config import Settings
from .enforcement import SEVERITY
from .llm import LLMError, MockReasoner, PolicyReasoner
from .rules import RuleEngine
from .schemas import (ACTION_TO_STATUS, Action, ModerationRequest, ModerationResponse, Priority,
                      ReportRequest, Violation)

# Categories are the report reasons in the Community Guidelines. Notices name the
# clause that applied (v2.0 section 8.2), at category level only.
CATEGORY_LABELS = {
    "harassment": "on harassment and bullying (section 4.1)",
    "hate": "on hate speech and discrimination (section 4.2)",
    "violence": "on violence, threats and self-harm (section 4.3)",
    "sexual_content": "on sexual content and exploitation (section 4.4)",
    "scam": "on scams and fraud (section 4.5)",
    "spam": "on spam and platform manipulation (section 4.6)",
    "impersonation": "on impersonation (section 4.7)",
    "misinformation": "on harmful misinformation (section 4.8)",
    "other": "on cyber-harm and illegal behavior (section 4.9)",
    "group_rules": "of this group",
}

MSG_REMOVED = ("Your {kind} wasn't published because it goes against our community guidelines{reason}. "
               "If you think this is a mistake, you can appeal within {days} days.")
MSG_REVIEW = "Your {kind} is under review and will be published if it meets our community guidelines."

KIND = {"job_post": "job post", "group": "group", "event": "event", "message": "message",
        "profile": "profile", "comment": "comment", "reply": "reply", "project": "project"}

SAFE_GROUP_ID = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")


def read_policy_version(policy_text: str) -> str:
    m = re.search(r"policy_version:\s*([\w.\-]+)", policy_text)
    return m.group(1) if m else "unversioned"


class GroupPolicies:
    """Extra rules per group: policy/groups/<group_id>.md (AG-01-R09, user-group rules)."""

    def __init__(self, directory: str):
        self.dir = Path(directory)
        self._cache: dict[str, Optional[str]] = {}

    def get(self, group_id: Optional[str]) -> Optional[str]:
        if not group_id or not SAFE_GROUP_ID.match(group_id):
            return None
        if group_id not in self._cache:
            f = self.dir / f"{group_id}.md"
            self._cache[group_id] = f.read_text(encoding="utf-8").strip() if f.is_file() else None
        return self._cache[group_id]

    def reload(self):
        self._cache.clear()


class ModerationPipeline:
    def __init__(self, settings: Settings):
        self.s = settings
        self.policy_text = Path(settings.policy_path).read_text(encoding="utf-8")
        self.policy_version = read_policy_version(self.policy_text)
        self.rules = RuleEngine(settings.rules_path)
        self.groups = GroupPolicies(settings.group_policies_dir)
        if settings.llm_backend == "mock":
            self.reasoner = MockReasoner()
        else:
            self.reasoner = PolicyReasoner(
                settings.llm_base_url, settings.llm_api_key, settings.llm_model,
                settings.llm_reasoning_effort, settings.llm_timeout_s, self.policy_text,
                settings.gemini_api_key, settings.gemini_model,
            )

    def reload(self):
        self.rules.reload()
        self.groups.reload()

    # ---------- helpers ----------
    def _priority(self, confidence: float, violations: list[Violation], is_report: bool) -> Priority:
        if any(v.category in self.s.critical_categories or (v.rule_id or "") in self.s.critical_rule_ids
               for v in violations):
            return Priority.critical
        if any(v.category in self.s.urgent_categories for v in violations):
            return Priority.high
        # The nine report categories are tiered by Table 7.1 (spam is P2 however certain).
        # Confidence only raises priority for violations outside that taxonomy, such as group rules.
        untiered = [v for v in violations if v.category not in SEVERITY]
        if (untiered or not violations) and confidence >= self.s.high_priority_threshold:
            return Priority.high
        if violations or is_report:
            return Priority.normal
        return Priority.low

    def _respond(self, req, t0, action, confidence, violations, decided_by, is_report=False):
        status = ACTION_TO_STATUS[action]
        kind = KIND.get(req.content_type.value, "post")
        user_message, priority = None, None
        if action == Action.block:
            label = CATEGORY_LABELS.get(violations[0].category) if violations else None
            user_message = MSG_REMOVED.format(kind=kind, reason=f" {label}" if label else "",
                                              days=self.s.appeal_window_days)
        elif action == Action.review:
            priority = self._priority(confidence, violations, is_report)
            # Don't notify the author that someone reported them; the platform decides what to show.
            user_message = None if is_report else MSG_REVIEW.format(kind=kind)
        return ModerationResponse(
            decision_id=str(uuid.uuid4()), content_id=req.content_id, status=status, action=action,
            priority=priority, confidence=round(confidence, 3), violations=violations,
            user_message=user_message, decided_by=decided_by, policy_version=self.policy_version,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    def _apply_auto_block(self, action: Action, decided_by: str) -> Action:
        """AUTO_BLOCK=off turns every block into Under Review (AG-01-R05).
        Account actions (warnings, restrictions, bans) are never automatic: a moderator chooses them."""
        if action != Action.block:
            return action
        if self.s.auto_block == "all" or (self.s.auto_block == "rules" and decided_by == "rules"):
            return Action.block
        return Action.review

    # ---------- main entry points ----------
    async def moderate(self, req: ModerationRequest, is_report: bool = False) -> ModerationResponse:
        t0 = time.perf_counter()
        text = req.text[: self.s.max_text_chars]

        # If text is empty/whitespace but media is provided, allow processing
        if not text.strip() and req.media:
            text = "[Media content attached]"

        # Tier 1: rules
        hit = self.rules.check(text) if text else None
        if hit:
            v = [Violation(category=hit.category, rule_id=hit.rule_id, explanation=hit.description)]
            action = self._apply_auto_block(Action(hit.action), "rules")
            if is_report:
                action = Action.review
            return self._respond(req, t0, action, 1.0, v, "rules", is_report)

        # Tier 2: policy reasoner
        context = req.context
        if is_report and isinstance(req, ReportRequest):
            note = f"A member reported this {req.content_type.value}. Reason given: {req.report_reason or 'none'}."
            context = f"{note}\n{context}" if context else note
        try:
            verdict = await self.reasoner.classify(
                text, req.content_type.value, context, req.language, self.groups.get(req.group_id), req.media
            )
        except LLMError:
            action = Action.allow if (self.s.on_llm_failure == "allow" and not is_report) else Action.review
            return self._respond(req, t0, action, 0.0, [], "fallback", is_report)

        violations = [Violation(**v) for v in verdict.violations]
        if not verdict.violation or verdict.confidence < self.s.review_threshold:
            action, violations = Action.allow, ([] if not verdict.violation else violations)
        elif verdict.confidence >= self.s.block_threshold:
            action = self._apply_auto_block(Action.block, "llm")
        else:
            action = Action.review

        # A human always looks at reported content; the AI assessment sets its priority.
        if is_report:
            action = Action.review
        if action == Action.allow and not is_report:
            violations = []
        return self._respond(req, t0, action, verdict.confidence, violations, "llm", is_report)

    async def aclose(self):
        await self.reasoner.aclose()
