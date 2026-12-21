"""Tier 2: policy reasoner. Sends the written policy + content to an LLM and
parses a structured verdict. Works with any OpenAI-compatible chat endpoint
(vLLM, Ollama, Groq, NVIDIA NIM...). Recommended model: gpt-oss-safeguard-20b.
"""
import json
import re
from dataclasses import dataclass, field

import httpx


@dataclass
class LLMVerdict:
    violation: bool
    confidence: float
    violations: list[dict] = field(default_factory=list)


class LLMError(Exception):
    pass


def build_user_message(text: str, content_type: str, context: str | None, language: str | None, media: list | None = None) -> str | list:
    if not media:
        parts = [f"CONTENT TYPE: {content_type}"]
        if language:
            parts.append(f"LANGUAGE HINT: {language}")
        if context:
            parts.append(f"CONTEXT (not being moderated, for reference only):\n<<<\n{context}\n>>>")
        parts.append(f"CONTENT (moderate this):\n<<<\n{text}\n>>>")
        return "\n\n".join(parts)
    
    # OpenAI multimodal content message format
    content_list = []
    intro = f"CONTENT TYPE: {content_type}"
    if language:
        intro += f"\nLANGUAGE HINT: {language}"
    if context:
        intro += f"\nCONTEXT (not being moderated, for reference only):\n<<<\n{context}\n>>>"
    if text:
        intro += f"\nTEXT CONTENT:\n<<<\n{text}\n>>>"
    content_list.append({"type": "text", "text": intro})

    for m in media:
        if m.media_type == "image":
            content_list.append({
                "type": "image_url",
                "image_url": {"url": m.url}
            })
        elif m.media_type == "video":
            # For OpenAI-compatible video or frame extraction links / video input formats
            content_list.append({
                "type": "image_url",
                "image_url": {"url": m.url}
            })
    return content_list


def parse_verdict(raw: str) -> LLMVerdict:
    """Pull the JSON object out of the model's reply, tolerating code fences or stray text."""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise LLMError(f"No JSON in model output: {raw[:200]!r}")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        raise LLMError(f"Bad JSON from model: {e}") from e

    violation = bool(data.get("violation", False))
    try:
        confidence = float(data.get("confidence", 1.0 if violation else 0.0))
    except (TypeError, ValueError):
        confidence = 1.0 if violation else 0.0
    confidence = max(0.0, min(1.0, confidence))

    violations = []
    for v in data.get("violations") or []:
        if isinstance(v, dict) and v.get("category"):
            violations.append(
                {
                    "category": str(v["category"]),
                    "rule_id": v.get("rule_id"),
                    "explanation": str(v.get("explanation", ""))[:500],
                }
            )
    return LLMVerdict(violation=violation, confidence=confidence, violations=violations)


class PolicyReasoner:
    def __init__(self, base_url, api_key, model, reasoning_effort, timeout_s, policy_text, gemini_api_key=None, gemini_model="gemini-1.5-flash"):
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.policy_text = policy_text
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )
        self.gemini_client = None
        self.gemini_model = gemini_model
        if gemini_api_key:
            self.gemini_client = httpx.AsyncClient(
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                headers={"Authorization": f"Bearer {gemini_api_key}"},
                timeout=timeout_s,
            )

    async def classify(self, text, content_type, context=None, language=None, extra_policy=None, media=None) -> LLMVerdict:
        policy = self.policy_text
        if extra_policy:
            policy += (
                "\n\n## Additional rules for this group\n"
                "These apply on top of the rules above. Use category \"group_rules\" for violations.\n\n"
                + extra_policy
            )
        payload = {
            "model": self.model,
            "messages": [
                # gpt-oss-safeguard expects the policy as the system message.
                {"role": "system", "content": f"{policy}\n\nReasoning: {self.reasoning_effort}"},
                {"role": "user", "content": build_user_message(text, content_type, context, language, media)},
            ],
            "temperature": 0,
        }
        try:
            r = await self._client.post("/chat/completions", json=payload)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"] or ""
        except (httpx.HTTPError, KeyError, IndexError) as e:
            if self.gemini_client:
                try:
                    gemini_payload = payload.copy()
                    gemini_payload["model"] = self.gemini_model
                    r = await self.gemini_client.post("/chat/completions", json=gemini_payload)
                    r.raise_for_status()
                    content = r.json()["choices"][0]["message"]["content"] or ""
                    return parse_verdict(content)
                except Exception as ex:
                    raise LLMError(f"LLM call failed and Gemini fallback failed: {e} | {ex}") from e
            raise LLMError(f"LLM call failed: {e}") from e
        return parse_verdict(content)

    async def aclose(self):
        await self._client.aclose()
        if self.gemini_client:
            await self.gemini_client.aclose()


class MockReasoner:
    """Keyword stand-in so the service runs and tests pass without a GPU.
    Never use in production."""

    _KEYWORDS = {
        "violence": ["i will kill", "coming for you", "i'll hurt"],
        "hate": ["are animals", "should be expelled"],
        "harassment": ["you are ugly", "nobody wants you here"],
        "misinformation": ["bleach cures"],
        "scam": ["registration fee", "pay a fee to apply", "training fee before"],
    }

    async def classify(self, text, content_type, context=None, language=None, extra_policy=None, media=None) -> LLMVerdict:
        low = text.lower()
        if extra_policy and "no self-promotion" in extra_policy.lower() and "buy my" in low:
            return LLMVerdict(True, 0.9, [{"category": "group_rules", "rule_id": "GROUP", "explanation": "Self-promotion not allowed in this group (mock)."}])
        if "[[mock-timeout]]" in low:
            raise LLMError("simulated timeout")
        if "[[mock-borderline]]" in low:
            return LLMVerdict(True, 0.6, [{"category": "harassment", "rule_id": "HR", "explanation": "Borderline (mock)."}])
        for cat, words in self._KEYWORDS.items():
            if any(w in low for w in words):
                return LLMVerdict(True, 0.95, [{"category": cat, "rule_id": None, "explanation": f"Matched {cat} (mock)."}])
        return LLMVerdict(False, 0.02, [])

    async def aclose(self):
        pass
