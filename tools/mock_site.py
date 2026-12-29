"""Stand-in for the Archipelago site's room page and room_status API.

Lets you test room-check.ps1's "port moved" and "room asleep" paths without a
room that is really asleep. It listens on this computer only.

    python mock_site.py LIVE_PORT [DEAD_PORT]

LIVE_PORT  a port on which a real room is answering right now (for the address
           room-check should end up with)
DEAD_PORT  a port on which nothing answers (default 38282)

Then point AP_ROOM_URL in a TEST copy of connection.cmd at one of:

    http://127.0.0.1:8765/room/UPxxxxxxxx     site reports LIVE_PORT at once
    http://127.0.0.1:8765/room/SLEEPxxxxx     site reports DEAD_PORT until the room
                                              page has been opened and the API polled
                                              twice, then LIVE_PORT
    http://127.0.0.1:8765/room/NEVERxxxxx     site always reports DEAD_PORT

and set AP_HOST in that copy to archipelago.gg:DEAD_PORT.
room-check.ps1 accepts plain http only for localhost / 127.0.0.1.
"""
import html
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

LIVE_PORT = 38281           # set from the command line below; the tests set these directly
DEAD_PORT = 38282
PLAYERS = []                # [[slot name, game], ...] as the real site lists a room's slots
TRACKER = {}                # what /api/tracker, /api/static_tracker, /api/datapackage and /generic_tracker answer, by path
FILES = {}                  # slot number -> (file name, content) of the slots that have a patch file
state = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (self.log_date_time_string(), fmt % args))
        sys.stdout.flush()

    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if len(parts) == 2 and parts[0] == "room":
            # "opening the room page": this is what wakes a room on the real site
            s = state.setdefault(parts[1], {"woken": False, "polls": 0})
            s["woken"] = True
            s["polls"] = 0
            # the same table as the real page: id, name, game, download link, tracker
            rows = "".join(
                '<tr>\n <td>%d</td>\n <td data-tooltip="Connect"><a href="archipelago://x">%s</a></td>\n <td>%s</td>\n'
                ' <td>%s</td>\n <td><a href="/tracker/x/0/%d">Tracker</a></td>\n</tr>' % (
                    n, html.escape(name), html.escape(game),
                    '<a href="/dl_patch/%s/%d" download>Download Patch File...</a>' % (parts[1], 1000 + n)
                    if n in FILES else "No file to download for this game.", n)
                for n, (name, game) in enumerate(PLAYERS, 1))
            body = ("<html><table><tbody>%s</tbody></table></html>" % rows).encode()
            ctype = "text/html"
        elif self.path in TRACKER:
            answer = TRACKER[self.path]
            body = (answer if isinstance(answer, str) else json.dumps(answer)).encode()
            ctype = "text/html" if isinstance(answer, str) else "application/json"
        elif len(parts) == 3 and parts[0] == "dl_patch" and int(parts[2]) - 1000 in FILES:
            name, body = FILES[int(parts[2]) - 1000]
            self.send_response(200)
            self.send_header("Content-Disposition", "attachment; filename=" + name)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif len(parts) == 3 and parts[0] == "api" and parts[1] == "room_status":
            rid = parts[2]
            s = state.setdefault(rid, {"woken": False, "polls": 0})
            if rid.startswith("UP"):
                port = LIVE_PORT
            elif rid.startswith("SLEEP"):
                if s["woken"]:
                    s["polls"] += 1
                port = LIVE_PORT if (s["woken"] and s["polls"] >= 2) else DEAD_PORT
            else:
                port = DEAD_PORT
            # same keys as the real /api/room_status/<room id>
            body = json.dumps({"downloads": [{"slot": n, "download": "/slot_file/%s/%d" % (rid, n)} for n in FILES],
                               "last_activity": "Thu, 01 Jan 2026 00:00:00 GMT",
                               "last_port": port, "players": PLAYERS, "timeout": 7200, "tracker": "x"}).encode()
            ctype = "application/json"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        LIVE_PORT = int(sys.argv[1])
    if len(sys.argv) > 2:
        DEAD_PORT = int(sys.argv[2])
    print("mock site on http://127.0.0.1:8765  live port %d, dead port %d" % (LIVE_PORT, DEAD_PORT))
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
