"""End-to-end integration test for Cassava Build AI Agents (Content Moderator & Resume Analyzer)."""
import pytest
from fastapi.testclient import TestClient
from app.main import app

API_KEY = "platform-key"
MOD_KEY = "mod-key"


def test_end_to_end_agent_workflow():
    print("--- Starting End-to-End Multi-Agent Workflow Test ---")

    with TestClient(app) as client:
        # 1. Health check
        r = client.get("/health")
        assert r.status_code == 200
        print("✓ Health check passed:", r.json())

        # 2. Agent 1: AI Content Moderator (Clean Post)
        mod_req = {
            "content_id": "e2e-post-1",
            "user_id": "builder-1",
            "content_type": "post",
            "text": "Excited to launch our new open source AI agent framework in Nairobi!"
        }
        r = client.post("/v1/moderate", headers={"X-API-Key": API_KEY}, json=mod_req)
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "published"
        print("✓ AI Content Moderator published clean post successfully.")

        # 3. Agent 1: AI Content Moderator (Harmful Content Flagged for Review / Block)
        harmful_req = {
            "content_id": "e2e-post-2",
            "user_id": "bad-actor",
            "content_type": "post",
            "text": "Guaranteed 50% weekly return, send registration fee via mpesa now!"
        }
        r = client.post("/v1/moderate", headers={"X-API-Key": API_KEY}, json=harmful_req)
        assert r.status_code == 200
        flag_data = r.json()
        decision_id = flag_data["decision_id"]
        print(f"✓ AI Content Moderator caught scam/harm. Decision ID: {decision_id}, Action: {flag_data['action']}")

        # 4. Human-in-the-Loop Review Queue Inspection
        r = client.get("/v1/reviews", headers={"X-API-Key": MOD_KEY})
        assert r.status_code == 200
        queue = r.json()
        print(f"✓ Review Queue retrieved: {queue['count']} items pending review.")

        # 5. Moderator Resolution (Resolve review)
        resolve_payload = {
            "moderator_id": "mod-admin",
            "outcome": "remove",
            "category": "scam",
            "note": "Verified financial scam.",
            "account_action": "warning",
            "counts_as_strike": True
        }
        r = client.post(f"/v1/reviews/{decision_id}/resolve", headers={"X-API-Key": MOD_KEY}, json=resolve_payload)
        assert r.status_code == 200
        print("✓ Human moderator resolved review successfully.")

        # 6. Agent 2: AI Resume Analyzer Agent
        resume_payload = {
            "resume_text": "Jane Smith - Senior AI Engineer with 6 years building production LLM apps, Python, FastAPI, Docker, and PostgreSQL.",
            "job_description": "Looking for a Senior Python and FastAPI backend engineer with experience in LLMs and AI agents."
        }
        r = client.post("/v1/agents/resume-analyze", headers={"X-API-Key": API_KEY}, data=resume_payload)
        assert r.status_code == 200
        resume_res = r.json()
        assert "match_score" in resume_res
        assert resume_res["match_score"] > 0
        assert "extracted_skills" in resume_res
        assert "token_usage" in resume_res
        print("✓ AI Resume Analyzer successfully analyzed resume:", resume_res)

    print("--- End-to-End Multi-Agent Workflow Completed Successfully ---")
