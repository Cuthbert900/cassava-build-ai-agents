"""Tests for the multi-agent ecosystem (starting with AI Resume Analyzer Agent)."""
import pytest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_resume_analyzer_endpoint():
    response = client.post(
        "/v1/agents/resume-analyze",
        headers={"X-API-Key": "platform-key"},
        json={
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
