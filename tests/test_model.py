"""Offline unit tests for brain.model. No sockets, DNS, proxies or real credentials."""
import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from brain import model  # noqa: E402


BASE = "http://localhost:8000/v1"
MESSAGES = [
    {"role": "system", "content": "请用中文回答。"},
    {"role": "user", "content": "你好，帮我算一下。"},
]


def success_body(content="你好，世界。"):
    return json.dumps(
        {"choices": [{"message": {"role": "assistant", "content": content}}]},
        ensure_ascii=False,
    ).encode("utf-8")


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
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def open(self, request, timeout=None):
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        return self.response


def call_with(opener, **overrides):
    args = dict(
        messages=MESSAGES,
        base_url=BASE,
        api_key="test-key",
        model="demo-chat",
        timeout=60,
    )
    args.update(overrides)
    with patch.object(model, "_build_opener", return_value=opener):
        return model.complete(
            args.pop("messages"),
            base_url=args.pop("base_url"),
            api_key=args.pop("api_key"),
            model=args.pop("model"),
            timeout=args.pop("timeout"),
        )


class SuccessAndRequestTests(unittest.TestCase):
    def test_success_returns_content_and_sends_openai_chat_request(self):
        response = FakeResponse(success_body("  你好，世界。\n"))
        opener = FakeOpener(response)
        result = call_with(opener, timeout=12.5)
        self.assertEqual(result, "  你好，世界。\n")
        self.assertEqual(len(opener.calls), 1)
        request, timeout = opener.calls[0]
        self.assertEqual(timeout, 12.5)
        self.assertTrue(response.closed)
        self.assertIsInstance(request, urllib.request.Request)
        self.assertEqual(request.full_url, "http://localhost:8000/v1/chat/completions")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(request.get_header("Accept-encoding"), "identity")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(request.get_header("User-agent"), "portable-brain-model/1.0")
        raw = request.data
        self.assertIn("你好，帮我算一下。".encode("utf-8"), raw)
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(payload, {
            "model": "demo-chat",
            "messages": MESSAGES,
            "stream": False,
        })
        self.assertEqual(response.read_calls, [model.MAX_RESPONSE_BYTES + 1])

    def test_empty_key_omits_authorization_and_base_path_is_joined_once(self):
        for base, expected in (
            ("http://localhost:8000/v1/", "http://localhost:8000/v1/chat/completions"),
            ("https://example.test/prefix/v1", "https://example.test/prefix/v1/chat/completions"),
            ("http://[::1]:8000", "http://[::1]:8000/chat/completions"),
        ):
            with self.subTest(base=base):
                opener = FakeOpener(FakeResponse(success_body()))
                self.assertEqual(call_with(opener, base_url=base, api_key=""), "你好，世界。")
                request, timeout = opener.calls[0]
                self.assertEqual(timeout, 60)
                self.assertEqual(request.full_url, expected)
                self.assertIsNone(request.get_header("Authorization"))

        opener = FakeOpener(FakeResponse(success_body()))
        self.assertEqual(call_with(opener, api_key=None), "你好，世界。")
        self.assertIsNone(opener.calls[0][0].get_header("Authorization"))

    def test_bom_response_and_fixed_model_whitespace(self):
        body = b"\xef\xbb\xbf" + success_body("中文")
        opener = FakeOpener(FakeResponse(body))
        self.assertEqual(call_with(opener, model="  demo-chat  "), "中文")
        sent = json.loads(opener.calls[0][0].data.decode("utf-8"))
        self.assertEqual(sent["model"], "demo-chat")


class ValidationTests(unittest.TestCase):
    def test_only_secure_clean_http_urls_are_accepted(self):
        invalid = (
            None, 3, "", "ftp://example.test/v1", "file:///v1", "//example.test/v1",
            "http:///v1", "http://example.test:99999/v1", "http://example.test:abc/v1",
            "http://user:password@example.test/v1", "http://user@example.test/v1",
            "http://@example.test/v1", "http://example.test/v1?token=private",
            "http://example.test/v1?", "http://example.test/v1#fragment",
            "http://example.test/v1;token=private",
            "http://example.test/v1#", "http://example.test/v 1",
            "http://example.test/v1\n", "http://example.test\\v1",
        )
        for base in invalid:
            with self.subTest(base=base):
                opener = FakeOpener(FakeResponse(success_body()))
                with self.assertRaises(model.ModelError) as caught:
                    call_with(opener, base_url=base)
                error = caught.exception
                self.assertEqual(error.kind, "invalid_url")
                self.assertEqual(opener.calls, [])
                self.assertNotIn("password", str(error))
                self.assertNotIn("token", str(error))
                self.assertNotIn("example.test", str(error))

    def test_invalid_arguments_raise_only_safe_model_errors(self):
        cases = (
            ("messages", None, "invalid_messages"),
            ("messages", [], "invalid_messages"),
            ("messages", "user: secret-body", "invalid_messages"),
            ("messages", [{"role": "user"}], "invalid_messages"),
            ("messages", [{"role": "", "content": "secret-body"}], "invalid_messages"),
            ("messages", [{"role": "user", "content": 123}], "invalid_messages"),
            ("messages", ["secret-body"], "invalid_messages"),
            ("api_key", 123, "invalid_api_key"),
            ("api_key", "secret\r\nX-Test: value", "invalid_api_key"),
            ("api_key", " secret-key", "invalid_api_key"),
            ("api_key", "密钥", "invalid_api_key"),
            ("model", "", "invalid_model"),
            ("model", "   ", "invalid_model"),
            ("model", None, "invalid_model"),
            ("model", "bad\nname", "invalid_model"),
            ("timeout", 0, "invalid_timeout"),
            ("timeout", -1, "invalid_timeout"),
            ("timeout", True, "invalid_timeout"),
            ("timeout", None, "invalid_timeout"),
            ("timeout", float("nan"), "invalid_timeout"),
            ("timeout", float("inf"), "invalid_timeout"),
            ("timeout", "60", "invalid_timeout"),
        )
        for field, value, kind in cases:
            with self.subTest(field=field, value=value):
                opener = FakeOpener(FakeResponse(success_body()))
                with self.assertRaises(model.ModelError) as caught:
                    call_with(opener, **{field: value})
                error = caught.exception
                self.assertEqual(error.kind, kind)
                self.assertEqual(opener.calls, [])
                self.assertNotIn("secret", str(error))
                self.assertIsNone(error.__cause__)
                self.assertIsNone(error.__context__)


class TransportAndStatusTests(unittest.TestCase):
    def test_redirects_are_refused_and_status_messages_use_only_numbers(self):
        groups = {
            "redirect": (301, 302, 307, 308),
            "auth_error": (401, 403),
            "not_found": (404,),
            "timeout": (408, 504),
            "rate_limited": (429,),
            "request_rejected": (400, 409, 413, 422),
            "server_error": (500, 502, 503),
            "http_error": (418,),
        }
        for kind, codes in groups.items():
            for code in codes:
                with self.subTest(code=code):
                    secret = "PRIVATE_RESPONSE_SENTINEL"
                    body = io.BytesIO(("raw " + secret).encode("utf-8"))
                    error = urllib.error.HTTPError(
                        "http://redirect.invalid/leaky?token=PRIVATE_URL_SENTINEL",
                        code,
                        "server " + secret,
                        {"Location": "http://redirect.invalid/next"},
                        body,
                    )
                    opener = FakeOpener(error=error)
                    with self.assertRaises(model.ModelError) as caught:
                        call_with(opener, api_key="sk-PRIVATE_KEY_SENTINEL")
                    got = caught.exception
                    self.assertEqual(got.kind, kind)
                    self.assertEqual(got.status, code)
                    self.assertIn(str(code), str(got))
                    self.assertEqual(len(opener.calls), 1)
                    for text in (str(got), repr(got), repr(got.args)):
                        self.assertNotIn(secret, text)
                        self.assertNotIn("PRIVATE_URL_SENTINEL", text)
                        self.assertNotIn("PRIVATE_KEY_SENTINEL", text)
                        self.assertNotIn("redirect.invalid", text)
                    self.assertIsNone(got.__cause__)
                    self.assertIsNone(got.__context__)
                    self.assertTrue(got.__suppress_context__)

    def test_non_http_success_codes_are_explicit(self):
        opener = FakeOpener(FakeResponse(success_body(), status=201))
        with self.assertRaises(model.ModelError) as caught:
            call_with(opener)
        self.assertEqual((caught.exception.kind, caught.exception.status), ("unexpected_status", 201))

        opener = FakeOpener(FakeResponse(b"", status=204))
        with self.assertRaises(model.ModelError) as caught:
            call_with(opener)
        self.assertEqual((caught.exception.kind, caught.exception.status), ("empty_response", 204))

    def test_opener_has_no_proxy_and_no_redirect_handler(self):
        old = {name: os.environ.get(name) for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
        try:
            os.environ["HTTP_PROXY"] = "http://proxy.invalid:9"
            os.environ["HTTPS_PROXY"] = "http://proxy.invalid:9"
            os.environ["ALL_PROXY"] = "http://proxy.invalid:9"
            opener = model._build_opener()
        finally:
            for name, value in old.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        proxies = [h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
        redirects = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertTrue(all(h.proxies == {} for h in proxies))
        self.assertFalse(any(h.proxies for h in proxies))
        self.assertEqual(len(redirects), 1)
        self.assertIsInstance(redirects[0], model._NoRedirectHandler)
        self.assertIsNone(redirects[0].redirect_request(
            None, None, 302, "", {}, "http://redirect.invalid/"
        ))

    def test_timeouts_and_network_failures_never_expose_underlying_text(self):
        failures = (
            (TimeoutError("PRIVATE_TIMEOUT_TEXT"), "timeout"),
            (urllib.error.URLError(TimeoutError("PRIVATE_TIMEOUT_TEXT")), "timeout"),
            (urllib.error.URLError("PRIVATE_REFUSED_TEXT"), "network_error"),
            (OSError("PRIVATE_OS_TEXT"), "network_error"),
        )
        for raised, kind in failures:
            with self.subTest(kind=kind, raised=type(raised).__name__):
                opener = FakeOpener(error=raised)
                with self.assertRaises(model.ModelError) as caught:
                    call_with(opener)
                error = caught.exception
                self.assertEqual(error.kind, kind)
                self.assertNotIn("PRIVATE", str(error))
                self.assertIsNone(error.__context__)
                self.assertIsNone(error.__cause__)

    def test_response_read_timeout_and_errors_are_unified(self):
        for raised, kind, message_part in (
            (TimeoutError("PRIVATE_READ_TEXT"), "timeout", "超时"),
            (OSError("PRIVATE_READ_TEXT"), "network_error", "读取"),
        ):
            with self.subTest(kind=kind):
                response = FakeResponse(success_body(), read_error=raised)
                opener = FakeOpener(response=response)
                with self.assertRaises(model.ModelError) as caught:
                    call_with(opener)
                error = caught.exception
                self.assertEqual(error.kind, kind)
                self.assertIn(message_part, str(error))
                self.assertNotIn("PRIVATE", str(error))
                self.assertEqual(len(opener.calls), 1)

    def test_success_status_with_empty_body_is_an_empty_result(self):
        opener = FakeOpener(FakeResponse(b"", status=200))
        with self.assertRaises(model.ModelError) as caught:
            call_with(opener)
        self.assertEqual(caught.exception.kind, "empty_response")
        self.assertIsNone(caught.exception.__context__)


class ResponseValidationTests(unittest.TestCase):
    def test_empty_and_malformed_json_are_distinct_safe_errors(self):
        cases = (
            (b"", "empty_response"),
            (b" \r\n\t", "empty_response"),
            (b"\xff\xfe", "invalid_encoding"),
            (b"<html>PRIVATE_HTML_SENTINEL</html>", "invalid_json"),
            (b"{broken PRIVATE_JSON_SENTINEL", "invalid_json"),
            (b"[]", "invalid_response"),
            (b"{}", "invalid_response"),
            (b'{"choices":"no"}', "invalid_response"),
            (b'{"choices":[{}]}', "invalid_response"),
            (b'{"choices":[{"message":[]}]}', "invalid_response"),
            (b'{"choices":[{"message":{"content":42}}]}', "invalid_response"),
            (b'{"choices":[]}', "empty_response"),
            (b'{"choices":[{"message":{"content":null}}]}', "empty_response"),
            (b'{"choices":[{"message":{"content":"  \\n\\t"}}]}', "empty_response"),
            (b'{"error":{"message":"PRIVATE_ERROR_SENTINEL"}}', "invalid_response"),
        )
        for body, kind in cases:
            with self.subTest(body=body[:30], kind=kind):
                opener = FakeOpener(FakeResponse(body))
                with self.assertRaises(model.ModelError) as caught:
                    call_with(opener)
                error = caught.exception
                self.assertEqual(error.kind, kind)
                self.assertNotIn("PRIVATE", str(error))
                self.assertNotIn("html", str(error).lower())
                self.assertIsNone(error.__cause__)
                self.assertIsNone(error.__context__)

    def test_declared_and_actual_response_sizes_are_capped(self):
        limit = model.MAX_RESPONSE_BYTES
        response = FakeResponse(success_body(), headers={"Content-Length": str(limit + 1)})
        opener = FakeOpener(response)
        with self.assertRaises(model.ModelError) as caught:
            call_with(opener)
        self.assertEqual(caught.exception.kind, "response_too_large")
        self.assertEqual(response.read_calls, [])

        response = FakeResponse(b"x" * (limit + 1))
        opener = FakeOpener(response)
        with self.assertRaises(model.ModelError) as caught:
            call_with(opener)
        self.assertEqual(caught.exception.kind, "response_too_large")
        self.assertEqual(response.read_calls, [limit + 1])

        response = FakeResponse(success_body(), headers={"Content-Length": "not-a-number"})
        opener = FakeOpener(response)
        self.assertEqual(call_with(opener), "你好，世界。")

    def test_unexpected_internal_failure_is_still_a_safe_model_error(self):
        opener = FakeOpener()
        opener.open = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("PRIVATE_INTERNAL"))
        with self.assertRaises(model.ModelError) as caught:
            call_with(opener)
        self.assertEqual(caught.exception.kind, "unexpected_error")
        self.assertNotIn("PRIVATE", str(caught.exception))
        self.assertIsNone(caught.exception.__context__)
        self.assertIsNone(caught.exception.__cause__)


if __name__ == "__main__":
    unittest.main(verbosity=2)
