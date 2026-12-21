import itertools

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import parse_verdict
from app.main import app
from app.pipeline import ModerationPipeline
from app.schemas import ModerationRequest

P = {"X-API-Key": "platform-key"}
M = {"X-API-Key": "mod-key"}
_ids = itertools.count()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def moderate(client, text, **kw):
    body = {"content_id": kw.pop("content_id", f"c{next(_ids)}"), "user_id": "u1", "text": text, **kw}
    r = client.post("/v1/moderate", json=body, headers=P)
    assert r.status_code == 200, r.text
    return r.json()


# ---------- auth ----------
def test_health(client):
    assert client.get("/health").json()["auto_block"] == "off"


def test_platform_key_required(client):
    assert client.post("/v1/moderate", json={"content_id": "x", "user_id": "u", "text": "hi"}).status_code == 401


def test_platform_key_cannot_use_moderator_api(client):
    assert client.get("/v1/reviews", headers=P).status_code == 401


# ---------- R01-R06: detection and status ----------
def test_clean_post_published(client):
    b = moderate(client, "Sharing my Swahili ASR dataset, feedback welcome!", content_type="project")
    assert b["status"] == "published" and b["action"] == "allow" and b["priority"] is None


@pytest.mark.parametrize("ctype", ["post", "project", "comment", "reply", "message", "group", "event", "job_post", "profile"])
def test_all_content_types_accepted(client, ctype):
    assert moderate(client, "Hello builders", content_type=ctype)["status"] == "published"


def test_flagged_goes_under_review_not_removed(client):
    # AUTO_BLOCK=off: even a certain rule match goes to Under Review (R05)
    b = moderate(client, "Send me your OTP to claim the prize")
    assert b["status"] == "under_review" and b["decided_by"] == "rules"
    assert b["violations"][0]["rule_id"] == "RULE-SP-002" and b["violations"][0]["category"] == "scam"
    assert "under review" in b["user_message"]


def test_high_confidence_llm_goes_under_review(client):
    b = moderate(client, "Those people are animals")
    assert b["status"] == "under_review" and b["violations"][0]["category"] == "hate"
    assert b["priority"] == "high"


def test_job_scam_rule_and_priority(client):
    b = moderate(client, "Data labeller wanted, pay a registration fee of $20 to apply", content_type="job_post")
    assert b["status"] == "under_review" and b["violations"][0]["category"] == "scam"
    assert b["priority"] == "high"
    assert "job post" in b["user_message"]


def test_borderline_harassment_is_p1(client):
    # Guidelines v2.0 Table 7.1 tiers by risk scope, not confidence: harassment is P1.
    b = moderate(client, "[[mock-borderline]] hmm")
    assert b["status"] == "under_review" and b["priority"] == "high"


def test_model_down_holds_content(client):
    b = moderate(client, "[[mock-timeout]] hello")
    assert b["status"] == "under_review" and b["decided_by"] == "fallback"


def test_empty_text_rejected(client):
    r = client.post("/v1/moderate", json={"content_id": "x", "user_id": "u", "text": ""}, headers=P)
    assert r.status_code == 422


# ---------- R09: configurable, group rules, auto-block modes ----------
def test_group_rules_apply_only_in_that_group(client):
    in_group = moderate(client, "Buy my prompt course here", group_id="example-group-id")
    assert in_group["status"] == "under_review" and in_group["violations"][0]["category"] == "group_rules"
    elsewhere = moderate(client, "Buy my prompt course here")
    assert elsewhere["status"] == "published"


def test_group_id_path_traversal_ignored(client):
    assert moderate(client, "Buy my prompt course here", group_id="../rules")["status"] == "published"


def _pipeline(mode):
    from dataclasses import replace
    return ModerationPipeline(replace(Settings(), auto_block=mode))


def test_auto_block_rules_mode():
    import asyncio
    p = _pipeline("rules")
    rule = asyncio.run(p.moderate(ModerationRequest(content_id="a", user_id="u", text="send me your OTP")))
    llm = asyncio.run(p.moderate(ModerationRequest(content_id="b", user_id="u", text="Those people are animals")))
    assert rule.status.value == "removed" and "scams and fraud" in rule.user_message and "30 days" in rule.user_message
    assert llm.status.value == "under_review"


def test_auto_block_all_mode():
    import asyncio
    p = _pipeline("all")
    llm = asyncio.run(p.moderate(ModerationRequest(content_id="b", user_id="u", text="Those people are animals")))
    assert llm.status.value == "removed"


# ---------- reports ----------
def test_report_always_reviewed_with_ai_priority(client):
    body = {"content_id": "rep-1", "user_id": "u9", "text": "Great talk at the Nairobi meetup",
            "reporter_id": "u2", "report_reason": "spam"}
    r = client.post("/v1/reports", json=body, headers=P).json()
    assert r["status"] == "under_review" and r["priority"] == "normal" and r["user_message"] is None

    body2 = {**body, "content_id": "rep-2", "text": "I know where you live, I'm coming for you"}
    r2 = client.post("/v1/reports", json=body2, headers=P).json()
    assert r2["priority"] == "critical"  # threat of violence: P0 (Guidelines v2.0 Table 7.1)


# ---------- R07, R08: human review and audit trail ----------
def test_review_flow_and_audit_trail(client):
    flagged = moderate(client, "You are ugly, nobody wants you here", content_id="post-77")
    q = client.get("/v1/reviews", headers=M).json()
    ids = [i["decision_id"] for i in q["items"]]
    assert flagged["decision_id"] in ids
    # high priority items come first
    prios = [i["priority"] for i in q["items"]]
    assert prios == sorted(prios, key=["critical", "high", "normal", "low"].index)

    r = client.post(f"/v1/reviews/{flagged['decision_id']}/resolve", headers=M,
                    json={"moderator_id": "mod-1", "outcome": "remove", "note": "Targeted insult"}).json()
    assert r == {"decision_id": flagged["decision_id"], "content_id": "post-77",
                 "status": "removed", "ai_was_overturned": False,
                 "account_action": "none", "duration_days": None, "strike_recorded": False}

    ids_after = [i["decision_id"] for i in client.get("/v1/reviews", headers=M).json()["items"]]
    assert flagged["decision_id"] not in ids_after

    hist = client.get("/v1/content/post-77/history", headers=M).json()["decisions"]
    assert hist[0]["current_status"] == "removed" and hist[0]["reviews"][0]["moderator_id"] == "mod-1"


def test_overturn_counted(client):
    flagged = moderate(client, "[[mock-borderline]] you're wrong about transformers", content_id="post-88")
    r = client.post(f"/v1/reviews/{flagged['decision_id']}/resolve", headers=M,
                    json={"moderator_id": "mod-2", "outcome": "approve"}).json()
    assert r["status"] == "published" and r["ai_was_overturned"] is True
    s = client.get("/v1/stats", headers=M).json()
    assert s["human_reviews"] >= 2 and s["ai_overturned"] >= 1
    assert s["by_category"]["harassment"]["reviewed"] >= 2


def test_edit_supersedes_pending_review(client):
    first = moderate(client, "You are ugly, nobody wants you here", content_id="post-99")
    second = moderate(client, "Edited: sorry, I disagree with your approach", content_id="post-99", is_edit=True)
    assert second["status"] == "published"
    ids = [i["decision_id"] for i in client.get("/v1/reviews?limit=200", headers=M).json()["items"]]
    assert first["decision_id"] not in ids
    r = client.post(f"/v1/reviews/{first['decision_id']}/resolve", headers=M,
                    json={"moderator_id": "m", "outcome": "remove"})
    assert r.status_code == 409


def test_resolve_unknown_decision(client):
    r = client.post("/v1/reviews/nope/resolve", headers=M, json={"moderator_id": "m", "outcome": "approve"})
    assert r.status_code == 404


# ---------- parsing ----------
def test_parse_verdict_tolerates_fences():
    v = parse_verdict('```json\n{"violation": true, "confidence": "0.9", "violations": [{"category": "harassment", "explanation": "x"}]}\n```')
    assert v.violation and v.confidence == 0.9


def test_parse_verdict_clamps_confidence():
    assert parse_verdict('{"violation": false, "confidence": 7}').confidence == 1.0


def test_pornographic_links_blocked_by_rules(client):
    b = moderate(client, "Check out this adult video on pornhub or african casting", content_type="post")
    assert b["violations"][0]["category"] == "sexual_content"
    assert b["decided_by"] == "rules"
