import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bridge import Mailbox


class Client:
    def __init__(self, root, role):
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name("bridge.py")),
                                      "--role", role, "--mailbox", str(root)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.seq = 0
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "local-test", "version": "1"}})
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method, params=None):
        self.seq += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.seq, "method": method,
                                         "params": params or {}}, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        response = json.loads(self.proc.stdout.readline())
        assert response["id"] == self.seq, response
        return response

    def call(self, name, **args):
        result = self.rpc("tools/call", {"name": name, "arguments": args})["result"]
        if result.get("isError"):
            raise ValueError(result["content"][0]["text"])
        return json.loads(result["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)
        error = self.proc.stderr.read()
        self.proc.stdout.close()
        self.proc.stderr.close()
        assert self.proc.returncode == 0 and not error, error


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.codex = Mailbox(self.root, "codex")
        self.trae = Mailbox(self.root, "trae")

    def tearDown(self):
        self.temp.cleanup()

    def send(self, sender=None, request_id="request-1"):
        return (sender or self.codex).call("send_task", {"request_id": request_id,
                                                       "title": "公开握手测试", "instructions": "回复标记"})

    def test_stdio_both_directions_and_restart(self):
        a, b = Client(self.root, "codex"), Client(self.root, "trae")
        try:
            self.assertEqual(len(a.rpc("tools/list")["result"]["tools"]), 8)
            self.assertEqual(a.call("bridge_status")["role"], "codex")
            for sender, recipient, marker in [(a, b, "C_TO_T"), (b, a, "T_TO_C")]:
                sent = sender.call("send_task", title="握手", instructions=marker, request_id=marker)
                task_id = sent["task_id"]
                duplicate = sender.call("send_task", title="握手", instructions=marker, request_id=marker)
                self.assertEqual(task_id, duplicate["task_id"])
                listed = recipient.call("list_tasks", status="queued")
                self.assertIn(task_id, [t["task_id"] for t in listed["tasks"]])
                claimed = recipient.call("claim_task", task_id=task_id)
                recipient.call("submit_result", task_id=task_id, claim_id=claimed["claim_id"], result=marker + "_ACK")
                received = sender.call("poll_results")["tasks"]
                self.assertEqual(received[0]["result"], marker + "_ACK")
                sender.call("acknowledge_result", task_id=task_id)
                self.assertEqual(sender.call("poll_results")["tasks"], [])
            a.close()
            a = Client(self.root, "codex")
            self.assertEqual(a.call("get_task", task_id=task_id)["result"], "T_TO_C_ACK")
            self.assertIn("error", a.rpc("missing-method"))
            self.assertRaises(ValueError, a.call, "get_task", task_id="../../outside")
        finally:
            a.close()
            b.close()

    def test_sender_cannot_claim_or_submit(self):
        task = self.send()
        self.assertRaises(ValueError, self.codex.call, "claim_task", {"task_id": task["task_id"]})
        claimed = self.trae.call("claim_task", {"task_id": task["task_id"]})
        args = {"task_id": task["task_id"], "claim_id": claimed["claim_id"], "result": "ok"}
        self.assertRaises(ValueError, self.codex.call, "submit_result", args)
        self.trae.call("submit_result", args)
        self.assertRaises(ValueError, self.trae.call, "acknowledge_result", {"task_id": task["task_id"]})

    def test_idempotent_send_and_content_conflict(self):
        first = self.send()
        self.assertEqual(first, self.send())
        other = self.send(self.trae)
        self.assertNotEqual(first["task_id"], other["task_id"])
        self.assertRaises(ValueError, self.codex.call, "send_task",
                          {"request_id": "request-1", "title": "different", "instructions": "changed"})

    def test_concurrent_claim_has_one_winner(self):
        task_id = self.send()["task_id"]
        def claim(_):
            try:
                Mailbox(self.root, "trae").call("claim_task", {"task_id": task_id})
                return True
            except ValueError:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(claim, range(20))), 1)

    def test_concurrent_send_is_one_task(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(lambda _: self.send()["task_id"], range(20)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(list(self.root.glob("*.json"))), 1)

    def test_result_immutable_and_ack_idempotent(self):
        task_id = self.send()["task_id"]
        task = self.trae.call("claim_task", {"task_id": task_id})
        args = {"task_id": task_id, "claim_id": task["claim_id"], "result": "failure details", "status": "failed"}
        result = self.trae.call("submit_result", args)
        self.assertEqual(result, self.trae.call("submit_result", args))
        self.assertRaises(ValueError, self.trae.call, "submit_result", {**args, "result": "changed"})
        self.assertEqual(len(self.codex.call("poll_results", {})["tasks"]), 1)
        self.codex.call("acknowledge_result", {"task_id": task_id})
        self.codex.call("acknowledge_result", {"task_id": task_id})
        self.assertEqual(self.codex.call("poll_results", {})["tasks"], [])

    def test_invalid_path_role_argument_and_payload(self):
        self.assertRaises(ValueError, Mailbox, self.root, "other")
        self.assertRaises(ValueError, self.codex.call, "get_task", {"task_id": "../secret"})
        self.assertRaises(ValueError, self.codex.call, "list_tasks", {"limit": True})
        self.assertRaises(ValueError, self.codex.call, "bridge_status", {"role": "trae"})
        self.assertRaises(ValueError, self.codex.call, "send_task",
                          {"title": "测试", "request_id": "oversize", "instructions": "中" * 60000})
        self.assertEqual(list(self.root.glob("*.json")), [])

    def test_restart_after_claim_and_unacknowledged_result(self):
        task_id = self.send()["task_id"]
        self.trae.call("claim_task", {"task_id": task_id})
        restarted = Mailbox(self.root, "trae")
        task = restarted.call("get_task", {"task_id": task_id})
        self.assertRaises(ValueError, restarted.call, "submit_result",
                          {"task_id": task_id, "claim_id": "wrong", "result": "x"})
        restarted.call("submit_result", {"task_id": task_id, "claim_id": task["claim_id"], "result": "ok"})
        sender = Mailbox(self.root, "codex")
        self.assertEqual(sender.call("poll_results", {})["tasks"][0]["result"], "ok")


if __name__ == "__main__":
    unittest.main()
