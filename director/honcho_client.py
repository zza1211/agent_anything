"""Self-hosted Honcho v3 HTTP client used by the portable Director.

Only the Python standard library is used.  The client deliberately owns no
queue polling, retry loop, or evidence policy: callers decide when to wait,
retry, and trust a conclusion.  It does make writes retry-safe by checking the
messages already stored in the private event session before/after an
ambiguous message write.

The base URL and bearer token come from ``HONCHO_BASE_URL`` and
``HONCHO_API_KEY``.  The older phase-one ``HONCHO_LAB_KEY`` variable is not
read.  URLs are validated without echoing them in errors; HTTP redirects and
environment/system proxies are disabled.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

__all__ = [
    "Client",
    "HonchoError",
    "HonchoClientError",
    "MAX_RESPONSE_BYTES",
    "MAX_MESSAGE_CHARS",
]

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_MESSAGE_CHARS = 25_000  # honcho-lab default settings.MAX_MESSAGE_SIZE
TIMEOUT_SECONDS = 30
_USER_AGENT = "portable-director-honcho/1.0"
_PAGE_SIZE = 100
_MAX_PAGES = 10_000
_DELETE_CLEANUP_ROUNDS = 3

_WORKSPACE_RE = re.compile(r"aa-chief-[0-9a-f]{32}\Z")
_SESSION_RE = re.compile(r"ev-[0-9a-f]{32}\Z")
_NO_BODY = object()


class HonchoError(ValueError):
    """A safe, client-facing failure.

    ``kind`` is a stable category and ``status`` is an HTTP status when one
    was received.  Messages contain only fixed text, never a URL, a token,
    request content, response body, or an underlying exception's message.
    """

    def __init__(self, message: str, *, kind: str = "honcho_error", status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


# Both names are exported so callers can use either established spelling.
HonchoClientError = HonchoError


def _error(message: str, kind: str, status: int | None = None) -> HonchoError:
    return HonchoError(message, kind=kind, status=status)


def _call_safely(function, *args, **kwargs):
    """Run one public operation and remove every exception chain."""
    try:
        return function(*args, **kwargs)
    except HonchoError as exc:
        safe_error = exc
    except TimeoutError:
        safe_error = _error("Honcho 请求超时", "timeout")
    except Exception:
        safe_error = _error("Honcho 客户端内部错误", "unexpected_error")
    safe_error.__cause__ = None
    safe_error.__context__ = None
    safe_error.__suppress_context__ = True
    raise safe_error.with_traceback(None)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect target instead of issuing a second request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_opener():
    # An explicit empty proxy map disables environment and platform proxies.
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )


def _invalid_url() -> HonchoError:
    return _error("Honcho 服务地址无效", "invalid_url")


def _normalize_base(base) -> str:
    """Validate a base URL and return its canonical form without a /v3 tail."""
    if not isinstance(base, str) or not base or len(base) > 4096:
        raise _invalid_url()
    if "\\" in base or "?" in base or "#" in base:
        raise _invalid_url()
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in base):
        raise _invalid_url()
    try:
        parsed = urllib.parse.urlsplit(base)
        hostname = parsed.hostname
        port = parsed.port
        username = parsed.username
        password = parsed.password
    except (ValueError, TypeError):
        raise _invalid_url() from None
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc or not hostname:
        raise _invalid_url()
    if username is not None or password is not None or "@" in parsed.netloc:
        raise _invalid_url()
    if port is not None and not 1 <= port <= 65535:
        raise _invalid_url()
    if "%" in hostname:
        raise _invalid_url()

    host = hostname.lower()
    ip = None
    if ":" in host:
        try:
            ip = ipaddress.IPv6Address(host)
        except ValueError:
            raise _invalid_url() from None
        host = ip.compressed
    else:
        try:
            ip = ipaddress.ip_address(host)
            host = str(ip)
        except ValueError:
            # A DNS name; IDNA gives the one ASCII form placed in the URL.
            try:
                if host.endswith("."):
                    host = host[:-1]
                host = host.encode("idna").decode("ascii").lower()
            except (UnicodeError, ValueError):
                raise _invalid_url() from None
            if len(host) > 253 or not host:
                raise _invalid_url()
            labels = host.split(".")
            if any(
                not label
                or len(label) > 63
                or label.startswith("-")
                or label.endswith("-")
                or re.fullmatch(r"[a-z0-9_-]+", label) is None
                for label in labels
            ):
                raise _invalid_url()

    loopback = host == "localhost" or (ip is not None and ip.is_loopback)
    if scheme == "http" and not loopback:
        raise _invalid_url()

    path = parsed.path
    if path and not path.startswith("/"):
        raise _invalid_url()
    try:
        path.encode("ascii")
    except UnicodeEncodeError:
        raise _invalid_url() from None
    path = path.rstrip("/")
    # Both ``host`` and ``host/v3`` are accepted; the API tail is added once.
    while path.endswith("/v3"):
        path = path[:-3].rstrip("/")

    host_part = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    netloc = host_part
    if port is not None and port != default_port:
        netloc += f":{port}"
    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def _read_api_key() -> str:
    key = os.environ.get("HONCHO_API_KEY")
    if key is None or key == "":
        return ""
    if not isinstance(key, str):
        raise _error("Honcho API 密钥格式无效", "invalid_api_key")
    if key != key.strip() or any(
        ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in key
    ):
        raise _error("Honcho API 密钥格式无效", "invalid_api_key")
    try:
        key.encode("latin-1")
    except UnicodeEncodeError:
        raise _error("Honcho API 密钥格式无效", "invalid_api_key") from None
    return key


def _require_workspace(workspace) -> str:
    if not isinstance(workspace, str) or _WORKSPACE_RE.fullmatch(workspace) is None:
        raise _error("工作区 ID 格式无效", "invalid_workspace")
    return workspace


def _require_session(session) -> str:
    if not isinstance(session, str) or _SESSION_RE.fullmatch(session) is None:
        raise _error("会话 ID 格式无效", "invalid_session")
    return session


def _require_content(content) -> str:
    if not isinstance(content, str) or len(content) > MAX_MESSAGE_CHARS:
        raise _error("消息内容格式无效", "invalid_content")
    if "\x00" in content:
        raise _error("消息内容格式无效", "invalid_content")
    try:
        content.encode("utf-8")
    except UnicodeEncodeError:
        raise _error("消息内容格式无效", "invalid_content") from None
    return content


def _status_error(status: int | None) -> HonchoError:
    if status is None:
        return _error("Honcho 服务返回错误", "http_error")
    if 300 <= status < 400:
        return _error(
            f"Honcho 服务返回重定向（HTTP {status}），已拒绝跟随",
            "redirect",
            status,
        )
    if status in {401, 403}:
        return _error(f"Honcho 鉴权失败（HTTP {status}）", "auth_error", status)
    if status == 404:
        return _error(f"Honcho 资源不存在（HTTP {status}）", "not_found", status)
    if status == 409:
        return _error(f"Honcho 资源冲突（HTTP {status}）", "conflict", status)
    if status in {408, 504}:
        return _error(f"Honcho 请求超时（HTTP {status}）", "timeout", status)
    if status == 429:
        return _error(f"Honcho 请求受限（HTTP {status}）", "rate_limited", status)
    if status in {400, 413, 422}:
        return _error(f"Honcho 拒绝了请求（HTTP {status}）", "request_rejected", status)
    if 500 <= status < 600:
        return _error(f"Honcho 服务内部错误（HTTP {status}）", "server_error", status)
    if 200 <= status < 300:
        return _error(f"Honcho 返回了未预期的状态码（HTTP {status}）", "unexpected_status", status)
    return _error(f"Honcho 服务返回错误（HTTP {status}）", "http_error", status)


def _is_timeout_reason(reason) -> bool:
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return True
    return isinstance(reason, str) and "timed out" in reason.lower()


def _reject_json_constant(value):
    raise ValueError("invalid JSON constant")


def _close_quietly(reply) -> None:
    close = getattr(reply, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


class Client:
    """Small synchronous Honcho v3 client for app-exclusive memory workspaces."""

    __slots__ = ("base", "_api_key")

    def __init__(self, base=None):
        _call_safely(self._setup, base)

    def _setup(self, base) -> None:
        if base is None:
            base = os.environ.get("HONCHO_BASE_URL")
            if not base:
                raise _error("未配置 Honcho 服务地址（HONCHO_BASE_URL）", "invalid_url")
        self.base = _normalize_base(base)
        self._api_key = _read_api_key()

    def __repr__(self) -> str:
        return f"Client(base={self.base!r})"

    def _url(self, path: str, query: dict | None = None) -> str:
        url = self.base + "/v3" + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        return url

    @staticmethod
    def _object(value, *, empty_kind: str = "empty_response"):
        if value is None:
            raise _error("Honcho 响应为空", empty_kind)
        if not isinstance(value, dict):
            raise _error("Honcho 响应格式无效", "invalid_response")
        return value

    def _send(self, method: str, path: str, payload=_NO_BODY, *, query=None):
        """Send one request and return ``(status, decoded_json_or_None)``."""
        body = None
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": _USER_AGENT,
        }
        if payload is not _NO_BODY:
            try:
                body = json.dumps(
                    payload,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            except (TypeError, ValueError, UnicodeError):
                raise _error("Honcho 请求内容无法编码", "invalid_request") from None
            headers["Content-Type"] = "application/json"
        if self._api_key:
            headers["Authorization"] = "Bearer " + self._api_key

        try:
            request = urllib.request.Request(
                self._url(path, query), data=body, headers=headers, method=method
            )
        except (TypeError, ValueError):
            raise _error("Honcho 请求无法创建", "invalid_request") from None

        opener = _build_opener()
        try:
            reply = opener.open(request, timeout=TIMEOUT_SECONDS)
        except urllib.error.HTTPError as exc:
            status = exc.code if isinstance(exc.code, int) else None
            _close_quietly(exc)
            raise _status_error(status) from None
        except urllib.error.URLError as exc:
            _close_quietly(exc)
            if _is_timeout_reason(exc.reason):
                raise _error("Honcho 请求超时", "timeout") from None
            raise _error("Honcho 服务连接失败", "network_error") from None
        except TimeoutError:
            raise _error("Honcho 请求超时", "timeout") from None
        except (OSError, http.client.HTTPException):
            raise _error("Honcho 服务连接失败", "network_error") from None

        try:
            status = getattr(reply, "status", None)
            if status is None:
                getcode = getattr(reply, "getcode", None)
                status = getcode() if callable(getcode) else None
            if isinstance(status, bool) or not isinstance(status, int):
                raise _error("Honcho 响应状态无效", "invalid_response")
            if not 200 <= status < 300:
                raise _status_error(status)
            if status == 204:
                return status, None

            headers_obj = getattr(reply, "headers", None)
            declared = headers_obj.get("Content-Length") if headers_obj is not None else None
            if isinstance(declared, str) and declared.strip().isdigit():
                if int(declared.strip()) > MAX_RESPONSE_BYTES:
                    raise _error("Honcho 响应过大", "response_too_large")
            try:
                raw = reply.read(MAX_RESPONSE_BYTES + 1)
            except TimeoutError:
                raise _error("Honcho 响应读取超时", "timeout") from None
            except (OSError, http.client.HTTPException):
                raise _error("Honcho 响应读取失败", "network_error") from None
            if not isinstance(raw, (bytes, bytearray)):
                raise _error("Honcho 响应格式无效", "invalid_response")
            if len(raw) > MAX_RESPONSE_BYTES:
                raise _error("Honcho 响应过大", "response_too_large")
            try:
                text = bytes(raw).decode("utf-8-sig")
            except UnicodeDecodeError:
                raise _error("Honcho 响应不是有效的 UTF-8 文本", "invalid_encoding") from None
            if not text.strip():
                return status, None
            try:
                value = json.loads(text, parse_constant=_reject_json_constant)
            except (ValueError, RecursionError):
                raise _error("Honcho 响应不是有效的 JSON", "invalid_json") from None
            return status, value
        finally:
            _close_quietly(reply)

    def _send_json(self, method: str, path: str, payload=_NO_BODY, *, query=None):
        _status, value = self._send(method, path, payload, query=query)
        return value

    def _list_all(self, path: str, body: dict) -> list:
        """Collect every page while preserving the server's order."""
        rows: list = []
        query: dict = {"size": _PAGE_SIZE}
        seen_cursors: set[str] = set()
        for _ in range(_MAX_PAGES):
            page = self._object(self._send_json("POST", path, body, query=query))
            items = page.get("items")
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise _error("Honcho 分页响应格式无效", "invalid_response")
            rows.extend(items)
            if "next_page" in page:
                next_page = page.get("next_page")
                if next_page is None or next_page == "":
                    return rows
                if not isinstance(next_page, str):
                    raise _error("Honcho 分页游标无效", "invalid_response")
                if next_page in seen_cursors:
                    raise _error("Honcho 分页游标重复", "invalid_response")
                seen_cursors.add(next_page)
                query = {"size": _PAGE_SIZE, "cursor": next_page}
                continue

            next_cursor = page.get("next_cursor")
            if isinstance(next_cursor, str) and next_cursor:
                if next_cursor in seen_cursors:
                    raise _error("Honcho 分页游标重复", "invalid_response")
                seen_cursors.add(next_cursor)
                query = {"size": _PAGE_SIZE, "cursor": next_cursor}
                continue
            if not items:
                return rows
            total = page.get("total")
            if isinstance(total, int) and not isinstance(total, bool):
                if len(rows) >= total:
                    return rows
            elif len(items) < _PAGE_SIZE:
                return rows
            # Offset fallback for a page shape without a usable cursor.
            query = {"size": _PAGE_SIZE, "page": int(query.get("page", 1)) + 1}
        raise _error("Honcho 分页结果异常（页数过多）", "invalid_response")

    def ensure(self, workspace):
        """Idempotently create the app workspace and its ``owner`` peer."""
        return _call_safely(self._ensure, workspace)

    def _ensure(self, workspace) -> None:
        workspace = _require_workspace(workspace)
        ws = self._object(
            self._send_json("POST", "/workspaces", {"id": workspace})
        )
        if ws.get("id") != workspace:
            raise _error("Honcho 工作区回执不匹配", "invalid_response")
        peer = self._object(
            self._send_json(
                "POST", f"/workspaces/{workspace}/peers", {"id": "owner"}
            )
        )
        if peer.get("id") != "owner":
            raise _error("Honcho owner 回执不匹配", "invalid_response")
        peer_ws = peer.get("workspace_id")
        if peer_ws is not None and peer_ws != workspace:
            raise _error("Honcho owner 回执不匹配", "invalid_response")

    def _stored_messages(self, workspace: str, session: str) -> list:
        return self._list_all(
            f"/workspaces/{workspace}/sessions/{session}/messages/list", {}
        )

    @staticmethod
    def _matching_message_ids(rows: list, workspace: str, session: str, content: str) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                raise _error("Honcho 消息列表格式无效", "invalid_response")
            message_id = row.get("id")
            if not isinstance(message_id, str) or not message_id:
                raise _error("Honcho 消息列表格式无效", "invalid_response")
            row_ws = row.get("workspace_id")
            if row_ws is not None and row_ws != workspace:
                raise _error("Honcho 消息列表格式无效", "invalid_response")
            if (
                row.get("content") == content
                and row.get("peer_id") == "owner"
                and row.get("session_id") == session
            ):
                if message_id not in seen:
                    seen.add(message_id)
                    found.append(message_id)
        return found

    def _find_existing_message(self, workspace: str, session: str, content: str):
        ids = self._matching_message_ids(
            self._stored_messages(workspace, session), workspace, session, content
        )
        if len(ids) > 1:
            raise _error("会话中存在多条匹配消息，无法安全重试", "ambiguous_message")
        return ids[0] if ids else None

    def write(self, workspace, session, content):
        """Write one owner message into an independent event session.

        Returns the message ID string.  Before posting, messages already in the
        session are checked so a retry after a lost response returns the
        original ID instead of creating a duplicate.  Transport-level writes do
        not retry POSTs here: callers decide when to call ``write`` again.
        """
        return _call_safely(self._write, workspace, session, content)

    def _write(self, workspace, session, content) -> str:
        workspace = _require_workspace(workspace)
        session = _require_session(session)
        content = _require_content(content)
        session_row = self._object(
            self._send_json(
                "POST",
                f"/workspaces/{workspace}/sessions",
                {"id": session, "peers": {"owner": {}}},
            )
        )
        if session_row.get("id") != session:
            raise _error("Honcho 会话回执不匹配", "invalid_response")
        session_ws = session_row.get("workspace_id")
        if session_ws is not None and session_ws != workspace:
            raise _error("Honcho 会话回执不匹配", "invalid_response")
        if session_row.get("is_active") is False:
            raise _error("Honcho 会话未激活", "invalid_response")

        existing = self._find_existing_message(workspace, session, content)
        if existing is not None:
            return existing

        path = f"/workspaces/{workspace}/sessions/{session}/messages"
        try:
            created = self._send_json(
                "POST",
                path,
                {"messages": [{"peer_id": "owner", "content": content}]},
            )
        except HonchoError as exc:
            # A timeout/server error may arrive after the message committed.
            # Check stored messages once; never blindly re-POST the message.
            if exc.kind in {"timeout", "network_error", "server_error"} or exc.status in {408, 504}:
                try:
                    existing = self._find_existing_message(workspace, session, content)
                except HonchoError:
                    existing = None
                if existing is not None:
                    return existing
            raise
        if not isinstance(created, list) or len(created) != 1 or not isinstance(created[0], dict):
            raise _error("Honcho 消息回执不匹配", "invalid_response")
        row = created[0]
        message_id = row.get("id")
        row_ws = row.get("workspace_id")
        if (
            not isinstance(message_id, str)
            or not message_id
            or row.get("content") != content
            or row.get("peer_id") != "owner"
            or row.get("session_id") != session
            or (row_ws is not None and row_ws != workspace)
        ):
            raise _error("Honcho 消息回执不匹配", "invalid_response")
        return message_id

    def queue(self, workspace):
        """Return the raw ``queue/status`` JSON dictionary."""
        return _call_safely(self._queue, workspace)

    def _queue(self, workspace):
        workspace = _require_workspace(workspace)
        value = self._send_json(
            "GET", f"/workspaces/{workspace}/queue/status"
        )
        return self._object(value)

    def dream(self, workspace):
        """Schedule one owner-to-owner omni dream (no waiting)."""
        return _call_safely(self._dream, workspace)

    def _dream(self, workspace) -> None:
        workspace = _require_workspace(workspace)
        self._send_json(
            "POST",
            f"/workspaces/{workspace}/schedule_dream",
            {"observer": "owner", "observed": "owner", "dream_type": "omni"},
        )

    def dreams(self, workspace):
        """Return all dream runs in the server's newest-first order."""
        return _call_safely(self._dreams, workspace)

    def _dreams(self, workspace):
        workspace = _require_workspace(workspace)
        return self._list_all(f"/workspaces/{workspace}/dreams/list", {})

    def conclusions(self, workspace):
        """Collect every current conclusion, following all list pages."""
        return _call_safely(self._conclusions, workspace)

    def _conclusions(self, workspace):
        workspace = _require_workspace(workspace)
        rows = self._list_all(f"/workspaces/{workspace}/conclusions/list", {})
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                raise _error("Honcho 结论格式无效", "invalid_response")
            cid = row.get("id")
            if not isinstance(cid, str) or not cid or cid in seen:
                raise _error("Honcho 结论格式无效", "invalid_response")
            seen.add(cid)
            level = row.get("level")
            if not isinstance(level, str) or not level:
                raise _error("Honcho 结论格式无效", "invalid_response")
            if "source_ids" not in row or not isinstance(row["source_ids"], list):
                raise _error("Honcho 结论格式无效", "invalid_response")
            if any(not isinstance(source, str) or not source for source in row["source_ids"]):
                raise _error("Honcho 结论格式无效", "invalid_response")
            if "source_message_ids" not in row:
                raise _error("Honcho 结论格式无效", "invalid_response")
            source_messages = row["source_message_ids"]
            if source_messages is not None and (
                not isinstance(source_messages, list)
                or any(not isinstance(source, str) or not source for source in source_messages)
            ):
                raise _error("Honcho 结论格式无效", "invalid_response")
        return rows

    def delete(self, workspace):
        """Delete the app-exclusive workspace and verify real inaccessibility.

        Honcho answers a successful workspace DELETE with 202 while a worker
        deletes the data later.  A 202 is therefore *not* success: after it,
        this method checks the workspace list filtered by exact ID. Reading a
        peer card on an absent workspace can still return 200 with null.
        A still-readable workspace returns ``False``.  No sleeps or queue
        waits are performed; the caller decides whether to retry later.
        """
        return _call_safely(self._delete, workspace)

    def _delete_sessions(self, workspace: str) -> None:
        rows = self._list_all(f"/workspaces/{workspace}/sessions/list", {})
        ids: list[str] = []
        seen: set[str] = set()
        for row in rows:
            session_id = row.get("id")
            if not isinstance(session_id, str) or not session_id:
                raise _error("Honcho 会话列表格式无效", "invalid_response")
            if row.get("is_active") is False:
                continue
            if session_id not in seen:
                seen.add(session_id)
                ids.append(session_id)
        for session_id in ids:
            quoted = urllib.parse.quote(session_id, safe="")
            try:
                self._send_json(
                    "DELETE", f"/workspaces/{workspace}/sessions/{quoted}"
                )
            except HonchoError as exc:
                if exc.status == 404:
                    continue
                raise

    def _delete(self, workspace):
        workspace = _require_workspace(workspace)
        base_path = f"/workspaces/{workspace}"
        rounds = 0
        while True:
            try:
                self._send_json("DELETE", base_path)
                break
            except HonchoError as exc:
                if exc.status == 404:
                    return True
                if exc.status == 409 and rounds < _DELETE_CLEANUP_ROUNDS:
                    rounds += 1
                    self._delete_sessions(workspace)
                    continue
                raise

        rows = self._list_all("/workspaces/list", {"filters": {"id": workspace}})
        if any(row.get("id") != workspace for row in rows):
            raise _error("Honcho 工作区过滤回执不匹配", "invalid_response")
        return not rows
