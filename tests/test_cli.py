import io
import os
import signal
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import main
from health.config import Settings
from health.store import Store
from health.whoop import DataUnavailable, Sample


class SchedulerTests(unittest.TestCase):
    def test_immediate_pass_slow_pass_and_late_wakeup(self):
        starts = []
        now = 0
        stop = Mock()
        stop.is_set.return_value = False

        def work():
            nonlocal now
            starts.append(now)
            now += 22

        def wait(delay):
            nonlocal now
            self.assertEqual(delay, 8)
            now += delay + 40
            return len(starts) == 2

        stop.wait.side_effect = wait
        main.schedule(work, 10, stop, clock=lambda: now)
        self.assertEqual(starts, [0, 70])


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        settings = Settings.load(
            self.directory / "unused",
            {
                "WHOOP_CLIENT_ID": "dummy",
                "WHOOP_CLIENT_SECRET": "private",
                "WHOOP_REDIRECT_URI": "https://example.org/callback",
                "TG_BOT_TOKEN": "12:secret",
                "TG_OWNER_USER_ID": "99",
                "DATA_DIR": tmp.name,
                "AVATAR_PATH": "input/avatar.jpg",
            },
        )
        self.store = Store(tmp.name)
        self.mock("main.Settings.load", return_value=settings)
        self.whoop = self.mock("main.Whoop").return_value
        self.whoop.sample.return_value = Sample(12345, 92, 11, 67)
        self.bot = self.mock("main.Bot").return_value
        self.mock("main.httpx.Client")

    def mock(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def invoke(self, *args, code=0):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            result = main.main(list(args))
        self.assertEqual(result, code, stream.getvalue())
        return stream.getvalue()

    def test_status_and_preview_never_publish(self):
        output = self.invoke("status")
        self.assertIn("67", output)
        self.assertIn("92", output)
        self.assertIn("11", output)
        self.assertIn("connect", output)
        preview = self.mock("main.preview")
        self.invoke("preview")
        preview.assert_called_once()
        self.assertFalse(self.bot.mock_calls)

    def test_force_cannot_activate(self):
        self.store.write("business-connection", "test")
        self.assertIn("resume", self.invoke("run", "--force"))
        self.whoop.sample.assert_not_called()
        self.assertFalse(self.bot.mock_calls)

    def test_failed_resume_stays_paused(self):
        self.store.write("business-connection", "test")
        self.mock("main.sys.stdin.isatty", return_value=True)
        confirm = self.mock("builtins.input", return_value="no")
        self.invoke("resume", code=1)
        self.whoop.sample.assert_not_called()
        confirm.return_value = "RESUME"
        self.whoop.sample.side_effect = DataUnavailable("cycle unavailable")
        self.invoke("resume", code=1)
        self.assertIsNotNone(self.store.read("paused"))
        self.assertFalse(self.bot.mock_calls)

    def test_noninteractive_auth_and_resume_rejected(self):
        self.mock("main.sys.stdin.isatty", return_value=False)
        for command in ("auth", "resume"):
            self.invoke(command, code=1)
        self.assertFalse(self.whoop.mock_calls)
        self.assertFalse(self.bot.mock_calls)

    def test_connect_failure_pauses_existing_binding(self):
        self.store.write("business-connection", "old")
        self.bot.connect.side_effect = RuntimeError("12:secret")
        self.assertNotIn("secret", self.invoke("connect", code=1))
        self.assertIsNotNone(self.store.read("paused"))

    def test_lock_covers_sampling(self):
        with self.store.lock():
            self.invoke("status", code=1)
        self.whoop.sample.assert_not_called()

    def test_sigterm_finishes_active_pass_without_logging_sample(self):
        previous = signal.getsignal(signal.SIGTERM)
        self.mock("main.Publisher.reason", return_value=None)

        def publish(sample, **kwargs):
            signal.raise_signal(signal.SIGTERM)
            return "published"

        self.mock("main.Publisher.publish", side_effect=publish)
        with self.assertLogs("worker", level="INFO") as logs:
            self.invoke()
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)
        self.whoop.sample.assert_called_once()
        self.assertIn("published", str(logs.output))
        for private in ("12345", "92", "67", "secret"):
            self.assertNotIn(private, str(logs.output))

    def test_auth_interactive_hidden_callback(self):
        self.mock("main.sys.stdin.isatty", return_value=True)
        self.mock("main.getpass.getpass", return_value="private-callback")
        self.whoop.authorization_url.return_value = "authorize-me"
        output = self.invoke("auth")
        self.assertIn("authorize-me", output)
        self.assertNotIn("private-callback", output)
        self.whoop.authorize.assert_called_once_with("private-callback")

    def test_transient_error_does_not_abort_or_log_raw_details(self):
        self.mock("main.Publisher.reason", return_value=None)
        self.whoop.sample.side_effect = [RuntimeError("secret"), Sample(1, 90, 9, 73)]
        publish = self.mock("main.Publisher.publish", return_value="published")

        def repeat(work, interval, stop):
            work()
            work()

        self.mock("main.schedule", side_effect=repeat)
        with self.assertLogs("worker", level="INFO") as logs:
            self.invoke("start")
        publish.assert_called_once()
        self.assertNotIn("secret", str(logs.output))

    def test_resume_recovers_before_whoop(self):
        self.mock("main.sys.stdin.isatty", return_value=True)
        self.mock("builtins.input", return_value="RESUME")
        recovery = self.mock("main.Publisher.resume", return_value="published")
        self.invoke("resume")
        recovery.assert_called_once_with(self.whoop.sample)
        self.whoop.sample.assert_not_called()

    def test_sigterm_interrupts_backoff_and_blocks_next_request(self):
        self.mock("main.Publisher.reason", return_value=None)
        client = main.httpx.Client
        events = []

        def publish(sample, **kwargs):
            self.store.write("publishing", "journal")
            timer = threading.Timer(0.02, os.kill, args=(os.getpid(), signal.SIGTERM))
            timer.start()
            try:
                hook = client.call_args.kwargs["event_hooks"]["request"][0]
                sleep = main.Bot.call_args.kwargs["sleep"]
                with self.assertRaises(main.Stopping):
                    sleep(5)
                events.append("stopped")
                with self.assertRaises(main.Stopping):
                    hook(None)
                events.append("stopped")
            finally:
                timer.join()
            return "stopped"

        self.mock("main.Publisher.publish", side_effect=publish)
        with self.assertLogs("worker"):
            self.invoke()
        self.assertEqual(events, ["stopped", "stopped"])
        self.assertEqual(self.store.read("publishing"), "journal")
