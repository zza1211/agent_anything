"""Offline contract and boundary tests for director.honcho_client.

Every HTTP interaction uses a fake opener.  Nothing here resolves a host,
opens a socket, starts a service, or reads a credential.
"""
import contextlib
import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director import honcho_client as hc  # noqa: E402


WS = "aa-chief-" + "0123456789abcdef" * 2
WS2 = "aa-chief-" + "fedcba9876543210" * 2
SESSION = "ev-" + "0123456789abcdef" * 2
SESSION2 = "ev-" + "fedcba9876543210" * 2
BASE = "http://localhost:8000"
SECRET = "sk-PRIVATE_KEY_SENTINEL"
PRIVATE = "PRIVATE_TEXT_SENTINEL"


def json_response(value, status=200, headers=None):
    return FakeResponse(
        json.dumps(value, ensure_ascii=False).encode("utf-8"),
        status=status,
        headers=headers,
    )


class FakeResponse:
    def __init__(self, body=b"", *, status=200, headers=None, read_error=None):
        self.body = body
        self.status = status
        self.headers = headers or {}
        self.read_error = read_error
        self.read_calls = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    def getcode(self):
        return self.status

    def read(self, amount=-1):
        self.read_calls.append(amount)
        if self.read_error is not None:
            raise self.read_error
        if amount is None or amount < 0:
            return self.body
        return self.body[:amount]

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, handler=None, *, response=None, error=None):
        self.handler = handler
        self.response = response
        self.error = error
        self.calls = []

    def open(self, request, timeout=None):
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        if self.handler is not None:
            result = self.handler(request, len(self.calls) - 1)
            if isinstance(result, BaseException):
                raise result
            return result
        return self.response


def request_info(request):
    parsed = urllib.parse.urlsplit(request.full_url)
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    body = None
    if request.data is not None:
        body = json.loads(request.data.decode("utf-8"))
    return request.get_method(), parsed.path, query, body


@contextlib.contextmanager
def opened(opener, *, base=BASE, api_key="test-key", env_base=BASE, extra_env=None):
    env = {"HONCHO_BASE_URL": env_base}
    if api_key is not None:
        env["HONCHO_API_KEY"] = api_key
    if extra_env:
        env.update(extra_env)
    with patch.dict(os.environ, env, clear=True), patch.object(
        hc, "_build_opener", return_value=opener
    ):
        yield hc.Client(base)


def queue_handler(status=200, value=None):
    def handler(request, index):
        method, path, query, body = request_info(request)
        if method == "GET" and path.endswith(f"/workspaces/{WS}/queue/status"):
            return json_response(
                value
                if value is not None
                else {
                    "total_work_units": 1,
                    "completed_work_units": 1,
                    "failed_work_units": 0,
                    "in_progress_work_units": 0,
                    "pending_work_units": 0,
                    "sessions": {"nested": {"completed_work_units": 1}},
                },
                status=status,
            )
        raise AssertionError(("unexpected request", method, path))

    return handler


class UrlAndConfigurationTests(unittest.TestCase):
    def test_valid_base_urls_normalize_without_v3_tail(self):
        cases = (
            (BASE, BASE),
            (BASE + "/", BASE),
            (BASE + "/v3", BASE),
            (BASE + "/v3/", BASE),
            (BASE + "/prefix/v3/", BASE + "/prefix"),
            (BASE + "/prefix", BASE + "/prefix"),
            ("HTTPS://Example.COM:443/v3/", "https://example.com"),
            ("https://EXAMPLE.test:8443/api/v3/", "https://example.test:8443/api"),
            ("https://localhost/v3", "https://localhost"),
            ("http://127.0.0.1:58163/v3/", "http://127.0.0.1:58163"),
            ("http://127.2.3.4:58163/v3", "http://127.2.3.4:58163"),
            ("http://[::1]:58163/v3", "http://[::1]:58163"),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                with patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(hc.Client(value).base, expected)

    def test_remote_plain_http_credentials_query_fragment_and_bad_urls_are_rejected(self):
        invalid = (
            "",
            3,
            None,
            "ftp://localhost:8000/v3",
            "file:///v3",
            "//localhost:8000/v3",
            "http://example.test:8000/v3",
            "http://127.0.0.1.evil.test:8000/v3",
            "http://localhost:99999/v3",
            "http://localhost:abc/v3",
            "http://user:password@localhost:8000/v3",
            "http://user@localhost:8000/v3",
            "http://@localhost:8000/v3",
            "http://localhost:8000/v3?token=private",
            "http://localhost:8000/v3?",
            "http://localhost:8000/v3#fragment",
            "http://localhost:8000/v3#",
            "http://localhost:8000/v3\n",
            "http://localhost:8000/a b",
            "http://localhost:8000\\v3",
            "http://[::1/v3",
        )
        for value in invalid:
            with self.subTest(value=repr(value)):
                env = {}
                if value is not None:
                    env = {"HONCHO_BASE_URL": "http://localhost:8000/v3?ignored=1"}
                with patch.dict(os.environ, env, clear=True):
                    with self.assertRaises(hc.HonchoError) as caught:
                        hc.Client(None if value is None else value)
                error = caught.exception
                self.assertIsInstance(error, ValueError)
                self.assertEqual(error.kind, "invalid_url")
                self.assertNotIn("password", str(error))
                self.assertNotIn("private", str(error))
                self.assertNotIn("example.test", str(error))
                self.assertIsNone(error.__context__)
                self.assertIsNone(error.__cause__)

    def test_missing_env_base_and_bad_key_are_safe_and_make_no_request(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(hc.HonchoError) as caught:
                hc.Client()
        self.assertEqual(caught.exception.kind, "invalid_url")
        self.assertIn("HONCHO_BASE_URL", str(caught.exception))

        opener = FakeOpener(error=AssertionError("must not request"))
        for key in (" secret", "secret\n", "secret\r\nX: y", "密钥-" + PRIVATE):
            with self.subTest(key=key):
                with patch.dict(
                    os.environ,
                    {"HONCHO_BASE_URL": BASE, "HONCHO_API_KEY": key},
                    clear=True,
                ), patch.object(hc, "_build_opener", return_value=opener):
                    with self.assertRaises(hc.HonchoError) as caught:
                        hc.Client()
                self.assertEqual(caught.exception.kind, "invalid_api_key")
                self.assertNotIn(key, str(caught.exception))
                self.assertEqual(opener.calls, [])

    def test_env_base_and_key_are_used_but_lab_env_is_not(self):
        seen = []

        def handler(request, index):
            seen.append(request)
            return json_response(
                {
                    "total_work_units": 0,
                    "completed_work_units": 0,
                    "failed_work_units": 0,
                    "in_progress_work_units": 0,
                    "pending_work_units": 0,
                }
            )

        opener = FakeOpener(handler)
        env = {
            "HONCHO_BASE_URL": BASE + "/v3/",
            "HONCHO_API_KEY": SECRET,
            "HONCHO_LAB_KEY": "lab-must-not-be-used",
        }
        with patch.dict(os.environ, env, clear=True), patch.object(
            hc, "_build_opener", return_value=opener
        ):
            client = hc.Client()
            self.assertEqual(client.base, BASE)
            self.assertNotIn(SECRET, repr(client))
            self.assertNotIn(SECRET, str(client))
            client.queue(WS)
        request, timeout = opener.calls[0]
        self.assertEqual(request.full_url, f"{BASE}/v3/workspaces/{WS}/queue/status")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + SECRET)
        self.assertEqual(timeout, hc.TIMEOUT_SECONDS)
        self.assertEqual(len(seen), 1)

        env.pop("HONCHO_API_KEY")
        opener = FakeOpener(handler)
        with patch.dict(os.environ, env, clear=True), patch.object(
            hc, "_build_opener", return_value=opener
        ):
            hc.Client().queue(WS)
        self.assertIsNone(opener.calls[0][0].get_header("Authorization"))

    def test_explicit_base_wins_and_request_headers_are_minimal(self):
        opener = FakeOpener(queue_handler())
        with opened(opener, base=BASE + "/api/v3/", env_base="not a url") as client:
            client.queue(WS)
        request, _ = opener.calls[0]
        self.assertEqual(request.full_url, f"{BASE}/api/v3/workspaces/{WS}/queue/status")
        self.assertIsNone(request.data)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(request.get_header("Accept-encoding"), "identity")
        self.assertEqual(request.get_header("User-agent"), hc._USER_AGENT)

    def test_opener_has_no_proxy_and_a_refusing_redirect_handler(self):
        names = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
        old = {name: os.environ.get(name) for name in names}
        try:
            for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
                os.environ[name] = "http://proxy.invalid:9"
            opener = hc._build_opener()
        finally:
            for name, value in old.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        proxies = [h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
        redirects = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertTrue(all(proxy.proxies == {} for proxy in proxies))
        self.assertFalse(any(proxy.proxies for proxy in proxies))
        self.assertEqual(len(redirects), 1)
        self.assertIsInstance(redirects[0], hc._NoRedirectHandler)
        self.assertIsNone(
            redirects[0].redirect_request(None, None, 302, "", {}, "http://redirect.invalid/")
        )


class IdentifierAndContentValidationTests(unittest.TestCase):
    def test_invalid_workspaces_are_rejected_before_any_request(self):
        bad_values = (
            None,
            42,
            "",
            "aa-lab-" + "0" * 32,
            "aa-chief-" + "0" * 31,
            "aa-chief-" + "0" * 33,
            "aa-chief-" + "A" * 32,
            "aa-chief-" + "g" * 32,
            "aa-chief-" + "0" * 32 + "\n",
            "../" + WS,
            WS + "/peers",
        )
        opener = FakeOpener(error=AssertionError("must not request"))
        with opened(opener) as client:
            for bad in bad_values:
                with self.subTest(bad=bad):
                    for call in (
                        lambda: client.ensure(bad),
                        lambda: client.write(bad, SESSION, "x"),
                        lambda: client.queue(bad),
                        lambda: client.dream(bad),
                        lambda: client.dreams(bad),
                        lambda: client.conclusions(bad),
                        lambda: client.delete(bad),
                    ):
                        with self.assertRaises(hc.HonchoError) as caught:
                            call()
                        self.assertEqual(caught.exception.kind, "invalid_workspace")
                        self.assertNotIn("aa-chief", str(caught.exception))
        self.assertEqual(opener.calls, [])

    def test_invalid_sessions_and_content_are_rejected_before_any_request(self):
        opener = FakeOpener(error=AssertionError("must not request"))
        with opened(opener) as client:
            for bad in (
                None,
                3,
                "session",
                "aa-chief-" + "0" * 32,
                "ev-" + "0" * 31,
                "ev-" + "0" * 33,
                "ev-" + "A" * 32,
                "ev-" + "g" * 32,
                "ev-" + "0" * 32 + "\n",
                "../ev-" + "0" * 32,
            ):
                with self.subTest(session=bad):
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.write(WS, bad, "x")
                    self.assertEqual(caught.exception.kind, "invalid_session")
                    self.assertNotIn(str(bad), str(caught.exception))

            for bad in (None, 3, b"body", ["x"], {"x": 1}, "x" * (hc.MAX_MESSAGE_CHARS + 1),
                        "bad\x00text", "bad\ud800text", PRIVATE + "\x00"):
                with self.subTest(content=repr(bad)[:40]):
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.write(WS, SESSION, bad)
                    self.assertEqual(caught.exception.kind, "invalid_content")
                    self.assertNotIn(PRIVATE, str(caught.exception))
        self.assertEqual(opener.calls, [])

    def test_content_boundary_matches_the_honcho_schema(self):
        self.assertEqual(hc._require_content(""), "")
        self.assertEqual(hc._require_content("x" * hc.MAX_MESSAGE_CHARS),
                         "x" * hc.MAX_MESSAGE_CHARS)
        self.assertEqual(hc._require_content("  x\n"), "  x\n")


class EnsureTests(unittest.TestCase):
    def test_ensure_creates_workspace_and_owner_idempotently(self):
        state = {"workspace": 0, "peer": 0}

        def handler(request, index):
            method, path, query, body = request_info(request)
            if method == "POST" and path == "/v3/workspaces":
                state["workspace"] += 1
                return json_response({"id": WS, "uid": "server-uid"}, 201 if state["workspace"] == 1 else 200)
            if method == "POST" and path == f"/v3/workspaces/{WS}/peers":
                state["peer"] += 1
                return json_response({"id": "owner", "workspace_id": WS}, 201 if state["peer"] == 1 else 200)
            raise AssertionError(("unexpected request", method, path))

        opener = FakeOpener(handler)
        with opened(opener) as client:
            self.assertIsNone(client.ensure(WS))
            self.assertIsNone(client.ensure(WS))
        self.assertEqual((state["workspace"], state["peer"]), (2, 2))
        self.assertEqual(len(opener.calls), 4)
        for i, (request, timeout) in enumerate(opener.calls):
            method, path, query, body = request_info(request)
            if i % 2 == 0:
                self.assertEqual((method, path, body), ("POST", "/v3/workspaces", {"id": WS}))
            else:
                self.assertEqual((method, path, body), (
                    "POST", f"/v3/workspaces/{WS}/peers", {"id": "owner"}
                ))
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
            self.assertEqual(timeout, hc.TIMEOUT_SECONDS)

    def test_ensure_rejects_wrong_receipts(self):
        wrong = (
            ({"id": WS2}, {"id": "owner"}),
            ({"id": WS}, {"id": "other"}),
            ({"id": WS}, {"id": "owner", "workspace_id": WS2}),
        )
        for workspace_body, peer_body in wrong:
            with self.subTest(workspace_body=workspace_body, peer_body=peer_body):
                def handler(request, index, wb=workspace_body, pb=peer_body):
                    method, path, query, body = request_info(request)
                    if path == "/v3/workspaces":
                        return json_response(wb, 201)
                    if path.endswith("/peers"):
                        return json_response(pb, 201)
                    raise AssertionError((method, path))

                with opened(FakeOpener(handler)) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.ensure(WS)
                self.assertEqual(caught.exception.kind, "invalid_response")
                self.assertIsNone(caught.exception.__context__)

    def test_ensure_errors_are_safe(self):
        response = FakeResponse(json.dumps({"id": WS}).encode(), status=500)
        opener = FakeOpener(response=response)
        with opened(opener) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.ensure(WS)
        self.assertEqual((caught.exception.kind, caught.exception.status), ("server_error", 500))
        self.assertEqual(len(opener.calls), 1)


class WriteTests(unittest.TestCase):
    @staticmethod
    def write_handler(state, *, short_circuit=False, status=201, raise_error=None,
                      created_override=None, list_override=None):
        def handler(request, index):
            method, path, query, body = request_info(request)
            if method == "POST" and path == f"/v3/workspaces/{WS}/sessions":
                state["session_posts"] = state.get("session_posts", 0) + 1
                return json_response(
                    {"id": SESSION, "workspace_id": WS, "is_active": True},
                    201 if state["session_posts"] == 1 else 200,
                )
            if method == "POST" and path == f"/v3/workspaces/{WS}/sessions/{SESSION}/messages/list":
                state["list_calls"] = state.get("list_calls", 0) + 1
                if list_override is not None:
                    return list_override(state, query)
                if short_circuit or state.get("messages"):
                    items = list(state.get("messages", []))
                    return json_response({"items": items, "total": len(items), "next_cursor": None})
                return json_response({"items": [], "total": 0, "next_cursor": None})
            if method == "POST" and path == f"/v3/workspaces/{WS}/sessions/{SESSION}/messages":
                state["message_posts"] = state.get("message_posts", 0) + 1
                message = {
                    "id": state.get("message_id", "msg-1"),
                    "content": body["messages"][0]["content"],
                    "peer_id": body["messages"][0]["peer_id"],
                    "session_id": SESSION,
                    "workspace_id": WS,
                }
                state.setdefault("messages", []).append(message)
                if raise_error is not None:
                    raise raise_error
                if created_override is not None:
                    return json_response(created_override(message), status)
                return json_response([message], status)
            raise AssertionError(("unexpected request", method, path))

        return handler

    def test_write_creates_session_and_one_owner_message(self):
        state = {}
        opener = FakeOpener(self.write_handler(state))
        with opened(opener) as client:
            message_id = client.write(WS, SESSION, "合成事件：检查交接。")
        self.assertEqual(message_id, "msg-1")
        self.assertEqual(state.get("message_posts"), 1)
        self.assertEqual(len(opener.calls), 3)
        first = request_info(opener.calls[0][0])
        second = request_info(opener.calls[1][0])
        third = request_info(opener.calls[2][0])
        self.assertEqual(first, (
            "POST", f"/v3/workspaces/{WS}/sessions", {},
            {"id": SESSION, "peers": {"owner": {}}},
        ))
        self.assertEqual(second[0], "POST")
        self.assertEqual(second[1], f"/v3/workspaces/{WS}/sessions/{SESSION}/messages/list")
        self.assertEqual(second[2], {"size": ["100"]})
        self.assertEqual(second[3], {})
        self.assertEqual(third[0], "POST")
        self.assertEqual(third[1], f"/v3/workspaces/{WS}/sessions/{SESSION}/messages")
        self.assertEqual(third[3], {
            "messages": [{"peer_id": "owner", "content": "合成事件：检查交接。"}]
        })

    def test_retry_finds_stored_message_without_posting_again(self):
        state = {"messages": [{
            "id": "msg-existing",
            "content": "同一事件",
            "peer_id": "owner",
            "session_id": SESSION,
            "workspace_id": WS,
        }]}
        opener = FakeOpener(self.write_handler(state))
        with opened(opener) as client:
            self.assertEqual(client.write(WS, SESSION, "同一事件"), "msg-existing")
        self.assertEqual(state.get("message_posts", 0), 0)
        self.assertEqual(state.get("list_calls"), 1)

    def test_other_peer_session_and_content_are_not_matches_but_duplicate_owner_matches_fail(self):
        state = {"messages": [
            {"id": "other-peer", "content": "same", "peer_id": "worker", "session_id": SESSION},
            {"id": "other-session", "content": "same", "peer_id": "owner", "session_id": SESSION2},
            {"id": "other-content", "content": "different", "peer_id": "owner", "session_id": SESSION},
        ]}
        opener = FakeOpener(self.write_handler(state))
        with opened(opener) as client:
            self.assertEqual(client.write(WS, SESSION, "same"), "msg-1")
        self.assertEqual(state.get("message_posts"), 1)

        state = {"messages": [
            {"id": "one", "content": "same", "peer_id": "owner", "session_id": SESSION},
            {"id": "two", "content": "same", "peer_id": "owner", "session_id": SESSION},
        ]}
        opener = FakeOpener(self.write_handler(state))
        with opened(opener) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.write(WS, SESSION, "same")
        self.assertEqual(caught.exception.kind, "ambiguous_message")
        self.assertEqual(state.get("message_posts", 0), 0)

    def test_ambiguous_post_is_reconciled_from_stored_messages_once(self):
        state = {}

        def fail_after_store(request, index):
            method, path, query, body = request_info(request)
            response = self.write_handler(state)(request, index)
            state["message_posts"] = state.get("message_posts", 0)
            # write_handler already stored and appended the message; replace its receipt.
            if method == "POST" and path.endswith("/messages"):
                return FakeResponse(b"", status=500)
            return response

        opener = FakeOpener(fail_after_store)
        with opened(opener) as client:
            self.assertEqual(client.write(WS, SESSION, "ambiguous"), "msg-1")
        self.assertEqual(state.get("message_posts"), 1)
        # session POST, preflight list, message POST (500), verification list.
        self.assertEqual(state.get("list_calls"), 2)
        self.assertEqual(len(opener.calls), 4)

    def test_timeout_is_reconciled_but_a_definitive_422_is_not(self):
        state = {}
        opener = FakeOpener(self.write_handler(state, raise_error=TimeoutError(PRIVATE)))
        with opened(opener) as client:
            self.assertEqual(client.write(WS, SESSION, "timeout"), "msg-1")
        self.assertEqual(state.get("message_posts"), 1)
        self.assertEqual(state.get("list_calls"), 2)

        state = {}

        def reject(request, index):
            if request.get_method() == "POST" and request_info(request)[1].endswith("/messages"):
                return FakeResponse(b'{"detail":"' + PRIVATE.encode() + b'"}', status=422)
            return self.write_handler(state)(request, index)

        opener = FakeOpener(reject)
        with opened(opener) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.write(WS, SESSION, "rejected")
        self.assertEqual((caught.exception.kind, caught.exception.status),
                         ("request_rejected", 422))
        self.assertNotIn(PRIVATE, str(caught.exception))
        self.assertEqual(state.get("list_calls"), 1)

    def test_server_error_without_stored_message_is_raised_without_reposting(self):
        state = {}

        def handler(request, index):
            method, path, query, body = request_info(request)
            if method == "POST" and path.endswith("/messages"):
                state["message_posts"] = state.get("message_posts", 0) + 1
                return FakeResponse(b'{"detail":"' + PRIVATE.encode() + b'"}', status=500)
            return self.write_handler(state)(request, index)

        opener = FakeOpener(handler)
        with opened(opener) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.write(WS, SESSION, "not stored")
        self.assertEqual((caught.exception.kind, caught.exception.status), ("server_error", 500))
        self.assertEqual(state.get("message_posts"), 1)
        self.assertEqual(state.get("list_calls"), 2)

    def test_message_receipt_mismatch_is_rejected(self):
        changes = (
            lambda row: None,
            lambda row: [],
            lambda row: [row, row],
            lambda row: [dict(row, id="")],
            lambda row: [dict(row, id=42)],
            lambda row: [dict(row, content="wrong")],
            lambda row: [dict(row, peer_id="worker")],
            lambda row: [dict(row, session_id=SESSION2)],
            lambda row: [dict(row, workspace_id=WS2)],
            lambda row: [{key: value for key, value in row.items() if key != "id"}],
        )
        for change in changes:
            with self.subTest(change=change.__code__.co_firstlineno):
                state = {}
                opener = FakeOpener(self.write_handler(state, created_override=change))
                with opened(opener) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.write(WS, SESSION, "receipt")
                self.assertEqual(caught.exception.kind, "invalid_response")
                self.assertNotIn("receipt", str(caught.exception))

    def test_bad_session_receipt_and_message_receipt_shape_are_safe(self):
        def session_bad(request, index):
            method, path, query, body = request_info(request)
            if path.endswith("/sessions"):
                return json_response({"id": SESSION2}, 201)
            raise AssertionError((method, path))

        with opened(FakeOpener(session_bad)) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.write(WS, SESSION, "x")
        self.assertEqual(caught.exception.kind, "invalid_response")


class QueueAndDreamTests(unittest.TestCase):
    def test_queue_returns_the_raw_dictionary_without_normalizing(self):
        original = {
            "total_work_units": 2,
            "completed_work_units": 1,
            "failed_work_units": 0,
            "in_progress_work_units": 0,
            "pending_work_units": 1,
            "sessions": {"s-1": {"custom_extra": ["kept"]}},
            "future_field": {"ignored_by_client": True},
        }
        opener = FakeOpener(queue_handler(value=original))
        with opened(opener) as client:
            self.assertEqual(client.queue(WS), original)
        request, _ = opener.calls[0]
        method, path, query, body = request_info(request)
        self.assertEqual((method, path, body), (
            "GET", f"/v3/workspaces/{WS}/queue/status", None
        ))

    def test_queue_rejects_non_dictionary_and_empty_responses(self):
        for response in (FakeResponse(b"[]"), FakeResponse(b""), FakeResponse(b"null")):
            with self.subTest(body=response.body):
                with opened(FakeOpener(response=response)) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.queue(WS)
                self.assertIn(caught.exception.kind, ("invalid_response", "empty_response"))

    def test_dream_schedules_owner_omni_without_waiting(self):
        opener = FakeOpener(lambda request, index: FakeResponse(b"", status=204))
        with opened(opener) as client:
            self.assertIsNone(client.dream(WS))
        self.assertEqual(len(opener.calls), 1)
        method, path, query, body = request_info(opener.calls[0][0])
        self.assertEqual((method, path, query, body), (
            "POST", f"/v3/workspaces/{WS}/schedule_dream", {},
            {"observer": "owner", "observed": "owner", "dream_type": "omni"},
        ))

    def test_dreams_follow_cursor_pages_and_keep_newest_first_order(self):
        def handler(request, index):
            method, path, query, body = request_info(request)
            self.assertEqual((method, path, body), (
                "POST", f"/v3/workspaces/{WS}/dreams/list", {}
            ))
            if "cursor" not in query:
                return json_response({
                    "items": [{"id": "d3", "status": "completed"},
                              {"id": "d2", "status": "failed"}],
                    "total": 3,
                    "next_cursor": "opaque+cursor/==",
                })
            self.assertEqual(query.get("cursor"), ["opaque+cursor/=="])
            return json_response({"items": [{"id": "d1", "status": "completed"}],
                                  "total": None, "next_page": None})

        opener = FakeOpener(handler)
        with opened(opener) as client:
            rows = client.dreams(WS)
        self.assertEqual([row["id"] for row in rows], ["d3", "d2", "d1"])
        self.assertEqual([request_info(call[0])[2]["size"] for call in opener.calls],
                         [["100"], ["100"]])
        self.assertEqual(len(opener.calls), 2)

    def test_dreams_fall_back_to_offset_pages_without_a_cursor(self):
        def handler(request, index):
            method, path, query, body = request_info(request)
            if index == 0:
                self.assertEqual(query, {"size": ["100"]})
                return json_response({"items": [{"id": "d2"}], "total": 2})
            self.assertEqual(query, {"size": ["100"], "page": ["2"]})
            return json_response({"items": [{"id": "d1"}], "total": 2})

        with opened(FakeOpener(handler)) as client:
            self.assertEqual([row["id"] for row in client.dreams(WS)], ["d2", "d1"])

    def test_repeated_cursor_is_rejected(self):
        def handler(request, index):
            method, path, query, body = request_info(request)
            if "cursor" not in query:
                return json_response({"items": [{"id": "d1"}], "total": 2,
                                      "next_cursor": "same"})
            return json_response({"items": [], "total": 1, "next_cursor": "same"})

        with opened(FakeOpener(handler)) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.dreams(WS)
        self.assertEqual(caught.exception.kind, "invalid_response")


class ConclusionTests(unittest.TestCase):
    @staticmethod
    def conclusion(cid, level="explicit", source_ids=None, source_message_ids=None):
        return {
            "id": cid,
            "content": "结论-" + cid,
            "observer_id": "owner",
            "observed_id": "owner",
            "session_id": SESSION,
            "level": level,
            "source_ids": [] if source_ids is None else source_ids,
            "source_message_ids": source_message_ids,
            "times_derived": 1,
            "created_at": "2026-12-18T00:00:00Z",
        }

    def test_conclusions_collect_all_pages_and_keep_provenance_fields(self):
        first = [
            self.conclusion("c3", "inductive", ["c1", "c2"], None),
            self.conclusion("c2", "deductive", ["c1"], None),
        ]
        second = [self.conclusion("c1", "explicit", [], ["msg-1", "msg-2"])]

        def handler(request, index):
            method, path, query, body = request_info(request)
            self.assertEqual((method, path, body), (
                "POST", f"/v3/workspaces/{WS}/conclusions/list", {}
            ))
            if "cursor" not in query:
                self.assertEqual(query, {"size": ["100"]})
                return json_response({"items": first, "total": 3,
                                      "next_cursor": "next-conclusion-page"})
            self.assertEqual(query, {"size": ["100"],
                                     "cursor": ["next-conclusion-page"]})
            return json_response({"items": second, "total": None, "next_page": None})

        opener = FakeOpener(handler)
        with opened(opener) as client:
            rows = client.conclusions(WS)
        self.assertEqual(rows, first + second)
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id["c3"]["source_ids"], ["c1", "c2"])
        self.assertIsNone(by_id["c3"]["source_message_ids"])
        self.assertEqual(by_id["c1"]["source_message_ids"], ["msg-1", "msg-2"])
        self.assertEqual(by_id["c1"]["level"], "explicit")
        self.assertEqual(len(opener.calls), 2)

    def test_conclusions_reject_missing_or_malformed_provenance_and_duplicate_ids(self):
        base = self.conclusion("c1", "explicit", [], ["m1"])
        missing_source_messages = dict(base)
        missing_source_messages.pop("source_message_ids")
        missing_level = dict(base)
        missing_level.pop("level")
        missing_source_ids = dict(base)
        missing_source_ids.pop("source_ids")
        bad_source_ids_null = dict(base, source_ids=None)
        bad_source_ids_member = dict(base, source_ids=[""])
        bad_source_messages_type = dict(base, source_message_ids="m1")
        bad_source_messages_member = dict(base, source_message_ids=[""])
        bad_level = dict(base, level="")
        cases = (
            [missing_source_messages],
            [missing_level],
            [missing_source_ids],
            [bad_source_ids_null],
            [bad_source_ids_member],
            [bad_source_messages_type],
            [bad_source_messages_member],
            [bad_level],
            [base, base],
        )
        for rows in cases:
            with self.subTest(rows=rows):
                with opened(FakeOpener(lambda request, index, rows=rows: json_response({
                    "items": rows, "total": len(rows), "next_cursor": None
                }))) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.conclusions(WS)
                self.assertEqual(caught.exception.kind, "invalid_response")
                self.assertNotIn(PRIVATE, str(caught.exception))

    def test_conclusions_accept_null_source_messages_for_derived_rows(self):
        rows = [
            self.conclusion("d1", "deductive", ["e1"], None),
            self.conclusion("i1", "inductive", ["e1", "d1"], None),
        ]
        with opened(FakeOpener(lambda request, index: json_response({
            "items": rows, "total": 2, "next_cursor": None
        }))) as client:
            self.assertEqual(client.conclusions(WS), rows)


class DeleteTests(unittest.TestCase):
    def test_delete_404_is_idempotent_success_without_probe(self):
        opener = FakeOpener(lambda request, index: FakeResponse(
            json.dumps({"detail": PRIVATE}).encode(), status=404
        ))
        with opened(opener) as client:
            self.assertIs(client.delete(WS), True)
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(request_info(opener.calls[0][0])[:2],
                         ("DELETE", f"/v3/workspaces/{WS}"))

    def test_delete_202_only_scheduled_returns_false_while_still_accessible(self):
        def handler(request, index):
            method, path, query, body = request_info(request)
            if (method, path) == ("DELETE", f"/v3/workspaces/{WS}"):
                return json_response({"message": "Workspace deletion accepted"}, 202)
            if (method, path) == ("POST", "/v3/workspaces/list"):
                self.assertEqual(body, {"filters":{"id":WS}})
                return json_response({"items":[{"id":WS}]})
            raise AssertionError((method, path))

        opener = FakeOpener(handler)
        with opened(opener) as client:
            self.assertIs(client.delete(WS), False)
        self.assertEqual([request_info(call[0])[:2] for call in opener.calls], [
            ("DELETE", f"/v3/workspaces/{WS}"),
            ("POST", "/v3/workspaces/list"),
        ])

    def test_delete_202_returns_true_after_filtered_list_empty(self):
        def handler(request, index):
            method, path, query, body = request_info(request)
            if (method, path) == ("DELETE", f"/v3/workspaces/{WS}"):
                return json_response({"message": "Workspace deletion accepted"}, 202)
            if (method, path) == ("POST", "/v3/workspaces/list"):
                return json_response({"items":[]})
            raise AssertionError((method, path))

        opener = FakeOpener(handler)
        with opened(opener) as client:
            self.assertIs(client.delete(WS), True)
        self.assertEqual(len(opener.calls), 2)

    def test_delete_cleans_active_sessions_on_conflict_then_verifies(self):
        state = {"workspace_delete": 0, "deleted": []}

        def handler(request, index):
            method, path, query, body = request_info(request)
            if (method, path) == ("DELETE", f"/v3/workspaces/{WS}"):
                state["workspace_delete"] += 1
                if state["workspace_delete"] == 1:
                    return FakeResponse(b'{"detail":"active sessions"}', status=409)
                return json_response({"message": "Workspace deletion accepted"}, 202)
            if (method, path) == (
                "POST", f"/v3/workspaces/{WS}/sessions/list"
            ):
                self.assertEqual(body, {})
                return json_response({"items": [
                    {"id": "ev-session-a", "is_active": True},
                    {"id": "ev-session-b", "is_active": True},
                    {"id": "ev-session-old", "is_active": False},
                ], "total": 3, "next_cursor": None})
            if method == "DELETE" and path.startswith(f"/v3/workspaces/{WS}/sessions/"):
                state["deleted"].append(path.rsplit("/", 1)[-1])
                if path.endswith("/ev-session-b"):
                    return FakeResponse(b'{"detail":"already gone"}', status=404)
                return json_response({"message": "Session deleted successfully"}, 202)
            if (method, path) == ("POST", "/v3/workspaces/list"):
                return json_response({"items":[]})
            raise AssertionError((method, path))

        opener = FakeOpener(handler)
        with opened(opener) as client:
            self.assertIs(client.delete(WS), True)
        self.assertEqual(state["workspace_delete"], 2)
        self.assertEqual(state["deleted"], ["ev-session-a", "ev-session-b"])
        self.assertEqual([request_info(call[0])[0] for call in opener.calls], [
            "DELETE", "POST", "DELETE", "DELETE", "DELETE", "POST"
        ])

    def test_repeated_409_cleanup_is_bounded_and_safe(self):
        state = {"workspace_delete": 0, "list_calls": 0}

        def handler(request, index):
            method, path, query, body = request_info(request)
            if method == "DELETE" and path == f"/v3/workspaces/{WS}":
                state["workspace_delete"] += 1
                return FakeResponse(b'{"detail":"' + PRIVATE.encode() + b'"}', status=409)
            if method == "POST" and path == f"/v3/workspaces/{WS}/sessions/list":
                state["list_calls"] += 1
                return json_response({"items": [], "total": 0, "next_cursor": None})
            raise AssertionError((method, path))

        with opened(FakeOpener(handler)) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.delete(WS)
        self.assertEqual((caught.exception.kind, caught.exception.status), ("conflict", 409))
        self.assertEqual(state["workspace_delete"], hc._DELETE_CLEANUP_ROUNDS + 1)
        self.assertEqual(state["list_calls"], hc._DELETE_CLEANUP_ROUNDS)
        self.assertNotIn(PRIVATE, str(caught.exception))

    def test_failed_accessibility_probe_raises_instead_of_claiming_success(self):
        def handler(request, index):
            method, path, query, body = request_info(request)
            if method == "DELETE" and path == f"/v3/workspaces/{WS}":
                return json_response({"message": "Workspace deletion accepted"}, 202)
            if method == "POST" and path == "/v3/workspaces/list":
                return FakeResponse(b'{"detail":"' + PRIVATE.encode() + b'"}', status=500)
            raise AssertionError((method, path))

        with opened(FakeOpener(handler)) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.delete(WS)
        self.assertEqual((caught.exception.kind, caught.exception.status), ("server_error", 500))
        self.assertNotIn(PRIVATE, str(caught.exception))


class ErrorAndTransportSecurityTests(unittest.TestCase):
    def assert_clean(self, error, kind, status=None):
        self.assertIsInstance(error, hc.HonchoError)
        self.assertIsInstance(error, ValueError)
        self.assertEqual(error.kind, kind)
        self.assertEqual(error.status, status)
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        self.assertTrue(error.__suppress_context__)
        for text in (str(error), repr(error), repr(error.args)):
            self.assertNotIn(PRIVATE, text)
            self.assertNotIn(SECRET, text)
            self.assertNotIn("localhost:8000", text)
            self.assertNotIn("redirect.invalid", text)

    def test_http_status_errors_use_only_safe_numbers_and_close_the_response(self):
        groups = {
            "redirect": (301, 302, 307, 308),
            "auth_error": (401, 403),
            "not_found": (404,),
            "conflict": (409,),
            "timeout": (408, 504),
            "rate_limited": (429,),
            "request_rejected": (400, 413, 422),
            "server_error": (500, 502, 503),
            "http_error": (418,),
        }
        for kind, codes in groups.items():
            for code in codes:
                with self.subTest(kind=kind, code=code):
                    error = urllib.error.HTTPError(
                        f"{BASE}/v3/workspaces/{WS}/queue/status?token={PRIVATE}",
                        code,
                        PRIVATE,
                        {"Location": "http://redirect.invalid/next"},
                        io.BytesIO(("raw " + PRIVATE).encode()),
                    )
                    opener = FakeOpener(error=error)
                    with opened(opener, api_key=SECRET) as client:
                        with self.assertRaises(hc.HonchoError) as caught:
                            client.queue(WS)
                    self.assert_clean(caught.exception, kind, code)
                    self.assertIn(str(code), str(caught.exception))
                    self.assertEqual(len(opener.calls), 1)
                    self.assertTrue(error.fp.closed)

    def test_redirect_response_object_is_not_followed(self):
        response = json_response({"location": "http://redirect.invalid/next",
                                  "detail": PRIVATE}, 302)
        opener = FakeOpener(response=response)
        with opened(opener) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.queue(WS)
        self.assert_clean(caught.exception, "redirect", 302)
        self.assertEqual(len(opener.calls), 1)
        self.assertTrue(response.closed)

    def test_network_timeout_and_underlying_text_are_sanitized(self):
        failures = (
            (TimeoutError(PRIVATE), "timeout"),
            (urllib.error.URLError(TimeoutError(PRIVATE)), "timeout"),
            (urllib.error.URLError("timed out " + PRIVATE), "timeout"),
            (urllib.error.URLError(PRIVATE), "network_error"),
            (OSError(PRIVATE), "network_error"),
            (hc.http.client.HTTPException(PRIVATE), "network_error"),
        )
        for raised, kind in failures:
            with self.subTest(kind=kind, raised=type(raised).__name__):
                with opened(FakeOpener(error=raised)) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.queue(WS)
                self.assert_clean(caught.exception, kind)

    def test_response_read_failures_are_sanitized_and_close_response(self):
        for read_error, kind in (
            (TimeoutError(PRIVATE), "timeout"),
            (OSError(PRIVATE), "network_error"),
            (hc.http.client.IncompleteRead(b"part " + PRIVATE.encode()), "network_error"),
        ):
            with self.subTest(kind=kind):
                response = FakeResponse(b'{"x": 1}', read_error=read_error)
                with opened(FakeOpener(response=response)) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.queue(WS)
                self.assert_clean(caught.exception, kind)
                self.assertTrue(response.closed)

    def test_malformed_json_body_is_rejected_without_echoing_it(self):
        cases = (
            (FakeResponse(b""), "empty_response"),
            (FakeResponse(b" \r\n\t"), "empty_response"),
            (FakeResponse(b"\xff\xfe" + PRIVATE.encode()), "invalid_encoding"),
            (FakeResponse(b"<html>" + PRIVATE.encode() + b"</html>"), "invalid_json"),
            (FakeResponse(b"{broken " + PRIVATE.encode()), "invalid_json"),
            (FakeResponse(b'{"a": NaN}'), "invalid_json"),
            (FakeResponse(b"[]"), "invalid_response"),
            (FakeResponse(b"null"), "empty_response"),
        )
        for response, kind in cases:
            with self.subTest(kind=kind, body=response.body[:20]):
                with opened(FakeOpener(response=response)) as client:
                    with self.assertRaises(hc.HonchoError) as caught:
                        client.queue(WS)
                self.assertEqual(caught.exception.kind, kind)
                for text in (str(caught.exception), repr(caught.exception)):
                    self.assertNotIn(PRIVATE, text)
                    self.assertNotIn("html", text.lower())
                self.assertIsNone(caught.exception.__context__)
                self.assertIsNone(caught.exception.__cause__)

    def test_response_size_caps_follow_declared_and_actual_sizes(self):
        old_limit = hc.MAX_RESPONSE_BYTES
        try:
            hc.MAX_RESPONSE_BYTES = 64
            response = FakeResponse(b'{"x":1}', headers={"Content-Length": "65"})
            with opened(FakeOpener(response=response)) as client:
                with self.assertRaises(hc.HonchoError) as caught:
                    client.queue(WS)
            self.assertEqual(caught.exception.kind, "response_too_large")
            self.assertEqual(response.read_calls, [])

            response = FakeResponse(b"x" * 65)
            with opened(FakeOpener(response=response)) as client:
                with self.assertRaises(hc.HonchoError) as caught:
                    client.queue(WS)
            self.assertEqual(caught.exception.kind, "response_too_large")
            self.assertEqual(response.read_calls, [65])
            self.assertTrue(response.closed)

            response = FakeResponse(b"[]", headers={"Content-Length": "not-a-number"})
            with opened(FakeOpener(response=response)) as client:
                with self.assertRaises(hc.HonchoError) as caught:
                    client.queue(WS)
            self.assertNotEqual(caught.exception.kind, "response_too_large")
        finally:
            hc.MAX_RESPONSE_BYTES = old_limit

    def test_unexpected_internal_failure_becomes_an_unlinked_safe_error(self):
        opener = FakeOpener()
        opener.open = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError(PRIVATE))
        with opened(opener) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.queue(WS)
        self.assert_clean(caught.exception, "unexpected_error")

    def test_public_errors_have_no_suppressed_or_explicit_chain(self):
        with opened(FakeOpener(error=OSError(PRIVATE))) as client:
            with self.assertRaises(hc.HonchoError) as caught:
                client.queue(WS)
        error = caught.exception
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        self.assertTrue(error.__suppress_context__)
        self.assertEqual(error.args, ("Honcho 服务连接失败",))


if __name__ == "__main__":
    unittest.main(verbosity=2)
