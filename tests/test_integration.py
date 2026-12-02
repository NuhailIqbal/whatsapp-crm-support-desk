import concurrent.futures
import json
import os
from pathlib import Path
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

URL = os.environ.get("DESK_URL", "http://127.0.0.1:4320")
FIXTURE = Path(__file__).resolve().parent.parent / "workflows" / "example-notification.json"


def call(path, method="GET", data=None):
    encoded = json.dumps(data).encode() if data is not None else None
    request = Request(URL + path, data=encoded, method=method)
    if encoded:
        request.add_header("Content-Type", "application/json")
    with urlopen(request, timeout=10) as response:
        return json.load(response)


class DeskIntegrationTest(unittest.TestCase):
    def test_health_and_rendered_html(self):
        self.assertEqual(call("/api/health")["database"], "postgresql")
        with urlopen(URL, timeout=10) as response:
            self.assertIn(b"Conversation inbox", response.read())

    def test_webhook_concurrent_redelivery_commits_one_sync(self):
        payload = json.loads(FIXTURE.read_text())
        event_id = "wamid.test-" + uuid4().hex + "/demo"
        payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"] = event_id
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            replies = list(pool.map(
                lambda _: call("/api/webhooks/whatsapp", "POST", payload)["results"][0],
                range(6),
            ))
        self.assertEqual(sum(not reply["duplicate"] for reply in replies), 1)
        detail = call("/api/messages/" + quote(event_id, safe=""))
        self.assertEqual(detail["message"]["attempts"], 1)
        self.assertEqual(detail["contact"]["phone"], "+12025550106")
        self.assertEqual(detail["contact"]["queue"], "sales")
        actions = [entry["action"] for entry in detail["activity"]]
        self.assertEqual(actions.count("CRM contact synced"), 1)
        self.assertEqual(actions.count("Duplicate delivery ignored"), 5)

    def test_retry_after_simulated_crm_timeout(self):
        message = call("/api/demo/timeout", "POST")["message"]
        self.assertEqual((message["status"], message["attempts"]), ("retry", 1))
        path = "/api/messages/" + message["id"]
        updated = call(path + "/retry", "POST")
        self.assertEqual((updated["status"], updated["attempts"]), ("synced", 2))
        self.assertEqual(call(path)["contact"]["queue"], "support")
        with self.assertRaises(HTTPError) as error:
            call(path + "/retry", "POST")
        self.assertEqual(error.exception.code, 409)

    def test_human_handoff(self):
        message = call("/api/demo/review", "POST")["message"]
        self.assertEqual((message["status"], message["attempts"]), ("needs_review", 0))
        path = "/api/messages/" + message["id"]
        updated = call(path + "/review", "POST", {"queue": "billing"})
        self.assertEqual(updated["status"], "synced")
        self.assertEqual(call(path)["contact"]["queue"], "billing")

    def test_malformed_notification_rejected(self):
        with self.assertRaises(HTTPError) as error:
            call("/api/webhooks/whatsapp", "POST", {"entry": "bad"})
        self.assertEqual(error.exception.code, 422)
