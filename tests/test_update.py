"""Archway.exe updating itself: what is taken, what is refused, and the swap."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import update                                                # noqa: E402
from archway.httpd import HttpError                                       # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from tests.test_local import Sandbox                                      # noqa: E402

NEW = b"MZ the new program"


class Updating(Sandbox, unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.exe = self.file("app", "Archway.exe", content=b"MZ the old program")[1]
        self.release = {"tag_name": "v9.0.0", "draft": False, "prerelease": False, "assets": [
            {"name": "archway.apworld", "browser_download_url": "x"},
            {"name": "Archway.exe", "browser_download_url": update.FILES + "v9.0.0/Archway.exe", "digest": "sha256:" + hashlib.sha256(NEW).hexdigest()}]}
        self.content, self.says, self.fetched = NEW, "Archway 9.0.0", []
        for name, stand_in in (("_http_get", lambda url, _t: json.dumps(self.release)),
                               ("_http_fetch", lambda url, _t, _l: (self.fetched.append(url), (self.content, ""))[1])):
            patcher = mock.patch.object(update.roomlib, name, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(update, "reported_version", lambda _exe: self.says)
        patcher.start()
        self.addCleanup(patcher.stop)

    def updater(self) -> update.Updater:
        self.told: list = []
        return update.Updater(lambda _kind, data: self.told.append(data["update"]["state"]), exe=self.exe)

    def files(self) -> list[str]:
        return sorted(os.listdir(os.path.dirname(self.exe)))

    def read(self) -> bytes:
        with open(self.exe, "rb") as handle:
            return handle.read()

    def test_versions_are_compared_as_numbers(self) -> None:
        self.assertGreater(update.number("v0.3.10"), update.number("0.3.9"))
        self.assertEqual([update.number(v) for v in ("v0.4.0-test1", "latest", "", "4")], [(), (), (), ()])

    async def test_from_old_to_new(self) -> None:
        updater = self.updater()
        await updater.check()
        self.assertEqual((updater.state, updater.version, self.told), ("ready", "9.0.0", ["checking", "downloading", "ready"]))
        self.assertEqual(self.read(), b"MZ the old program")                        # untouched while it runs
        await updater.check()
        self.assertEqual(len(self.fetched), 1)
        self.assertTrue(updater.swap())
        self.assertEqual((self.read(), self.files()), (NEW, ["Archway.exe", "Archway.old.exe"]))
        await self.updater().tidy()
        self.assertEqual(self.files(), ["Archway.exe"])

    async def test_a_download_left_from_last_time_is_used(self) -> None:
        await self.updater().check()
        again = self.updater()
        await again.check()
        self.assertEqual((again.state, len(self.fetched)), ("ready", 1))

    async def test_what_is_not_taken(self) -> None:
        asset = self.release["assets"][1]
        cases = {
            "same version": (lambda: self.release.update(tag_name="v" + update.__version__), "latest"),
            "older": (lambda: self.release.update(tag_name="v0.1.0"), "latest"),
            "test version": (lambda: self.release.update(prerelease=True), "latest"),
            "odd name": (lambda: self.release.update(tag_name="nightly"), "latest"),
            "damaged": (lambda: setattr(self, "content", NEW + b"!"), "failed"),
            "no checksum": (lambda: asset.pop("digest"), "failed"),
            "from elsewhere": (lambda: asset.update(browser_download_url="https://example.com/Archway.exe"), "failed"),
            "does not start": (lambda: setattr(self, "says", ""), "failed"),
            "says another version": (lambda: setattr(self, "says", "Archway 8.0.0"), "failed"),
            "no program in it": (lambda: self.release["assets"].pop(), "failed"),
            "not a release": (lambda: self.release.clear(), "failed"),
        }
        before = json.dumps(self.release)
        for name, (change, state) in cases.items():
            self.release.clear()
            self.release.update(json.loads(before))
            asset = self.release["assets"][1]
            self.content, self.says = NEW, "Archway 9.0.0"
            change()
            updater = self.updater()
            await updater.check()
            self.assertEqual(updater.state, state, name)
            self.assertFalse(updater.swap(), name)
            self.assertEqual((self.read(), self.files()), (b"MZ the old program", ["Archway.exe"]), name)

    async def test_a_swap_that_fails_leaves_the_old_program(self) -> None:
        updater = self.updater()
        await updater.check()
        real = os.replace

        def refuse(source: str, target: str) -> None:
            if source == updater.staged:
                raise PermissionError("in use")
            real(source, target)
        with mock.patch.object(update.os, "replace", refuse):
            self.assertFalse(updater.swap())
        self.assertEqual(self.read(), b"MZ the old program")

    async def test_a_folder_it_may_not_change(self) -> None:
        updater = self.updater()
        updater.staged = os.path.join(self.dir, "app")                              # a folder: cannot be opened as a file
        await updater.check()
        self.assertEqual((updater.state, self.fetched), ("blocked", []))

    async def test_not_while_a_game_runs(self) -> None:
        hub = Hub(self.config(games=[{"profile": "sm64ex", "slot": "Me"}]), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False,
                  cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        self.assertEqual(hub.snapshot()["update"]["state"], "off")                  # from source there is nothing to replace
        hub.updater.state = "ready"
        with mock.patch.object(hub.launcher, "running", lambda _id: True), self.assertRaises(HttpError):
            hub.update_now()
        self.assertFalse(hub.stop.is_set())
        hub.update_now()
        self.assertTrue(hub.stop.is_set() and hub.updater.restart)

    def test_the_new_copy_takes_the_page_over_once(self) -> None:
        with mock.patch.dict(os.environ, {update.RESUME: "4711:secret", "PYINSTALLER_RESET_ENVIRONMENT": "1"}):
            self.assertEqual((update.resumed(), update.resumed()), ((4711, "secret"), None))
            self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", os.environ)


if __name__ == "__main__":
    unittest.main()
