"""Tests for the multi-agent ecosystem (AI Resume Analyzer and AI Content Moderator Agents)."""
import asyncio
from fastapi.testclient import TestClient
from app.main import app
from app.agents.content_moderator import ContentModeratorAgent
from app.schemas import ModerationRequest, ContentType

client = TestClient(app)


def test_resume_analyzer_endpoint():
    response = client.post(
        "/v1/agents/resume-analyze",
        headers={"X-API-Key": "platform-key"},
        data={
            "resume_text": "John Doe - Software Engineer with 5 years of Python and FastAPI experience.",
            "job_description": "Looking for a Python backend developer with FastAPI and AI agent experience."
        }
    )
    assert response.status_code == 200
    data = response.json()
    assert "match_score" in data
    assert "extracted_skills" in data
    assert "strengths" in data
    assert data["match_score"] > 0


def test_content_moderator_agent_module():
    async def run():
        agent = ContentModeratorAgent()
        req = ModerationRequest(
            content_id="agent-test-1",
            user_id="user-1",
            content_type=ContentType.post,
            text="Hello world, this is a clean post."
        )
        res = await agent.moderate(req)
        assert res.status == "published"
        await agent.aclose()
    asyncio.run(run())
