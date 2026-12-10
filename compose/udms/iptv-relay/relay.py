"""Tiny IPTV relay for Jellyfin.

Reads an M3U of source streams, serves a rewritten playlist at /playlist.m3u,
and for /ch/<n> runs ffmpeg to pick one video + one audio track from the
(often multi-variant / separate-audio) HLS source and remux it to a single
MPEG-TS stream, which Jellyfin's M3U tuner handles well. No re-encoding.
"""
import os, re, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SRC = os.environ.get("RELAY_SOURCE", "/config/channels.m3u")
BASE = os.environ.get("RELAY_BASE_URL", "http://iptv-relay:8080")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"

def channels():
    lines = [l.strip() for l in open(SRC, encoding="utf-8") if l.strip()]
    out = []
    for i, l in enumerate(lines):
        if l.startswith("#EXTINF") and i + 1 < len(lines) and lines[i + 1].startswith("http"):
            out.append((l, lines[i + 1]))
    return out

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        print("%s %s" % (self.address_string(), fmt % a))

    def do_GET(self):
        chs = channels()
        if self.path in ("/", "/playlist.m3u"):
            body = "#EXTM3U\n" + "".join(f"{inf}\n{BASE}/ch/{n}\n" for n, (inf, _) in enumerate(chs))
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        m = re.fullmatch(r"/ch/(\d+)", self.path)
        if not m or int(m[1]) >= len(chs):
            self.send_error(404)
            return
        url = chs[int(m[1])][1]
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-user_agent", UA,
               "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
               # Ad-inserted (SSAI) streams use extensionless "beacon" segment URLs, which
               # ffmpeg's HLS demuxer rejects by default.
               "-extension_picky", "0", "-allowed_extensions", "ALL",
               "-i", url, "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
               "-f", "mpegts", "pipe:1"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        try:
            while chunk := p.stdout.read(188 * 1000):
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            p.kill()
            p.wait()

ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
