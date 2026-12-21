"""Request/response contracts for the moderation API."""
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class ContentType(str, Enum):
    post = "post"            # feed post (discussion, question)
    project = "project"      # feed post of type Project
    comment = "comment"
    reply = "reply"
    message = "message"      # direct message
    group = "group"          # group name + description
    event = "event"
    job_post = "job_post"
    profile = "profile"      # bio, headline, portfolio text


class Action(str, Enum):
    allow = "allow"
    review = "review"
    block = "block"


class Status(str, Enum):
    """The status the platform should set on the content."""
    published = "published"
    under_review = "under_review"
    removed = "removed"


ACTION_TO_STATUS = {Action.allow: Status.published, Action.review: Status.under_review, Action.block: Status.removed}


class Source(str, Enum):
    submission = "submission"  # new content
    edit = "edit"              # edited content, re-checked
    report = "report"          # a member reported it


class Priority(str, Enum):
    """Review-queue triage, Community Guidelines v2.0 Table 7.1."""
    critical = "critical"  # P0 critical safety: imminent violence, self-harm, CSAM/NCII, active malware or phishing
    high = "high"          # P1 high-risk harm: hate, harassment/doxxing, scams, impersonation, severe misinformation
    normal = "normal"      # P2 standard: spam, undisclosed promotion, minor issues
    low = "low"            # nothing flagged (e.g. a report the AI found no basis for is still "normal")


class MediaItem(BaseModel):
    url: str = Field(..., description="Public URL to the image or video file")
    media_type: str = Field(..., description="'image' or 'video'")


class ModerationRequest(BaseModel):
    content_id: str = Field(..., description="Platform's ID for the item")
    user_id: str = Field(..., description="Author's ID")
    text: str = Field(..., min_length=1, description="All user-written text of the item (title + body, or name + description)")
    content_type: ContentType = ContentType.post
    group_id: Optional[str] = Field(None, description="Group the item belongs to; applies that group's extra rules")
    language: Optional[str] = Field(None, description="Optional hint, e.g. 'en', 'sn', 'sw', 'fr'")
    context: Optional[str] = Field(None, description="e.g. the post a comment replies to")
    is_edit: bool = Field(False, description="True when the author edited an existing item")
    media: Optional[list[MediaItem]] = Field(None, description="Attached images or videos for multi-modal moderation")


class ReportRequest(ModerationRequest):
    reporter_id: str
    report_reason: Optional[str] = Field(None, description="Reason the member chose or typed")


class Violation(BaseModel):
    category: str
    rule_id: Optional[str] = None
    explanation: str


class ModerationResponse(BaseModel):
    decision_id: str
    content_id: str
    status: Status = Field(..., description="Set the content to this status")
    action: Action
    priority: Optional[Priority] = Field(None, description="Review-queue priority when status is under_review")
    confidence: float = Field(..., ge=0, le=1)
    violations: list[Violation] = []
    user_message: Optional[str] = Field(None, description="Safe-to-show text for the author")
    decided_by: str = Field(..., description="rules | llm | fallback")
    policy_version: str
    latency_ms: int


class ReviewOutcome(str, Enum):
    approve = "approve"  # content is fine -> published
    remove = "remove"    # content violates policy -> removed


class AccountAction(str, Enum):
    """Account-level outcomes from the Community Guidelines ("How we enforce").
    Only a moderator sets these; the AI never does."""
    none = "none"                # content decision only
    warning = "warning"          # formal notice
    restriction = "restriction"  # temporarily lose posting, commenting or messaging (default 7 days)
    suspension = "suspension"    # account locked for a set period (default 30 days)
    ban = "ban"                  # account permanently disabled


class ResolveRequest(BaseModel):
    moderator_id: str
    outcome: ReviewOutcome
    category: Optional[str] = Field(None, description="Category the moderator confirms or corrects")
    note: Optional[str] = None
    account_action: AccountAction = Field(AccountAction.none, description="Only with outcome=remove")
    duration_days: Optional[int] = Field(None, ge=1, le=365, description="For restriction or suspension; defaults 7 / 30")
    counts_as_strike: Optional[bool] = Field(
        None, description="Defaults to true for every account action; set false to tell the member it is not a strike")


class ResolveResponse(BaseModel):
    decision_id: str
    content_id: str
    status: Status
    ai_was_overturned: bool
    account_action: AccountAction = AccountAction.none
    duration_days: Optional[int] = None
    strike_recorded: bool = False


class AppealRequest(BaseModel):
    user_id: str = Field(..., description="The author of the content; only they can appeal")
    reason: str = Field(..., min_length=5, description="The member's statement explaining why the decision is wrong")


class AppealResponse(BaseModel):
    appeal_id: str
    decision_id: str
    status: str


class AppealOutcome(str, Enum):
    uphold = "uphold"    # original decision stands
    reverse = "reverse"  # restore content and access, remove the strike


class AppealResolveRequest(BaseModel):
    moderator_id: str
    outcome: AppealOutcome
    note: Optional[str] = None
    same_reviewer_ok: bool = Field(
        False, description="Appeals go to a different reviewer where possible; set true only if nobody else is available")


class AppealResolveResponse(BaseModel):
    appeal_id: str
    decision_id: str
    content_id: str
    outcome: AppealOutcome
    status: Status = Field(..., description="Status the platform should now set on the content")
    access_restored: bool = Field(..., description="True if account actions from this decision were lifted")


class Strike(BaseModel):
    decision_id: str
    action: AccountAction
    duration_days: Optional[int] = None
    created_at: str
    expires_at: str


class UserStanding(BaseModel):
    user_id: str
    confirmed_removals: int = Field(..., description="Content a moderator removed and no appeal reversed")
    active_strikes: int = Field(..., description="Strikes from the last 90 days that were not reversed")
    strikes: list[Strike]
    suggested_next_action: AccountAction = Field(..., description="Usual next step; moderators may depart from it")
    suggested_duration_days: Optional[int] = None
    suggestion_reason: str
    reports_filed_90d: int = Field(..., description="Reports this member filed in the last 90 days")
    reports_dismissed_90d: int = Field(
        ..., description="Of those, reports a moderator dismissed. Knowingly false or retaliatory reporting is a violation")
