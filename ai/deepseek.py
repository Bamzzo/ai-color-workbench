"""OpenAI-compatible Chat Completions adapter with strict local validation."""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import random
import threading
import time
import uuid

import httpx
from PIL import Image

from baker.params import (
    ColorParams,
    ParamError,
    strict_json_loads,
    validate_params_document,
)

from app.post_fx import normalize_post_fx
from .post_fx_intent import requested_effects
from .prompts import MAX_INTENT_CHARS, POST_FX_GUIDE, SYSTEM_PROMPT, build_user_message, format_image_stats
from .provider import AIError, AIConfig, Proposal, summary_from_params

LOGGER = logging.getLogger("ai_color.ai")
SHADER_LOGGER = logging.getLogger("uvicorn.error.shader")
MAX_RESPONSE_BYTES = 64 * 1024
MAX_IMAGE_URL_CHARS = 30 * 1024
JPEG_DATA_PREFIX = "data:image/jpeg;base64,"


def _thumbnail_url(value: str | None) -> str | None:
    if not value or len(value) > MAX_IMAGE_URL_CHARS or not value.startswith(JPEG_DATA_PREFIX):
        return None
    try:
        raw = base64.b64decode(value[len(JPEG_DATA_PREFIX):], validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            if image.format == "JPEG" and max(image.size) <= 256:
                image.load()
                return value
    except (binascii.Error, OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


class _ImageUnsupported(Exception):
    pass


def _image_unsupported(detail: str) -> bool:
    detail = detail.lower()
    image_field = any(word in detail for word in ("image", "vision", "modal", "content", "图像", "图片"))
    rejected = any(word in detail for word in ("support", "invalid", "format", "string", "expected", "不支持", "无效"))
    return image_field and rejected


class _Retryable(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _repair_prompt(problem: str) -> str:
    return (
        "上一次输出不是合法的 ColorParams v2 文档（"
        + problem[:200]
        + "）。只返回修正后的 JSON 对象，不要 Markdown 或解释。"
    )


class DeepSeekProvider:
    name = "deepseek"

    def __init__(self, config: AIConfig, transport: httpx.BaseTransport | None = None) -> None:
        self.config = config
        self.name = config.provider
        self.model = config.model
        # Dependency injection for fault-injection tests.
        self._transport = transport

    def generate(
        self,
        intent: str,
        current_params: ColorParams,
        cancel_event: threading.Event | None = None,
        *,
        image_stats: dict | None = None,
        image_data_url: str | None = None,
        post_fx: dict | None = None,
    ) -> Proposal:
        request_id = uuid.uuid4().hex[:10]
        intent = (intent or "").strip()[:MAX_INTENT_CHARS]
        if not intent:
            raise AIError("AI_SCHEMA", "调色描述为空")
        if cancel_event is not None and cancel_event.is_set():
            raise AIError("CANCELLED", "请求已取消")

        deadline = time.monotonic() + self.config.total_timeout_seconds
        stats_text = format_image_stats(image_stats)
        current_fx = normalize_post_fx(post_fx)
        requested, disabled = requested_effects(intent, current_fx)
        with_fx = post_fx is not None or bool(requested)
        user_text = build_user_message(intent, current_params, stats_text)
        if with_fx:
            user_text += "\n当前 post_fx：" + json.dumps(current_fx)
        image_url = _thumbnail_url(image_data_url) if self.config.multimodal else None
        text_messages = [
            {"role": "system", "content": SYSTEM_PROMPT + (POST_FX_GUIDE if with_fx else "")},
            {
                "role": "user",
                "content": user_text,
            },
        ]
        base_messages: list[dict] = text_messages
        if image_url:
            base_messages = [text_messages[0], {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text + "\n请结合附图判断场景与光线。"},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }]
        messages = list(base_messages)
        max_attempts = 1 + self.config.max_retries
        attempt = 0
        repair_used = False

        while attempt < max_attempts:
            attempt += 1
            if cancel_event is not None and cancel_event.is_set():
                raise AIError("CANCELLED", "请求已取消")
            remaining = deadline - time.monotonic()
            if remaining <= 1.0:
                raise AIError("AI_NETWORK", "请求总时限已到")

            started = time.monotonic()
            try:
                content = self._post(messages, remaining, request_id, bool(image_url))
            except _ImageUnsupported:
                image_url = None
                base_messages = text_messages
                messages = list(base_messages)
                # Compatibility fallback gets one text attempt even with retries disabled.
                max_attempts = max(max_attempts, attempt + 1)
                continue
            except _Retryable as exc:
                elapsed = (time.monotonic() - started) * 1000.0
                LOGGER.info(
                    "request_id=%s provider=%s model=%s attempt=%d elapsed_ms=%.1f code=%s",
                    request_id,
                    self.name,
                    self.model,
                    attempt,
                    elapsed,
                    exc.code,
                )
                if attempt >= max_attempts or time.monotonic() >= deadline:
                    raise AIError(exc.code, exc.message) from exc
                self._backoff(attempt, deadline)
                continue

            try:
                params, proposed_fx = self._parse(content)
            except AIError as exc:
                if exc.code != "AI_SCHEMA":
                    raise
                LOGGER.info(
                    "request_id=%s provider=%s attempt=%d validation=%s",
                    request_id,
                    self.name,
                    attempt,
                    exc.code,
                )
                if repair_used or attempt >= max_attempts:
                    raise AIError(
                        "AI_SCHEMA",
                        "模型输出未通过本地 Schema 校验；已保留当前参数",
                    ) from exc
                repair_used = True
                messages = list(base_messages) + [
                    {"role": "assistant", "content": content[:4000]},
                    {"role": "user", "content": _repair_prompt(str(exc))},
                ]
                continue

            LOGGER.info(
                "request_id=%s provider=%s attempt=%d elapsed_ms=%.1f code=OK",
                request_id,
                self.name,
                attempt,
                (time.monotonic() - started) * 1000.0,
            )
            # An online proposal can change only the effects explicitly requested.
            next_fx = dict(current_fx)
            for key in requested:
                if key in disabled:
                    next_fx[key] = 0.0
                elif isinstance(proposed_fx, dict) and key in proposed_fx:
                    next_fx[key] = normalize_post_fx({key: proposed_fx[key]}, current_fx, strict=False)[key]
                else:
                    next_fx[key] = requested[key]
            return Proposal(
                params=params,
                summary=summary_from_params(params),
                source="ai",
                provider=self.name,
                model=self.model,
                image_context="vision" if image_url else "stats" if stats_text else None,
                post_fx=next_fx if with_fx else None,
            )

        raise AIError("AI_SCHEMA", "模型输出未通过校验")

    def _parse(self, content: str) -> tuple[ColorParams, object]:
        if not content or not content.strip():
            raise AIError("AI_SCHEMA", "模型返回空内容")
        try:
            document = strict_json_loads(content.strip())
            effects = document.pop("post_fx", None) if isinstance(document, dict) else None
            return ColorParams.from_dict(validate_params_document(document)), effects
        except ParamError as exc:
            raise AIError("AI_SCHEMA", exc.message) from exc
        except (ValueError, TypeError) as exc:
            raise AIError("AI_SCHEMA", f"参数解析失败: {exc}") from exc

    def _backoff(self, attempt: int, deadline: float) -> None:
        delay = min(2.0 ** (attempt - 1), 2.0) + random.uniform(0.0, 0.25)
        delay = min(delay, max(0.0, deadline - time.monotonic() - 0.2))
        if delay > 0:
            time.sleep(delay)

    def _post(
        self, messages: list[dict], remaining: float, request_id: str, with_image: bool,
        *, token_budget: int = 1200, shader: bool = False,
    ) -> str:
        cfg = self.config
        read_limit = cfg.shader_timeout_seconds if shader else cfg.timeout_seconds
        read_timeout = max(0.1, min(read_limit, remaining))
        connect_timeout = max(1.0, min(cfg.connect_timeout_seconds, remaining))
        pool_timeout = max(0.5, min(cfg.pool_timeout_seconds, remaining))
        timeout = httpx.Timeout(
            connect=connect_timeout,
            read=read_timeout,
            write=read_timeout,
            pool=pool_timeout,
        )
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload: dict = {
            "model": cfg.model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "temperature": cfg.temperature,
            "max_tokens": token_budget,
            "stream": False,
        }
        if cfg.provider == "minimax":
            # MiniMax's documented Chat Completions schema uses a completion
            # budget that includes thinking. The JSON contract is checked locally.
            for key in ("response_format", "max_tokens", "temperature"):
                payload.pop(key)
            payload.update(max_completion_tokens=max(4096, token_budget), reasoning_effort="low")
        url = cfg.base_url + "/chat/completions"
        try:
            with httpx.Client(
                timeout=timeout,
                headers=headers,
                follow_redirects=False,
                transport=self._transport,
                trust_env=cfg.trust_env_proxy,
            ) as client:
                with client.stream("POST", url, json=payload) as response:
                    if response.status_code != 200:
                        snippet = b""
                        for chunk in response.iter_bytes():
                            snippet += chunk
                            if len(snippet) >= 2048:
                                break
                        status = response.status_code
                        if with_image and (
                            status == 415 or status in (400, 422)
                            and _image_unsupported(snippet.decode("utf-8", errors="replace"))
                        ):
                            raise _ImageUnsupported()
                        raise self._status_error(status, b"" if with_image or shader else snippet)

                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise AIError("AI_SCHEMA", "模型响应超过 64 KiB 限制")
        except AIError:
            raise
        except httpx.TimeoutException as exc:
            if shader:
                phase = {
                    httpx.ConnectTimeout: "建立连接", httpx.ReadTimeout: "读取模型响应",
                    httpx.WriteTimeout: "发送请求", httpx.PoolTimeout: "等待连接",
                }.get(type(exc), "等待模型")
                raise _Retryable("SHADER_TIMEOUT", f"{phase}超时（上限 {read_limit:g}s，实际读时限 {read_timeout:.1f}s）") from exc
            raise _Retryable("AI_NETWORK", "网络超时") from exc
        except httpx.NetworkError as exc:
            if shader:
                raise _Retryable("AI_NETWORK", f"模型服务连接失败（{type(exc).__name__}）") from exc
            raise _Retryable("AI_NETWORK", f"网络错误: {exc}") from exc
        except httpx.HTTPError as exc:
            if shader:
                raise _Retryable("AI_NETWORK", f"与模型服务的 HTTP 通信失败（{type(exc).__name__}）") from exc
            raise _Retryable("AI_NETWORK", f"HTTP 客户端错误: {exc}") from exc

        try:
            data = json.loads(bytes(body).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            if shader:
                raise AIError("SHADER_JSON", f"服务响应不是合法 JSON：{exc}") from exc
            raise AIError("AI_SCHEMA", "模型响应不是合法 JSON") from exc
        if cfg.provider == "minimax" and isinstance(data, dict):
            status = data.get("base_resp")
            if isinstance(status, dict) and status.get("status_code") not in (None, 0):
                if with_image and _image_unsupported(str(status.get("status_msg", ""))):
                    raise _ImageUnsupported()
                raise AIError("AI_NETWORK", f"MiniMax 请求失败（状态码 {status['status_code']}）")
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("AI_SCHEMA", "模型响应缺少 choices[0].message.content") from exc
        if not isinstance(content, str):
            raise AIError("AI_SCHEMA", "模型 content 不是字符串")
        if shader:
            finish = choice.get("finish_reason")
            SHADER_LOGGER.info("shader id=%s content_chars=%d finish=%s", request_id, len(content),
                               finish if finish in ("stop", "length", "content_filter") else "other")
            if not content.strip() and finish == "length":
                raise AIError("SHADER_JSON", "模型达到输出预算，未返回 GLSL JSON")
        return content

    @staticmethod
    def _status_error(status: int, body: bytes) -> Exception:
        detail = body.decode("utf-8", errors="replace")[:300]
        if status in (401, 403):
            return AIError("AI_AUTH", f"鉴权失败 (HTTP {status})")
        if status == 429:
            return _Retryable("AI_RATE_LIMIT", "请求过于频繁 (HTTP 429)")
        if status in (408, 425, 500, 502, 503, 504):
            return _Retryable("AI_NETWORK", f"服务暂时不可用 (HTTP {status})")
        return AIError("AI_NETWORK", f"HTTP {status}: {detail}")


__all__ = ["DeepSeekProvider", "SYSTEM_PROMPT"]
