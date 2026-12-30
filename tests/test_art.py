"""Game pictures: Steam's own, the player's, and nothing else."""
from __future__ import annotations

import os
import sys
import unittest
import urllib.error
import urllib.request
import asyncio
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from archway import art, steam as steamlib                                         # noqa: E402
from archway.httpd import HttpServer                                      # noqa: E402
from archway.hub import Hub                                               # noqa: E402
from tests.test_local import Sandbox, post                                # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
JPG = b"\xff\xd8\xff" + b"0" * 20


def fetch(url: str) -> tuple[int, str, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            return answer.status, answer.headers["Content-Type"], answer.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, "", b""


class Pictures(Sandbox):
    def test_every_place_steam_keeps_them(self) -> None:
        for number, parts in enumerate((("5", "library_600x900.jpg"), ("5", "abc", "library_capsule.jpg"), ("5_library_600x900.jpg",))):
            steam = os.path.join(self.dir, f"steam{number}")
            path = self.file(f"steam{number}", "appcache", "librarycache", *parts, content=JPG)[1]
            found = art.steam_picture("cover", [4, 5], [os.path.join(steam, "steamapps")])
            self.assertEqual(os.path.normpath(found), os.path.normpath(path))
        self.assertEqual(art.steam_picture("hero", [5], [os.path.join(self.dir, "steam0", "steamapps")]), "")

    def test_own_picture_is_a_copy_and_replaces_the_last(self) -> None:
        store = art.Art(os.path.join(self.dir, "archway-art"))
        first, second = self.file("a.png", content=PNG)[1], self.file("b.txt", content=JPG)[1]      # the name does not matter
        store.choose("Skul: The Hero Slayer", first)
        store.choose("Skul: The Hero Slayer", second)
        self.assertEqual(os.listdir(store.folder), ["Skul_ The Hero Slayer.jpg"])
        store.forget("Skul: The Hero Slayer")
        self.assertEqual((os.listdir(store.folder), os.path.isfile(first), os.path.isfile(second)), ([], True, True))

    def test_only_pictures_are_taken(self) -> None:
        store = art.Art(os.path.join(self.dir, "archway-art"))
        for content in (b"<svg onload='x'>", b"<html>", b""):
            with self.assertRaises(art.ArtError):
                store.choose("x", self.file("x.png", content=content)[1])
        with mock.patch.object(art, "MAX_BYTES", 10), self.assertRaises(art.ArtError):
            store.choose("x", self.file("x.png", content=PNG)[1])


class ArtHub(Sandbox, unittest.IsolatedAsyncioTestCase):
    async def test_page_flow(self) -> None:
        self.file("steam", "appcache", "librarycache", "814370", "library_hero.jpg", content=JPG)
        patcher = mock.patch.object(steamlib, "steam_libraries", lambda: [os.path.join(self.dir, "steam", "steamapps")])
        patcher.start()
        self.addCleanup(patcher.stop)
        hub = Hub(self.config(games=[{"profile": "monster_sanctuary", "slot": "Me"}, {"profile": "sm64ex", "slot": "Two"}]), self.profiles,
                  ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
        self.addAsyncCleanup(hub.shutdown)
        server = HttpServer("tok")
        hub.register(server)
        self.addAsyncCleanup(server.stop)
        base = f"http://127.0.0.1:{await server.start()}/api/games"
        await hub.refresh_setup()

        view = hub.game_view(hub.config.games[0])["art"]
        self.assertEqual((bool(view["hero"]), view["cover"], view["own"]), (True, "", False))
        self.assertEqual(await asyncio.to_thread(fetch, f"{base}/me/art/hero?t=tok"), (200, "image/jpeg", JPG))
        self.assertEqual((await asyncio.to_thread(fetch, f"{base}/me/art/hero"))[0], 403)
        self.assertEqual((await asyncio.to_thread(fetch, f"{base}/me/art/cover?t=tok"))[0], 404)

        mine = self.file("mine.png", content=PNG)[1]
        status, body = await post(server.port, "/api/games/two/art", {"path": mine})
        self.assertEqual((status, body["art"]["own"]), (200, True))
        self.assertEqual(await asyncio.to_thread(fetch, f"{base}/two/art/cover?t=tok"), (200, "image/png", PNG))
        status, body = await post(server.port, "/api/games/two/art", {"path": os.path.join(self.dir, "none.png")})
        self.assertEqual(status, 409)
        _status, body = await post(server.port, "/api/games/two/art", {"path": ""})
        self.assertEqual(body["art"], {"own": False, "at": 25, "cover": "", "hero": ""})

    async def test_missing_pictures_are_fetched_once(self) -> None:
        patcher = mock.patch.object(steamlib, "steam_libraries", lambda: [])
        patcher.start()
        self.addCleanup(patcher.stop)
        games = [{"profile": "monster_sanctuary", "slot": "Me"}, {"profile": "sm64ex", "slot": "Two"}, {"profile": "ap_component", "slot": "Three"}]

        def start() -> Hub:
            hub = Hub(self.config(games=games), self.profiles, ap_dir=self.ap_dir, inside_archipelago=False, cache_dir=os.path.join(self.dir, "cache"))
            self.addAsyncCleanup(hub.shutdown)
            return hub

        async def settle(hub: Hub) -> None:
            await hub.refresh_art()
            while hub._tasks:
                await asyncio.gather(*hub._tasks)

        steam, igdb = art.STEAM_SITE.format(814370, "library_600x900.jpg"), art.IGDB_SITE.format("1080p", "ar3na7")
        self.web = {steam: JPG, igdb: b"<html>gone</html>"}
        hub = start()
        await settle(hub)
        self.assertEqual([bool(hub.art_view(g["id"])["cover"]) for g in hub.config.games], [True, False, False])
        self.assertEqual(hub.art_view("two")["hero"], "")                                    # not a picture: not kept
        self.assertEqual((len(self.asked), all(url.startswith("https://") for url in self.asked)), (4, True))
        await settle(hub)
        self.assertEqual(len(self.asked), 4)                                                 # not asked again until the next start

        self.web[igdb] = PNG
        hub = start()
        await settle(hub)
        self.assertEqual((bool(hub.art_view("two")["hero"]), hub.art_view("two")["at"], hub.art_view("me")["at"]), (True, 47, 25))
        self.assertNotIn(steam, self.asked[4:])                                              # that one was kept


if __name__ == "__main__":
    unittest.main()
