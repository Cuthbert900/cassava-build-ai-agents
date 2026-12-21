"""AI Content Moderator Agent: evaluates posts, comments, group discussions, and media against safety rules using the shared AI layer."""
from __future__ import annotations
from typing import Optional
from ..config import settings
from ..pipeline import ModerationPipeline
from ..schemas import ModerationRequest, ModerationResponse


class ContentModeratorAgent:
    def __init__(self):
        self.pipeline = ModerationPipeline(settings)

    async def moderate(self, req: ModerationRequest, is_report: bool = False) -> ModerationResponse:
        return await self.pipeline.moderate(req, is_report=is_report)

    async def aclose(self):
        await self.pipeline.aclose()
