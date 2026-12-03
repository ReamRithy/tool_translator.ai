"""Exercise the actual loopback protocol; never connect to external services."""

import http.client
import json
import unittest
from urllib.parse import parse_qs, urlparse

from modules.gemini_browser_bridge import GeminiBrowserBridge


class GeminiBrowserBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = GeminiBrowserBridge("request-123", "all source rows 你好")

    def tearDown(self):
        self.bridge.close()

    def request(self, method, path, body=None, token=True, host=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.bridge.port, timeout=2)
        headers = {"X-Studio-Token": self.bridge.token} if token else {}
        if host:
            headers["Host"] = host
        connection.request(method, path, body=json.dumps(body) if body else None, headers=headers)
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def test_random_pairing_token_stays_in_fragment_not_in_prompt_or_query(self):
        url = urlparse(self.bridge.url)
        self.assertEqual(url.netloc, "gemini.google.com")
        self.assertEqual(url.query, "")
        config = parse_qs(url.fragment)
        self.assertEqual(config["khmer_studio_token"], [self.bridge.token])
        self.assertEqual(len(self.bridge.token), 64)
        self.assertNotIn("你好", self.bridge.url)

    def test_only_authenticated_loopback_request_reads_the_full_prompt(self):
        status, data = self.request("GET", "/job")
        self.assertEqual(status, 200)
        self.assertEqual(data["prompt"], "all source rows 你好")
        self.assertEqual(self.request("GET", "/job", token=False)[0], 403)
        self.assertEqual(self.request("GET", "/job", host="example.com")[0], 403)
        self.assertEqual(self.request("GET", "/other")[0], 404)

    def test_status_updates_require_matching_request_and_supported_state(self):
        status, _ = self.request("POST", "/state", {"request_id": "request-123", "state": "submitted"})
        self.assertEqual(status, 200)
        self.assertEqual(self.bridge.state, ("submitted", ""))
        self.assertEqual(self.request("POST", "/state", {"request_id": "other", "state": "error"})[0], 400)
        self.assertEqual(self.request("POST", "/state", {"request_id": "request-123", "state": "delete"})[0], 400)
        self.assertEqual(self.bridge.state, ("submitted", ""))

    def test_close_is_idempotent(self):
        self.bridge.close()
        self.bridge.close()


if __name__ == "__main__":
    unittest.main()
