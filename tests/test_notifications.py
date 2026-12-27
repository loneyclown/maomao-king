import json
import unittest
from unittest.mock import patch

from maomao.notifications import DEFAULTS, notify_result, protect_token, reveal_token, send_notification, validate_notification


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.options = dict(DEFAULTS, enabled=True, target_id="123456", token_dpapi=protect_token("test-token"))

    def test_token_is_encrypted_and_round_trips(self):
        self.assertNotIn("test-token", self.options["token_dpapi"])
        self.assertEqual(reveal_token(self.options["token_dpapi"]), "test-token")
        with self.assertRaises(ValueError):
            reveal_token("invalid-cache")

    def test_validate_and_disabled_no_connection(self):
        validate_notification(self.options)
        for changes in (dict(url="http://127.0.0.1"), dict(url="ws://host:0"),
                        dict(url="ws://user:pass@host"), dict(url="ws://host/?access_token=abc"),
                        dict(target_id="0"), dict(target_id="-1"), dict(target_id="１２３"),
                        dict(target_type="other"), dict(token_dpapi=""),
                        dict(token_dpapi=protect_token("token\r\nInjected: header"))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_notification(dict(self.options, **changes))
        with patch("websocket.create_connection") as connect, patch("maomao.notifications.threading.Thread") as thread:
            send_notification(DEFAULTS, "ignored")
            notify_result(DEFAULTS, "ignored")
            connect.assert_not_called()
            thread.assert_not_called()

    def test_private_and_group_packets_ignore_events_and_other_echo(self):
        for target in ("private", "group"):
            with self.subTest(target=target), patch("websocket.create_connection") as connect:
                connection = connect.return_value
                def receive():
                    payload = json.loads(connection.send.call_args.args[0])
                    return json.dumps(dict(echo=payload["echo"], status="ok", retcode=0))
                responses = iter([dict(post_type="meta_event"), dict(echo="other")])
                def reply():
                    event = next(responses, None)
                    return json.dumps(event) if event else receive()
                connection.recv.side_effect = reply
                send_notification(dict(self.options, target_type=target), "完成 [CQ:at,qq=all]")
                payload = json.loads(connection.send.call_args.args[0])
                self.assertEqual(payload["action"], f"send_{target}_msg")
                self.assertEqual(payload["params"]["user_id" if target == "private" else "group_id"], 123456)
                self.assertEqual(payload["params"]["message"], [{"type": "text", "data": {"text": "完成 [CQ:at,qq=all]"}}])
                self.assertEqual(connect.call_args.kwargs["header"], {"Authorization": "Bearer test-token"})
                connection.send.assert_called_once()
                connection.close.assert_called_once()

    def test_group_mentions_one_member_and_private_never_mentions(self):
        for target in ("group", "private"):
            with self.subTest(target=target), patch("websocket.create_connection") as connect:
                connection = connect.return_value
                connection.recv.side_effect = lambda: json.dumps(dict(
                    echo=json.loads(connection.send.call_args.args[0])["echo"], status="ok", retcode=0))
                send_notification(dict(self.options, target_type=target, mention_id="987654"), "任务完成")
                message = json.loads(connection.send.call_args.args[0])["params"]["message"]
                if target == "group":
                    self.assertEqual(message, [{"type": "at", "data": {"qq": "987654"}},
                                               {"type": "text", "data": {"text": "\n任务完成"}}])
                else:
                    self.assertEqual(message, [{"type": "text", "data": {"text": "任务完成"}}])

    def test_group_mention_rejects_invalid_ids_before_connecting(self):
        with patch("websocket.create_connection") as connect:
            for value in ("0", "-1", "all", "１２３", "123,456", "abc", 123, str(2**63)):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    send_notification(dict(self.options, target_type="group", mention_id=value), "任务完成")
            connect.assert_not_called()

    def test_failure_and_timeout_close_without_retry(self):
        for failure in ("rejected", "closed", "invalid-json", "timeout"):
            with self.subTest(failure=failure), patch("websocket.create_connection") as connect:
                connection = connect.return_value
                def reply():
                    if failure == "timeout":
                        raise TimeoutError("timeout")
                    if failure == "closed":
                        return ""
                    if failure == "invalid-json":
                        return "{"
                    return json.dumps(dict(echo=json.loads(connection.send.call_args.args[0])["echo"],
                                           status="failed", retcode=100))
                connection.recv.side_effect = reply
                with self.assertRaises((ValueError, RuntimeError, TimeoutError)):
                    send_notification(self.options, "完成")
                connect.assert_called_once()
                connection.send.assert_called_once()
                connection.close.assert_called_once()

    def test_background_failure_is_logged_without_secret(self):
        with patch("maomao.notifications.threading.Thread") as thread, patch("maomao.notifications.send_notification", side_effect=OSError("secret-token")):
            notify_result(self.options, "完成")
            with self.assertLogs(level="WARNING") as logs:
                thread.call_args.kwargs["target"]()
            self.assertNotIn("secret-token", str(logs.output))
            thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
