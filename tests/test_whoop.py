import stat
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from health.config import ConfigError, Settings
from health.store import LockBusy, Store, StoreError
from health.whoop import AuthorizationRequired, DataUnavailable, Whoop, WhoopError, hp


class WhoopTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env_file = self.root / ".env"
        self.environ = {
            "WHOOP_CLIENT_ID": "client-id",
            "WHOOP_CLIENT_SECRET": "client-secret",
            "WHOOP_REDIRECT_URI": "https://example.test/callback",
            "TG_BOT_TOKEN": "123:example",
            "TG_OWNER_USER_ID": "123",
            "AVATAR_PATH": str(self.root / "avatar.jpg"),
            "DATA_DIR": str(self.root / "state"),
        }
        self.now = 1_700_000_000

    def settings(self):
        return Settings.load(self.env_file, self.environ)

    def test_env_overrides_file_without_interpolation(self):
        self.env_file.write_text(
            "WHOOP_CLIENT_ID=file-id\nWHOOP_CLIENT_SECRET=${WHOOP_CLIENT_ID}\nSHAPE=ring\n"
        )
        del self.environ["WHOOP_CLIENT_SECRET"]
        settings = self.settings()
        self.assertEqual(settings.whoop_client_id, "client-id")
        self.assertEqual(settings.whoop_client_secret, "${WHOOP_CLIENT_ID}")
        self.assertEqual(settings.place, "bottom-center")
        self.assertNotIn("123:example", repr(settings))
        self.assertEqual(settings.publish_interval_minutes, 60)
        self.assertEqual(settings.hp_change_threshold, 5)

    def test_double_secret_sources_are_rejected(self):
        secret = self.root / "secret"
        secret.write_text("file-secret\n")
        self.env_file.write_text(f"WHOOP_CLIENT_SECRET_FILE={secret}\n")
        with self.assertRaises(ConfigError):
            self.settings()
        del self.environ["WHOOP_CLIENT_SECRET"]
        self.assertEqual(self.settings().whoop_client_secret, "file-secret")

    def test_invalid_values_are_rejected(self):
        for key, value in (
            ("HP_STRAIN_EXPONENT", "nan"),
            ("HP_CHANGE_THRESHOLD", "101"),
            ("POLL_INTERVAL_MINUTES", "0"),
            ("TG_OWNER_USER_ID", "0"),
            ("TG_BOT_TOKEN", "example/with space"),
            ("PLACE", "top-center"),
            ("SHOW_DIGIT", "perhaps"),
            ("TIMEZONE", "Invalid/Timezone"),
            ("WHOOP_REDIRECT_URI", "https://a.test/path#bad"),
        ):
            with self.subTest(key=key):
                previous = self.environ.copy()
                self.environ[key] = value
                try:
                    with self.assertRaises(ConfigError):
                        self.settings()
                finally:
                    self.environ = previous

    def test_private_atomic_files(self):
        store = Store(self.root / "storage")
        with store.lock():
            store.write("photo-id", "file-id")
            old = store.path("photo-id").open()
            with old:
                store.write("photo-id", "updated-id")
                self.assertEqual(old.read(), "file-id")
            self.assertEqual(store.read("photo-id"), "updated-id")
            self.assertEqual(stat.S_IMODE(store.path("photo-id").stat().st_mode), 0o600)
            self.assertEqual(
                stat.S_IMODE(store.path("photo-id").parent.stat().st_mode), 0o700
            )

    def test_store_rejects_malformed_json_and_symlink(self):
        store = Store(self.root / "storage")
        store.write("whoop-tokens", "")
        with self.assertRaises(StoreError):
            store.read_json("whoop-tokens")
        outside = self.root / "outside"
        outside.write_text("original")
        store.path("whoop-tokens").unlink()
        store.path("whoop-tokens").symlink_to(outside)
        with self.assertRaises(StoreError):
            store.read("whoop-tokens")
        self.assertEqual(outside.read_text(), "original")

    def test_store_lock_excludes_another_store(self):
        first = Store(self.root / "storage")
        second = Store(self.root / "storage")
        with first.lock(), self.assertRaises(LockBusy), second.lock():
            self.fail("unexpected parallel lock")
        with second.lock():
            self.assertIsNone(second.read("photo-id"))

    def test_hp_formula_and_clamp(self):
        settings = self.settings()
        self.assertEqual(hp(90, 15), 44)
        self.assertEqual(hp(90, 23, settings), 0)
        self.environ["HP_MIN"] = "10"
        self.assertEqual(hp(90, 23, self.settings()), 10)
        self.environ.update(HP_MODE="recovery", HP_MAX="70")
        self.assertEqual(hp(90, None, self.settings()), 70)

    def whoop(self, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        settings = self.settings()
        store = Store(settings.data_dir)
        return Whoop(
            settings, store, client, now=lambda: self.now, sleep=lambda _: None
        ), store

    def test_authorize_validates_callback_before_exchanging_code(self):
        def handler(request):
            self.assertEqual(request.url.path, "/oauth/oauth2/token")
            form = parse_qs(request.content.decode())
            self.assertEqual(form["grant_type"], ["authorization_code"])
            self.assertEqual(form["code"], ["code"])
            self.assertEqual(form["redirect_uri"], ["https://example.test/callback"])
            return httpx.Response(200, json=self.token_response())

        whoop, store = self.whoop(handler)
        query = parse_qs(urlsplit(whoop.authorization_url()).query)
        state = query["state"][0]
        self.assertEqual(len(state), 8)
        self.assertEqual(
            set(query["scope"][0].split()), {"read:recovery", "read:cycles", "offline"}
        )
        params = urlencode({"state": state, "code": "code"})
        with self.assertRaises(WhoopError):
            whoop.authorize(f"https://example.test/other?{params}")
        with self.assertRaises(WhoopError):
            whoop.authorize(f"https://example.test/callback?{params}&state=other")
        self.assertIsNone(store.read("whoop-tokens"))
        whoop.authorize(f"https://example.test/callback?{params}")
        self.assertEqual(
            store.read_json("whoop-tokens")["refresh_token"], "rotated-refresh"
        )
        with self.assertRaises(WhoopError):
            whoop.authorize(f"https://example.test/callback?{params}")

    def test_callback_accepts_echoed_scopes_only_once_in_any_order(self):
        whoop, store = self.whoop(
            lambda _: httpx.Response(200, json=self.token_response())
        )
        state = parse_qs(urlsplit(whoop.authorization_url()).query)["state"][0]
        base = f"https://example.test/callback?state={state}&code=test"
        scope = "offline+read%3Acycles+read%3Arecovery"
        for invalid in (
            "read:cycles",
            scope + "+read:sleep",
            scope + "&scope=" + scope,
            scope + "&other=x",
        ):
            with self.assertRaises(WhoopError):
                whoop.authorize(base + "&scope=" + invalid)
        whoop.authorize(base + "&scope=" + scope)
        self.assertIsNotNone(store.read("whoop-tokens"))

    def test_negative_cycle_id_is_preserved(self):
        def handler(request):
            if request.url.path.endswith("/cycle"):
                return httpx.Response(200, json={"records": [self.cycle(-7)]})
            self.assertEqual(request.url.path, "/developer/v2/cycle/-7/recovery")
            return httpx.Response(
                200,
                json={
                    "cycle_id": -7,
                    "score_state": "SCORED",
                    "score": {"recovery_score": 90},
                },
            )

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        self.assertEqual(whoop.sample().cycle, -7)

    def token_response(self):
        return {
            "access_token": "rotated-access",
            "refresh_token": "rotated-refresh",
            "expires_in": 3600,
        }

    def seed_tokens(self, store, expires=None):
        store.write_json(
            "whoop-tokens",
            {
                "access_token": "old-access",
                "refresh_token": "old-refresh",
                "expires_at": self.now + 100 if expires is None else expires,
            },
        )

    def test_401_refreshes_once_and_persists_rotated_pair_before_read(self):
        def handler(request):
            if request.method == "POST":
                form = parse_qs(request.content.decode())
                self.assertEqual(form["grant_type"], ["refresh_token"])
                self.assertEqual(form["refresh_token"], ["old-refresh"])
                self.assertEqual(form["scope"], ["offline"])
                return httpx.Response(200, json=self.token_response())
            if request.headers["Authorization"] == "Bearer old-access":
                return httpx.Response(401)
            self.assertEqual(request.headers["Authorization"], "Bearer rotated-access")
            saved = store.read_json("whoop-tokens")
            self.assertEqual(saved["access_token"], "rotated-access")
            self.assertEqual(saved["refresh_token"], "rotated-refresh")
            self.assertEqual(saved["expires_at"], self.now + 3600)
            return self.score_response(request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        sample = whoop.sample()
        self.assertEqual(
            (sample.cycle, sample.recovery, sample.strain, sample.hp), (7, 90, 15, 44)
        )

    def test_second_401_requires_authorization(self):
        def handler(request):
            if request.method == "POST":
                self.assertIn(b"refresh_token=old-refresh", request.content)
                return httpx.Response(200, json=self.token_response())
            return httpx.Response(401)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        with self.assertRaises(AuthorizationRequired):
            whoop.sample()

    def test_expired_token_refreshes_before_api(self):
        def handler(request):
            if request.method == "POST":
                return httpx.Response(200, json=self.token_response())
            self.assertEqual(request.headers["Authorization"], "Bearer rotated-access")
            return self.score_response(request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store, expires=self.now)
        self.assertEqual(whoop.sample().hp, 44)

    def test_ambiguous_refresh_is_not_retried_and_error_is_redacted(self):
        posts = []

        def handler(request):
            self.assertEqual(request.method, "POST")
            posts.append(request)
            raise httpx.ReadTimeout("old-refresh secret", request=request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store, expires=self.now)
        with self.assertRaises(WhoopError) as error:
            whoop.sample()
        self.assertNotIn("old-refresh", str(error.exception))
        self.assertEqual(len(posts), 1)

    def test_safe_reads_retry_transient_failures(self):
        statuses = iter((503, 429))

        def handler(request):
            status = next(statuses, None)
            if status is not None:
                return httpx.Response(status, headers={"Retry-After": "0"})
            return self.score_response(request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        self.assertEqual(whoop.sample().hp, 44)

    def test_interrupted_short_retry_defers_requests_after_restart(self):
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "8"})
            return self.score_response(request)

        def stop(delay):
            raise SystemExit

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        whoop.sleep = stop
        with self.assertRaises(SystemExit):
            whoop.sample()
        self.now += 7
        restarted, _ = self.whoop(handler)
        with self.assertRaises(WhoopError):
            restarted.sample()
        self.assertEqual(len(calls), 1)
        self.now += 1
        self.assertEqual(restarted.sample().hp, 44)

    def test_rate_limit_defers_later_polls_even_after_restart(self):
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "3600"})
            return self.score_response(request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store, expires=self.now + 7200)
        with self.assertRaises(WhoopError):
            whoop.sample()
        self.assertEqual(len(calls), 1)

        self.now += 900
        restarted, _ = self.whoop(handler)
        with self.assertRaises(WhoopError):
            restarted.sample()
        self.assertEqual(len(calls), 1)

        self.now += 2700
        self.assertEqual(restarted.sample().hp, 44)

    def test_skips_calibration_and_mismatched_recovery(self):
        for state, recovery_cycle in [("CALIBRATING", 7), ("SCORED", 6)]:
            with self.subTest(state=state, cycle=recovery_cycle):
                whoop, store = self.whoop(
                    lambda request, state=state, cycle=recovery_cycle: (
                        self.score_response(
                            request,
                            state=state,
                            recovery_cycle=cycle,
                        )
                    ),
                )
                self.seed_tokens(store)
                with self.assertRaises(DataUnavailable):
                    whoop.sample()

    def test_skips_numeric_recovery_while_user_is_calibrating(self):
        whoop, store = self.whoop(
            lambda request: self.score_response(request, user_calibrating=True)
        )
        self.seed_tokens(store)
        with self.assertRaises(DataUnavailable):
            whoop.sample()

    def test_rejects_closed_cycle_on_initial_read_and_recheck(self):
        closed = "2023-11-12T12:00:00Z"
        for first_end in (closed, None):
            with self.subTest(first_end=first_end):
                ends = iter((first_end, closed))

                def handler(request, ends=ends):
                    if request.url.path.endswith("/cycle"):
                        cycle = dict(self.cycle(7), end=next(ends))
                        return httpx.Response(200, json={"records": [cycle]})
                    return self.score_response(request)

                whoop, store = self.whoop(handler)
                self.seed_tokens(store)
                with self.assertRaises(DataUnavailable):
                    whoop.sample()

    def test_skips_when_cycle_changes_during_read(self):
        cycle_ids = iter((7, 8))

        def handler(request):
            if request.url.path.endswith("/cycle"):
                return httpx.Response(
                    200, json={"records": [self.cycle(next(cycle_ids))]}
                )
            return self.score_response(request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        with self.assertRaises(DataUnavailable):
            whoop.sample()

    def test_recovery_mode_allows_missing_cycle_strain(self):
        def handler(request):
            if request.url.path.endswith("/cycle"):
                cycle = self.cycle(7)
                cycle.update(score_state="PENDING_SCORE", score=None)
                return httpx.Response(200, json={"records": [cycle]})
            return self.score_response(request)

        whoop, store = self.whoop(handler)
        self.seed_tokens(store)
        with self.assertRaises(DataUnavailable):
            whoop.sample()
        self.environ["HP_MODE"] = "recovery"
        whoop, _ = self.whoop(handler)
        self.assertEqual(whoop.sample().hp, 90)
        self.assertIsNone(whoop.sample().strain)

    @staticmethod
    def cycle(cycle_id):
        return {
            "id": cycle_id,
            "user_id": 123,
            "end": None,
            "score_state": "SCORED",
            "score": {"strain": 15},
        }

    def score_response(
        self, request, state="SCORED", recovery_cycle=7, user_calibrating=False
    ):
        if request.url.path == "/developer/v2/cycle":
            self.assertEqual(request.url.params["limit"], "1")
            return httpx.Response(
                200, json={"records": [self.cycle(7)], "next_token": None}
            )
        self.assertEqual(request.url.path, "/developer/v2/cycle/7/recovery")
        return httpx.Response(
            200,
            json={
                "cycle_id": recovery_cycle,
                "user_id": 123,
                "score_state": state,
                "score": {
                    "user_calibrating": user_calibrating,
                    "recovery_score": 90,
                },
            },
        )


if __name__ == "__main__":
    unittest.main()
