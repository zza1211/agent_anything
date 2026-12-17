"""Small OpenAI-compatible Chat Completions client using only the standard library.

The client sends one non-streaming request and returns the assistant message text.
It deliberately handles only the common ``choices[0].message.content`` response
shape; it is not a general-purpose HTTP or OpenAI SDK.
"""
from __future__ import annotations

import http.client
import json
import math
import socket
import urllib.error
import urllib.parse
import urllib.request

__all__ = ["ModelError", "complete", "MAX_RESPONSE_BYTES"]

MAX_RESPONSE_BYTES = 1024 * 1024
_MAX_URL_CHARS = 4096
_USER_AGENT = "portable-brain-model/1.0"


class ModelError(Exception):
    """A safe, client-facing failure.

    ``kind`` is a stable machine-readable category and ``status`` is an HTTP
    status code when one was received. Messages never include keys, request
    bodies, response bodies, URLs supplied by callers, or server error text.
    """

    def __init__(self, message: str, *, kind: str = "model_error", status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirect targets instead of constructing a second request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_opener():
    # An explicit empty proxy map disables both environment and platform proxies.
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )


def _error(message: str, kind: str, status: int | None = None) -> ModelError:
    return ModelError(message, kind=kind, status=status)


def _endpoint_url(base_url) -> str:
    if not isinstance(base_url, str) or not base_url or len(base_url) > _MAX_URL_CHARS:
        raise _error("模型服务地址无效", "invalid_url")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in base_url):
        raise _error("模型服务地址无效", "invalid_url")
    # Reject empty query/fragment markers too, not just non-empty parsed parts.
    if "?" in base_url or "#" in base_url or "\\" in base_url:
        raise _error("模型服务地址不得包含查询参数或片段", "invalid_url")
    try:
        parsed = urllib.parse.urlsplit(base_url)
        host = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise _error("模型服务地址无效", "invalid_url") from None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not host:
        raise _error("模型服务地址必须使用 http 或 https", "invalid_url")
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise _error("模型服务地址不得内嵌凭证", "invalid_url")
    if parsed.query or parsed.fragment or ";" in parsed.path:
        raise _error("模型服务地址不得包含查询参数或片段", "invalid_url")
    try:
        host.encode("ascii")
    except UnicodeEncodeError:
        raise _error("模型服务地址无效", "invalid_url") from None
    path = parsed.path.rstrip("/") + "/chat/completions"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, path, "", ""))


def _normalise_messages(messages) -> list[dict[str, str]]:
    if not isinstance(messages, (list, tuple)) or not messages:
        raise _error("消息列表不能为空", "invalid_messages")
    result = []
    for message in messages:
        if not isinstance(message, dict):
            raise _error("消息格式无效", "invalid_messages")
        role = message.get("role")
        content = message.get("content")
        if not isinstance(role, str) or not role.strip() or not isinstance(content, str):
            raise _error("消息格式无效", "invalid_messages")
        result.append({"role": role, "content": content})
    return result


def _validate_common(messages, base_url, api_key, model, timeout):
    endpoint = _endpoint_url(base_url)
    clean_messages = _normalise_messages(messages)

    if api_key is None:
        api_key = ""
    if not isinstance(api_key, str):
        raise _error("API 密钥格式无效", "invalid_api_key")
    if api_key != api_key.strip() or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in api_key):
        raise _error("API 密钥格式无效", "invalid_api_key")
    try:
        api_key.encode("latin-1")
    except UnicodeEncodeError:
        raise _error("API 密钥格式无效", "invalid_api_key") from None

    if not isinstance(model, str) or not model.strip() or len(model) > 512:
        raise _error("模型名称无效", "invalid_model")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
        raise _error("模型名称无效", "invalid_model")
    model = model.strip()

    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise _error("超时时间必须是正数", "invalid_timeout")
    try:
        finite = math.isfinite(timeout)
    except (TypeError, OverflowError):
        raise _error("超时时间必须是正数", "invalid_timeout") from None
    if not finite or timeout <= 0:
        raise _error("超时时间必须是正数", "invalid_timeout")
    return endpoint, clean_messages, api_key, model, timeout


def _status_error(status: int) -> ModelError:
    if 300 <= status < 400:
        return _error(f"模型服务返回重定向（HTTP {status}），已拒绝跟随", "redirect", status)
    if status == 204:
        return _error("模型服务返回空响应（HTTP 204）", "empty_response", status)
    if status in {408, 504}:
        return _error(f"模型服务请求超时（HTTP {status}）", "timeout", status)
    if status in {401, 403}:
        return _error(f"模型服务鉴权失败（HTTP {status}）", "auth_error", status)
    if status == 404:
        return _error("模型服务地址或模型不存在（HTTP 404）", "not_found", status)
    if status == 429:
        return _error("模型服务请求受限（HTTP 429）", "rate_limited", status)
    if status in {400, 409, 413, 422}:
        return _error(f"模型服务拒绝了请求（HTTP {status}）", "request_rejected", status)
    if 500 <= status < 600:
        return _error(f"模型服务内部错误（HTTP {status}）", "server_error", status)
    if 200 <= status < 300:
        return _error(f"模型服务返回了未预期的状态码（HTTP {status}）", "unexpected_status", status)
    return _error(f"模型服务返回错误（HTTP {status}）", "http_error", status)


def _raise_http_error(exc: urllib.error.HTTPError) -> None:
    status = exc.code if isinstance(exc.code, int) else None
    try:
        exc.close()
    except Exception:
        pass
    if status is None:
        raise _error("模型服务返回错误", "http_error")
    raise _status_error(status)


def _is_timeout_reason(reason) -> bool:
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return True
    return isinstance(reason, str) and "timed out" in reason.lower()


def _content_from(raw: bytes) -> str:
    try:
        text = bytes(raw).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _error("模型响应不是有效的 UTF-8 文本", "invalid_encoding") from None
    if not text.strip():
        raise _error("模型响应为空", "empty_response")
    try:
        body = json.loads(text)
    except (ValueError, RecursionError):
        raise _error("模型响应不是有效的 JSON", "invalid_json") from None
    if not isinstance(body, dict):
        raise _error("模型响应格式无效", "invalid_response")
    choices = body.get("choices")
    if not isinstance(choices, list):
        raise _error("模型响应缺少 choices", "invalid_response")
    if not choices:
        raise _error("模型响应没有返回结果", "empty_response")
    first = choices[0]
    if not isinstance(first, dict) or not isinstance(first.get("message"), dict):
        raise _error("模型响应格式无效", "invalid_response")
    content = first["message"].get("content")
    if content is None or (isinstance(content, str) and not content.strip()):
        raise _error("模型响应内容为空", "empty_response")
    if not isinstance(content, str):
        raise _error("模型响应内容格式无效", "invalid_response")
    try:
        content.encode("utf-8")
    except UnicodeEncodeError:
        raise _error("模型响应内容格式无效", "invalid_response") from None
    return content


def _request_completion(messages, base_url, api_key, model, timeout, json_output=False) -> str:
    endpoint, clean_messages, api_key, model, timeout = _validate_common(
        messages, base_url, api_key, model, timeout
    )
    try:
        body = {"model": model, "messages": clean_messages, "stream": False}
        if json_output:
            body["response_format"] = {"type": "json_object"}
        payload = json.dumps(
            body,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise _error("请求消息无法编码", "invalid_messages") from None

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "User-Agent": _USER_AGENT,
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    try:
        request = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
    except (TypeError, ValueError):
        raise _error("模型请求无法创建", "invalid_request") from None

    opener = _build_opener()
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        _raise_http_error(exc)
    except urllib.error.URLError as exc:
        if _is_timeout_reason(exc.reason):
            raise _error("模型请求超时", "timeout") from None
        raise _error("模型服务连接失败", "network_error") from None
    except TimeoutError:
        raise _error("模型请求超时", "timeout") from None
    except (OSError, http.client.HTTPException):
        raise _error("模型服务连接失败", "network_error") from None

    try:
        with response as reply:
            status = getattr(reply, "status", None)
            if status is None:
                getcode = getattr(reply, "getcode", None)
                status = getcode() if callable(getcode) else None
            if not isinstance(status, int):
                raise _error("模型响应状态无效", "invalid_response")
            if status != 200:
                raise _status_error(status)
            headers_obj = getattr(reply, "headers", None)
            declared = headers_obj.get("Content-Length") if headers_obj is not None else None
            if isinstance(declared, str) and declared.strip().isdigit():
                if int(declared.strip()) > MAX_RESPONSE_BYTES:
                    raise _error("模型响应过大", "response_too_large")
            raw = reply.read(MAX_RESPONSE_BYTES + 1)
            if not isinstance(raw, (bytes, bytearray)):
                raise _error("模型响应格式无效", "invalid_response")
            if len(raw) > MAX_RESPONSE_BYTES:
                raise _error("模型响应过大", "response_too_large")
    except ModelError:
        raise
    except urllib.error.HTTPError as exc:
        _raise_http_error(exc)
    except urllib.error.URLError as exc:
        if _is_timeout_reason(exc.reason):
            raise _error("模型请求超时", "timeout") from None
        raise _error("模型服务连接失败", "network_error") from None
    except TimeoutError:
        raise _error("模型请求超时", "timeout") from None
    except (OSError, http.client.HTTPException):
        raise _error("模型响应读取失败", "network_error") from None
    return _content_from(raw)


def complete(messages, *, base_url, api_key, model, timeout=60, json_output=False) -> str:
    """Return one assistant message from an OpenAI-compatible endpoint.

    All failures are raised as :class:`ModelError`. Exception chaining is removed
    so underlying HTTP/JSON exceptions cannot retain or display raw response data.
    """
    try:
        return _request_completion(messages, base_url, api_key, model, timeout, json_output)
    except ModelError as exc:
        safe_error = exc
    except TimeoutError:
        safe_error = _error("模型请求超时", "timeout")
    except Exception:
        safe_error = _error("模型调用失败", "unexpected_error")
    safe_error.__cause__ = None
    safe_error.__context__ = None
    safe_error.__suppress_context__ = True
    raise safe_error.with_traceback(None)
