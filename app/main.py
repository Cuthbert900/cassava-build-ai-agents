"""HTTP API for the Cassava Build AI Content Moderator (AG-01).

Platform endpoints (X-API-Key = platform key)
    POST /v1/moderate                 check new or edited content before it goes live
    POST /v1/reports                  a member reported content -> AI assessment + review queue
    POST /v1/decisions/{id}/appeal    the author appeals a removal or account action (within 30 days)

Moderator endpoints (X-API-Key = moderator key)
    GET  /v1/reviews                  Under Review queue, highest priority first
    GET  /v1/decisions/{id}           one decision with its human reviews
    POST /v1/reviews/{id}/resolve     approve or remove, optionally with an account action (strike)
    GET  /v1/appeals                  appeals queue, oldest first
    POST /v1/appeals/{id}/resolve     uphold or reverse; reversing restores content and lifts strikes
    GET  /v1/users/{user_id}/standing active strikes and the usual next enforcement step
    GET  /v1/content/{content_id}/history   full audit trail for one item
    GET  /v1/stats                    volumes, queue size, how often humans overturn the AI
    POST /v1/admin/reload-policy      reload rules.yaml and group rules without restarting
"""
import hmac
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile

from . import webhook
from .config import settings
from .agents.resume_analyzer import ResumeAnalyzerAgent, ResumeAnalysisResult
from .pipeline import ModerationPipeline
from .schemas import (AppealRequest, AppealResolveRequest, AppealResolveResponse, AppealResponse, ContentType,
                      ModerationRequest, ModerationResponse, Priority, ReportRequest, ResolveRequest,
                      ResolveResponse, Source, UserStanding)
from pydantic import BaseModel
from .store import Conflict, Forbidden, Store


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pipeline = ModerationPipeline(settings)
    app.state.store = Store(settings.db_path, settings.store_content,
                            settings.appeal_window_days, settings.strike_active_days)
    yield
    await app.state.pipeline.aclose()
    app.state.store.close()


import time
from collections import defaultdict

app = FastAPI(title="Cassava Build AI Content Moderator", version="0.2.0", lifespan=lifespan)

_rate_limit_store = defaultdict(list)


def check_rate_limit(user_id: str) -> None:
    now = time.time()
    window = 60.0
    history = _rate_limit_store[user_id]
    history[:] = [t for t in history if now - t < window]
    if len(history) >= settings.rate_limit_rpm:
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Please slow down.")
    history.append(now)


def _check(key: str, allowed: tuple) -> None:
    if not any(hmac.compare_digest(key, k) for k in allowed):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def platform_key(x_api_key: str = Header(default="")) -> None:
    _check(x_api_key, settings.api_keys)


def moderator_key(x_api_key: str = Header(default="")) -> None:
    _check(x_api_key, settings.moderator_api_keys)


class ResumeAnalysisRequest(BaseModel):
    resume_text: str
    job_description: Optional[str] = None


@app.get("/health")
async def health():
    p = app.state.pipeline
    return {"status": "ok", "llm_backend": settings.llm_backend, "auto_block": settings.auto_block,
            "policy_version": p.policy_version}


@app.post("/v1/agents/resume-analyze", dependencies=[Depends(platform_key)])
async def analyze_resume(
    resume_text: Optional[str] = Form(None),
    job_description: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
) -> ResumeAnalysisResult:
    analyzer = ResumeAnalyzerAgent()
    try:
        text = resume_text or ""
        if file:
            content = await file.read()
            text = analyzer.extract_text_from_file(content, file.filename or "resume.txt")
        if not text.strip():
            raise HTTPException(400, "Resume text or document file is required.")
        return await analyzer.analyze(text, job_description)
    finally:
        await analyzer.aclose()


# ---------------- platform ----------------
@app.post("/v1/moderate", response_model=ModerationResponse, dependencies=[Depends(platform_key)])
async def moderate(req: ModerationRequest) -> ModerationResponse:
    check_rate_limit(req.user_id)
    result = await app.state.pipeline.moderate(req)
    app.state.store.record_decision(req, result, Source.edit.value if req.is_edit else Source.submission.value)
    return result


@app.post("/v1/reports", response_model=ModerationResponse, dependencies=[Depends(platform_key)])
async def report(req: ReportRequest) -> ModerationResponse:
    check_rate_limit(req.user_id)
    result = await app.state.pipeline.moderate(req, is_report=True)
    app.state.store.record_decision(req, result, Source.report.value)
    return result


# ---------------- moderators ----------------
@app.get("/v1/reviews", dependencies=[Depends(moderator_key)])
async def review_queue(
    priority: Optional[Priority] = None,
    content_type: Optional[ContentType] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    items = app.state.store.queue(priority.value if priority else None,
                                  content_type.value if content_type else None, limit, offset)
    return {"count": len(items), "items": items}


@app.get("/v1/decisions/{decision_id}", dependencies=[Depends(moderator_key)])
async def get_decision(decision_id: str):
    d = app.state.store.get_decision(decision_id)
    if not d:
        raise HTTPException(404, "Decision not found")
    return d


@app.post("/v1/reviews/{decision_id}/resolve", response_model=ResolveResponse, dependencies=[Depends(moderator_key)])
async def resolve(decision_id: str, body: ResolveRequest, tasks: BackgroundTasks) -> ResolveResponse:
    d = app.state.store.get_decision(decision_id)
    if not d:
        raise HTTPException(404, "Decision not found")
    if d["review_state"] == "superseded":
        raise HTTPException(409, "A newer check exists for this content; resolve that one instead")
    try:
        out = app.state.store.resolve(decision_id, body.moderator_id, body.outcome.value, body.category, body.note,
                                      body.account_action.value, body.duration_days, body.counts_as_strike)
    except Conflict as e:
        raise HTTPException(409, str(e))
    tasks.add_task(webhook.notify, "review_resolved", {**out, "user_id": d["user_id"]})
    return ResolveResponse(**out)


@app.get("/v1/content/{content_id}/history", dependencies=[Depends(moderator_key)])
async def history(content_id: str):
    return {"content_id": content_id, "decisions": app.state.store.history(content_id)}


@app.get("/v1/stats", dependencies=[Depends(moderator_key)])
async def stats():
    return app.state.store.stats()


@app.post("/v1/admin/reload-policy", dependencies=[Depends(moderator_key)])
async def reload_policy():
    app.state.pipeline.reload()
    return {"status": "reloaded"}


# ---------------- appeals (Community Guidelines, "Appeals") ----------------
@app.post("/v1/decisions/{decision_id}/appeal", response_model=AppealResponse, dependencies=[Depends(platform_key)])
async def appeal_decision(decision_id: str, body: AppealRequest) -> AppealResponse:
    try:
        res = app.state.store.record_appeal(decision_id, body.user_id, body.reason)
    except Forbidden as e:
        raise HTTPException(403, str(e))
    except Conflict as e:
        raise HTTPException(409, str(e))
    if not res:
        raise HTTPException(404, "Decision not found")
    return AppealResponse(**res)


@app.get("/v1/appeals", dependencies=[Depends(moderator_key)])
async def appeals_queue(
    status: str = Query("pending", pattern="^(pending|upheld|reversed)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    items = app.state.store.appeals(status, limit, offset)
    return {"count": len(items), "items": items}


@app.post("/v1/appeals/{appeal_id}/resolve", response_model=AppealResolveResponse,
          dependencies=[Depends(moderator_key)])
async def resolve_appeal(appeal_id: str, body: AppealResolveRequest, tasks: BackgroundTasks) -> AppealResolveResponse:
    try:
        out = app.state.store.resolve_appeal(appeal_id, body.moderator_id, body.outcome.value, body.note,
                                             body.same_reviewer_ok)
    except Conflict as e:
        raise HTTPException(409, str(e))
    if not out:
        raise HTTPException(404, "Appeal not found")
    tasks.add_task(webhook.notify, "appeal_resolved", out)
    return AppealResolveResponse(**out)


@app.get("/v1/users/{user_id}/standing", response_model=UserStanding, dependencies=[Depends(moderator_key)])
async def user_standing(user_id: str, category: Optional[str] = None) -> UserStanding:
    """Pass the category being decided to get a severity-aware suggestion (Guidelines v2.0 Table 4.1)."""
    return UserStanding(**app.state.store.user_standing(user_id, category))
