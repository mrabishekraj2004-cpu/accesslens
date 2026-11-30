from __future__ import annotations

import math
import os
from typing import Any

import httpx

from .domain import ModelUsage, RawModelResult
from .services import ProviderRefusal


class OpenAIResponsesProvider:
    """Server-side OpenAI Responses API adapter; disabled until explicitly verified."""

    provider = "openai"
    prompt_revision = "accesslens-grounded-answer-v1"
    endpoint = "https://api.openai.com/v1/responses"

    def __init__(self, api_key: str, model_id: str, *, verified: bool = False) -> None:
        self._api_key = api_key
        self.model_id = model_id
        self.verified = bool(api_key and model_id and verified)

    @classmethod
    def from_env(cls) -> OpenAIResponsesProvider | None:
        api_key = os.environ.get("ACCESSLENS_OPENAI_API_KEY", "")
        model_id = os.environ.get("ACCESSLENS_OPENAI_MODEL", "")
        verified = os.environ.get("ACCESSLENS_LIVE_MODEL_VERIFIED", "").lower() == "true"
        if not api_key or not model_id:
            return None
        return cls(api_key, model_id, verified=verified)

    def count_input_tokens(self, system_instruction: str, untrusted_evidence_json: str) -> int:
        # Conservative byte-based preflight bound, not a provider tokenizer.
        return math.ceil(
            (len(system_instruction.encode("utf-8")) + len(untrusted_evidence_json.encode("utf-8")))
            / 3
        )

    async def generate(
        self,
        system_instruction: str,
        untrusted_evidence_json: str,
        *,
        max_output_tokens: int,
    ) -> RawModelResult:
        schema = {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["answer", "insufficient_evidence", "conflict"],
                },
                "answer_text": {"type": "string"},
                "claims": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "citation_ids": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["text", "citation_ids"],
                        "additionalProperties": False,
                    },
                },
                "citation_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["status", "answer_text", "claims", "citation_ids"],
            "additionalProperties": False,
        }
        request_payload = {
            "model": self.model_id,
            "instructions": system_instruction,
            "input": untrusted_evidence_json,
            "max_output_tokens": max_output_tokens,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "accesslens_grounded_answer",
                    "strict": True,
                    "schema": schema,
                }
            },
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0), follow_redirects=False) as client:
            response = await client.post(
                self.endpoint,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=request_payload,
            )
        if response.status_code >= 400:
            raise RuntimeError("model provider request failed")
        payload: Any = response.json()
        if not isinstance(payload, dict) or payload.get("status") != "completed":
            raise RuntimeError("model provider returned an incomplete response")
        output = payload.get("output")
        if not isinstance(output, list):
            raise RuntimeError("model provider response has no output items")
        text_items: list[str] = []
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            contents = item.get("content")
            if not isinstance(contents, list):
                continue
            for content in contents:
                if not isinstance(content, dict):
                    continue
                if content.get("type") == "refusal":
                    raise ProviderRefusal()
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    text_items.append(content["text"])
        if len(text_items) != 1:
            raise RuntimeError("model provider did not return one structured result")
        usage = payload.get("usage")
        input_tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
        output_tokens = usage.get("output_tokens") if isinstance(usage, dict) else None
        if (
            not isinstance(input_tokens, int)
            or isinstance(input_tokens, bool)
            or not isinstance(output_tokens, int)
            or isinstance(output_tokens, bool)
        ):
            raise RuntimeError("model provider usage data is incomplete")
        return RawModelResult(
            output_json=text_items[0],
            usage=ModelUsage(self.provider, self.model_id, input_tokens, output_tokens),
        )
