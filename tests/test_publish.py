import json
import tempfile
import unittest
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from health.avatar import AvatarError, matches, preview, render
from health.config import Settings
from health.publish import Publisher, PublishError
from health.store import Store, StoreError
from health.telegram import Bot, Denied, Photo, SafeRetry, TelegramError
from health.whoop import Sample


def thumbnail(data, size=160):
    output = BytesIO()
    with Image.open(BytesIO(data)) as image:
        image.resize((size, size)).save(output, "JPEG", quality=75)
    return output.getvalue()


class FakeBot:
    def __init__(self):
        self.visible = None
        self.actions = []
        self.files = []
        self.failures = []
        self.enabled = True

    def verify(self, connection):
        if not self.enabled:
            raise Denied("permission revoked")

    def photo(self):
        return self.visible

    def remove(self, connection):
        self.actions.append("remove")
        self.visible = None

    def upload(self, connection, data):
        self.actions.append("set")
        self.files.append(data)
        failure = self.failures.pop(0) if self.failures else None
        if failure and failure != "lost":
            raise failure
        self.visible = Photo(f"id-{len(self.files)}", thumbnail(data))
        if failure:
            raise TelegramError("timeout")


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.settings = Settings.load(
            root / ".env",
            {
                "WHOOP_CLIENT_ID": "id",
                "WHOOP_CLIENT_SECRET": "secret",
                "WHOOP_REDIRECT_URI": "https://example.test/",
                "TG_BOT_TOKEN": "123:private",
                "TG_OWNER_USER_ID": "42",
                "DATA_DIR": str(root / "data"),
                "OUTPUT_PATH": str(root / "out/preview.jpg"),
                "AVATAR_PATH": str(root / "faces"),
            },
        )
        self.settings.avatar_path.mkdir()
        for band, color in [(60, "red"), (80, "blue"), (100, "green")]:
            Image.new("RGB", (600, 512), color).save(
                self.settings.avatar_path / f"face-{band}.png"
            )
        self.store = Store(self.settings.data_dir)
        self.now = 1700000000
        self.waits = []

    def sleep(self, delay):
        self.waits.append(delay)
        self.now += delay


class Publication(Fixture):
    def setUp(self):
        super().setUp()
        self.bot = FakeBot()
        self.store.write("business-connection", "abc")
        self.sample = Sample(10, 63, None, 63)
        self.publisher = self.restart()

    def restart(self):
        return Publisher(
            self.settings, self.store, self.bot, now=lambda: self.now, sleep=self.sleep
        )

    def activate(self):
        self.assertEqual(self.publisher.publish(self.sample, resume=True), "published")
        self.assertEqual(self.bot.actions, ["set"])
        self.bot.actions.clear()

    def test_preview_matches_first_upload_without_activation(self):
        path = preview(self.settings, 63)
        with Image.open(path) as image:
            self.assertEqual(
                (image.format, image.mode, image.size), ("JPEG", "RGB", (512, 512))
            )
            self.assertGreater(image.getpixel((10, 10))[2], 240)
        self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, [])
        self.activate()
        self.assertEqual(self.bot.files, [path.read_bytes()])
        self.assertFalse(self.store.path("pending.jpg").exists())

    def test_recompressed_thumbnail_must_match_the_digit(self):
        settings = replace(
            self.settings, avatar_path=self.settings.avatar_path / "face-80.png"
        )
        sent = render(settings, 85)
        other = render(settings, 88)
        for size in (160, 320, 512, 640):
            with self.subTest(size=size):
                self.assertTrue(matches(sent, thumbnail(sent, size)))
                self.assertFalse(matches(sent, thumbnail(other, size)))

    def test_small_recompressed_ring_on_example_avatar(self):
        settings = replace(
            self.settings,
            avatar_path=Path(__file__).resolve().parents[1]
            / "assets/faces-example/face-80.png",
            shape="ring",
            place="bottom-center",
        )
        sent = render(settings, 88)
        self.assertTrue(matches(sent, thumbnail(sent)))

    def test_failed_preflight_allows_owned_photo_replacement_on_resume(self):
        self.activate()
        with (
            patch.object(
                self.bot,
                "photo",
                side_effect=[self.bot.visible, TelegramError("timeout")],
            ),
            self.assertRaises(TelegramError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, [])
        self.restart().publish(self.sample, resume=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])

    def test_threshold_interval_and_cycle(self):
        self.activate()
        self.publisher.publish(replace(self.sample, hp=58))
        self.now += 3600
        self.publisher.publish(replace(self.sample, hp=59))
        self.assertEqual(self.bot.actions, [])
        self.publisher.publish(replace(self.sample, hp=58))
        self.publisher.publish(replace(self.sample, hp=58, cycle=11))
        self.assertEqual(self.bot.actions, ["remove", "set"] * 2)

    def test_retry_reuses_jpeg_and_never_repeats_removal(self):
        self.activate()
        self.bot.failures = [SafeRetry()]
        self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.waits, [5])
        self.assertEqual(self.bot.actions, ["remove", "set", "set"])
        self.assertEqual(self.bot.files[-2], self.bot.files[-1])

    def test_changed_visible_photo_during_backoff(self):
        self.activate()
        self.bot.failures = [SafeRetry()]

        def change(delay):
            self.sleep(delay)
            self.bot.visible = Photo("other", thumbnail(self.bot.files[0]))

        with (
            patch.object(self.publisher, "sleep", change),
            self.assertRaises(PublishError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])
        self.assertTrue(self.restart().reason())

    def test_retry_limit_and_resume_after_confirmed_removal(self):
        self.activate()
        old = self.bot.visible
        self.bot.failures = [SafeRetry() for _ in range(4)]
        with self.assertRaises(PublishError):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.waits, [5, 10, 20])
        self.bot.visible = old
        self.now += 60
        self.restart().publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove"] + ["set"] * 4)
        with self.assertRaises(PublishError):
            self.restart().publish(self.sample, resume=True)
        self.assertEqual(self.bot.actions, ["remove"] + ["set"] * 4)
        self.bot.visible = None
        self.restart().resume(lambda: self.fail("WHOOP accessed during recovery"))
        self.assertEqual(self.bot.actions, ["remove"] + ["set"] * 5)
        self.assertEqual(self.bot.files[-1], self.bot.files[-2])

    def test_lost_acknowledgement_reconciles_without_second_upload(self):
        self.activate()
        self.bot.failures = ["lost"]
        self.assertEqual(self.publisher.publish(self.sample, force=True), "published")
        self.assertEqual(self.bot.actions, ["remove", "set"])

    def test_stale_removed_id_cannot_confirm_lost_acknowledgement(self):
        self.activate()
        old = self.bot.visible
        self.bot.failures = [TelegramError("timeout")]

        def stale(delay):
            self.sleep(delay)
            self.bot.visible = old

        with (
            patch.object(self.publisher, "sleep", stale),
            self.assertRaises(PublishError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])
        self.assertTrue(self.restart().reason())

    def test_resume_cannot_reconcile_against_removed_id(self):
        self.activate()
        old = self.bot.visible
        self.bot.failures = [TelegramError("timeout")]
        with self.assertRaises(PublishError):
            self.publisher.publish(self.sample, force=True)
        self.bot.visible = old
        with self.assertRaises(PublishError):
            self.restart().publish(self.sample, resume=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])
        self.assertTrue(self.store.read("paused"))

    def test_ambiguous_failure_only_retries_reads(self):
        self.activate()
        self.bot.failures = [TelegramError("unknown")]
        with self.assertRaises(PublishError):
            self.publisher.publish(self.sample, force=True)
        self.restart().publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])

    def test_damaged_history_blocks_force(self):
        self.activate()
        for key, bad in [
            ("photo-id", "123"),
            ("last-cycle", ""),
            ("last-hp", "64"),
            ("last-published", "nan"),
            ("paused", ""),
            ("publishing", ""),
        ]:
            with self.subTest(key=key):
                original = self.store.read(key)
                self.store.write(key, bad)
                self.restart().publish(self.sample, force=True)
                self.assertEqual(self.bot.actions, [])
                if original is None:
                    self.store.remove(key)
                else:
                    self.store.write(key, original)

    def test_manual_photo_requires_resume_and_survives(self):
        self.activate()
        self.bot.visible = Photo("manual", self.bot.visible.data)
        with self.assertRaises(PublishError):
            self.publisher.publish(self.sample, force=True)
        self.assertTrue(self.restart().reason())
        self.assertEqual(self.bot.actions, [])
        self.restart().publish(self.sample, resume=True)
        self.assertEqual(self.bot.actions, ["set"])

    def test_revoked_permission_pauses(self):
        self.activate()
        self.bot.enabled = False
        with self.assertRaises(Denied):
            self.publisher.publish(self.sample, force=True)
        self.bot.enabled = True
        self.restart().publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, [])

    def test_invalid_source_prevents_removal(self):
        self.activate()
        (self.settings.avatar_path / "face-80.png").write_bytes(b"bad")
        with self.assertRaises(AvatarError):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, [])

    def test_hidden_photo_and_changed_fingerprint_pause(self):
        self.activate()
        photo = self.bot.visible
        for item in (None, Photo(photo.id, preview(self.settings, 50).read_bytes())):
            self.bot.visible = item
            with self.assertRaises(PublishError):
                self.publisher.publish(self.sample, force=True)
            self.assertTrue(self.store.read("paused"))
            self.store.remove("paused")
        self.assertEqual(self.bot.actions, [])

    def test_ambiguous_removal_is_never_reissued(self):
        self.activate()

        def timeout(connection):
            self.bot.actions.append("remove")
            raise TelegramError("timeout")

        with (
            patch.object(self.bot, "remove", timeout),
            self.assertRaises(TelegramError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.assertTrue(self.store.read("paused"))
        self.restart().publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove"])
        self.restart().publish(self.sample, resume=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])

    def test_second_identity_check_prevents_racing_removal(self):
        self.activate()
        with (
            patch.object(self.bot, "photo", side_effect=[self.bot.visible, None]),
            self.assertRaises(PublishError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, [])

    def test_corrupt_pending_file_prevents_retry(self):
        self.activate()
        self.bot.failures = [SafeRetry()]

        def tamper(delay):
            self.sleep(delay)
            self.store.write_bytes("pending.jpg", b"corrupt")

        with (
            patch.object(self.publisher, "sleep", tamper),
            self.assertRaises(PublishError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])

    def test_changed_binding_requires_resume(self):
        self.activate()
        self.store.write("business-connection", "def")
        self.restart().publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, [])

    def test_crash_mid_commit_blocks_deletion(self):
        self.activate()
        write = self.store.write

        def interrupt(name, value):
            if name == "last-hp":
                raise StoreError("disk full")
            write(name, value)

        with (
            patch.object(self.store, "write", interrupt),
            self.assertRaises(StoreError),
        ):
            self.publisher.publish(self.sample, force=True)
        self.restart().publish(self.sample, force=True)
        self.assertEqual(self.bot.actions, ["remove", "set"])

        self.restart().resume(lambda: self.fail("WHOOP accessed during recovery"))
        self.assertEqual(self.bot.actions, ["remove", "set"])
        self.assertIsNone(self.restart().reason())

    def test_resume_removed_without_whoop_or_rerender(self):
        self.activate()
        with (
            patch.object(self.publisher, "_upload", side_effect=StoreError),
            self.assertRaises(StoreError),
        ):
            self.publisher.publish(replace(self.sample, hp=51), force=True)
        expected = self.store.read_bytes("pending.jpg")
        self.assertEqual(self.store.read_json("publishing")["phase"], "removed")
        self.assertEqual(self.bot.actions, ["remove"])

        def resume():
            return self.restart().resume(lambda: self.fail("unexpected sample"))

        self.bot.enabled = False
        with self.assertRaises(Denied):
            resume()
        self.bot.enabled = True
        self.store.write("business-connection", "changed")
        with self.assertRaises(PublishError):
            resume()
        self.store.write("business-connection", "abc")
        self.bot.visible = Photo("manual", thumbnail(expected))
        with self.assertRaises(PublishError):
            resume()
        self.bot.visible = None
        self.store.write_bytes("pending.jpg", b"corrupt")
        with self.assertRaises(PublishError):
            resume()
        self.assertTrue(self.store.read("paused"))
        self.store.write_bytes("pending.jpg", expected)
        with patch("health.avatar.render", side_effect=AssertionError):
            self.assertEqual(resume(), "published")
        self.assertEqual(self.bot.actions, ["remove", "set"])
        self.assertEqual(self.store.read("last-hp"), "51")
        self.assertEqual(self.bot.files[-1], expected)

    def test_explicit_resume_after_ambiguous_upload_requires_unchanged_baseline(self):
        self.activate()
        self.bot.failures = [TelegramError("unknown")]
        with self.assertRaises(PublishError):
            self.publisher.publish(self.sample, force=True)
        self.bot.visible = Photo("manual", preview(self.settings, 99).read_bytes())
        with self.assertRaises(PublishError):
            self.restart().resume(lambda: self.fail("unexpected sample"))
        self.assertEqual(self.bot.actions, ["remove", "set"])
        self.bot.visible = None
        journal = self.store.read_json("publishing")
        self.store.write_json("publishing", dict(journal, hp=99))
        with self.assertRaises(PublishError):
            self.restart().resume(lambda: self.fail("unexpected sample"))
        self.store.write_json("publishing", journal)
        self.restart().resume(lambda: self.fail("unexpected sample"))
        self.assertEqual(self.bot.actions, ["remove", "set", "set"])
        self.assertEqual(self.bot.files[-1], self.bot.files[-2])


class Telegram(Fixture):
    def bot(self, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        return Bot(
            self.settings, self.store, client, now=lambda: self.now, sleep=self.sleep
        )

    def test_connect_ignores_other_users_and_checks_rights(self):
        owner = {
            "id": "abc",
            "user": {"id": 42},
            "is_enabled": True,
            "rights": {"can_edit_profile_photo": True},
        }

        def handle(req):
            if req.url.path.endswith("/getUpdates"):
                self.assertEqual(
                    json.loads(req.url.params["allowed_updates"]),
                    ["business_connection"],
                )
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "result": [
                            {
                                "update_id": 1,
                                "business_connection": {"id": "def", "user": {"id": 9}},
                            },
                            {"update_id": 2, "business_connection": owner},
                        ],
                    },
                )
            self.assertTrue(req.url.path.endswith("/getBusinessConnection"))
            self.assertEqual(req.url.params["business_connection_id"], "abc")
            return httpx.Response(200, json={"ok": True, "result": owner})

        bot = self.bot(handle)
        bot.connect()
        self.assertEqual(self.store.read("business-connection"), "abc")
        self.assertTrue(self.store.read("paused"))
        owner["rights"] = {}
        with self.assertRaises(Denied):
            bot.verify("abc")

    def test_connect_advances_past_full_page_of_stale_updates(self):
        owner = {
            "id": "new",
            "user": {"id": 42},
            "is_enabled": True,
            "rights": {"can_edit_profile_photo": True},
        }
        pages = [
            [
                {"update_id": i, "business_connection": dict(owner, id="old")}
                for i in range(51, 151)
            ],
            [{"update_id": 151, "business_connection": owner}],
        ]

        def handle(req):
            if req.url.path.endswith("/getUpdates"):
                if len(pages) == 1:
                    self.assertEqual(req.url.params["offset"], "151")
                    self.assertEqual(req.url.params["timeout"], "0")
                return httpx.Response(200, json={"ok": True, "result": pages.pop(0)})
            self.assertEqual(req.url.params["business_connection_id"], "new")
            return httpx.Response(200, json={"ok": True, "result": owner})

        self.bot(handle).connect()
        self.assertEqual(self.store.read("business-connection"), "new")

    def test_photo_and_multipart_upload(self):
        data = preview(self.settings, 63).read_bytes()

        def handle(req):
            method = req.url.path.split("/")[-1]
            if method == "getUserProfilePhotos":
                result = {
                    "total_count": 1,
                    "photos": [
                        [
                            {
                                "file_id": "a",
                                "file_unique_id": "small",
                                "width": 160,
                                "height": 160,
                            },
                            {
                                "file_id": "b",
                                "file_unique_id": "large",
                                "width": 512,
                                "height": 512,
                            },
                        ]
                    ],
                }
            elif method == "getFile":
                self.assertEqual(req.url.params["file_id"], "b")
                result = {"file_path": "photos/image.jpg"}
            elif method == "image.jpg":
                return httpx.Response(200, content=data)
            elif method == "setBusinessAccountProfilePhoto":
                self.assertIn(b"attach://avatar", req.content)
                self.assertIn(b"image/jpeg", req.content)
                self.assertIn(data, req.content)
                self.assertIn(b"false", req.content)
                result = True
            else:
                self.assertEqual(method, "removeBusinessAccountProfilePhoto")
                self.assertIs(json.loads(req.content)["is_public"], False)
                result = True
            return httpx.Response(200, json={"ok": True, "result": result})

        bot = self.bot(handle)
        self.assertEqual(bot.photo(), Photo("large", data))
        bot.remove("abc")
        bot.upload("abc", data)

    def test_retry_after_persists_across_clients(self):
        def handle(req):
            return httpx.Response(
                429,
                json={
                    "ok": False,
                    "error_code": 429,
                    "parameters": {"retry_after": 90},
                },
            )

        with self.assertRaises(SafeRetry):
            self.bot(handle).upload("abc", b"jpeg")
        self.now += 89
        with self.assertRaises(TelegramError):
            self.bot(lambda req: self.fail("early request")).verify("abc")

    def test_ambiguous_photo_size_cannot_be_identity(self):
        def handle(req):
            if req.url.path.endswith("/getUserProfilePhotos"):
                result = {
                    "total_count": 1,
                    "photos": [
                        [
                            {
                                "width": 0,
                                "height": 0,
                                "file_id": "a",
                                "file_unique_id": "id",
                            }
                        ]
                    ],
                }
            else:
                self.fail("malformed size must stop profile lookup")
            return httpx.Response(200, json={"ok": True, "result": result})

        with self.assertRaises(TelegramError):
            self.bot(handle).photo()

    def test_5xx_retries_reads_only(self):
        calls = []

        def handle(req):
            calls.append(req.method)
            return httpx.Response(502)

        bot = self.bot(handle)
        with self.assertRaises(TelegramError):
            bot.verify("abc")
        with self.assertRaises(TelegramError) as caught:
            bot.upload("abc", b"jpeg")
        self.assertNotIsInstance(caught.exception, SafeRetry)
        self.assertEqual(calls, ["GET"] * 4 + ["POST"])
        self.assertEqual(self.waits, [5, 10, 20])

    def test_post_error_classification_and_redaction(self):
        def fail(req):
            raise error("123:private")

        for error, expected in [
            (httpx.ConnectTimeout, SafeRetry),
            (httpx.ReadTimeout, TelegramError),
            (httpx.WriteError, TelegramError),
        ]:
            with self.assertRaises(TelegramError) as caught:
                self.bot(fail).upload("abc", b"jpeg")
            self.assertIs(type(caught.exception), expected)
            self.assertNotIn("private", str(caught.exception))
