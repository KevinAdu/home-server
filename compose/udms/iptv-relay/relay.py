"""Tiny IPTV relay for Jellyfin.

Reads an M3U of source streams, serves a rewritten playlist at /playlist.m3u,
and for /ch/<n> runs ffmpeg to pick one video + one audio track from the
(often multi-variant / separate-audio) HLS source and remux it to a single
MPEG-TS stream, which Jellyfin's M3U tuner handles well. No re-encoding.
"""
import os, re, subprocess, threading, time, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SRC = os.environ.get("RELAY_SOURCE", "/config/channels.m3u")
BASE = os.environ.get("RELAY_BASE_URL", "http://iptv-relay:8080")
EPG = os.environ.get("RELAY_EPG_URL", "https://animenosekai.github.io/japanterebi-xmltv/guide.xml")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"

def channels():
    lines = [l.strip() for l in open(SRC, encoding="utf-8") if l.strip()]
    out = []
    for i, l in enumerate(lines):
        if l.startswith("#EXTINF") and i + 1 < len(lines) and lines[i + 1].startswith("http"):
            out.append((l, lines[i + 1]))
    return out

_epg = {"t": 0, "root": None}
_epg_lock = threading.Lock()

def upstream_epg():
    with _epg_lock:
        if _epg["root"] is None or time.time() - _epg["t"] > 6 * 3600:
            try:
                req = urllib.request.Request(EPG, headers={"User-Agent": UA})
                _epg["root"] = ET.fromstring(urllib.request.urlopen(req, timeout=60).read())
                _epg["t"] = time.time()
            except Exception as e:
                print("EPG fetch failed:", e)
        return _epg["root"]

def attr(inf, key):
    m = re.search(key + r'="([^"]*)"', inf)
    return m[1] if m else ""

def guide(chs):
    """XMLTV for our channels: upstream programmes where the tvg-id is known,
    otherwise 1-hour 'live' placeholders so every channel shows in guide views."""
    tv = ET.Element("tv")
    up = upstream_epg()
    have = set()
    if up is not None:
        ids = {attr(inf, "tvg-id") for inf, _ in chs}
        have = {p.get("channel") for p in up.iter("programme") if p.get("channel") in ids}
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for n, (inf, _) in enumerate(chs):
        cid = attr(inf, "tvg-id") or f"relay{n}"
        name = inf.rsplit(",", 1)[-1].strip()
        c = ET.SubElement(tv, "channel", id=cid)
        ET.SubElement(c, "display-name").text = name
        if logo := attr(inf, "tvg-logo"):
            ET.SubElement(c, "icon", src=logo)
        if cid in have:
            continue
        for h in range(-2, 7 * 24):
            s, e = now + timedelta(hours=h), now + timedelta(hours=h + 1)
            pr = ET.SubElement(tv, "programme", channel=cid,
                               start=s.strftime("%Y%m%d%H%M%S +0000"), stop=e.strftime("%Y%m%d%H%M%S +0000"))
            ET.SubElement(pr, "title").text = name
            ET.SubElement(pr, "category").text = "News"
    if up is not None:
        for p in up.iter("programme"):
            if p.get("channel") in have:
                tv.append(p)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(tv, encoding="utf-8")

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        print("%s %s" % (self.address_string(), fmt % a))

    def do_HEAD(self):
        self.send_response(200 if re.fullmatch(r"/(playlist\.m3u|guide\.xml|ch/\d+)?", self.path) else 404)
        self.send_header("Content-Type", "video/mp2t" if self.path.startswith("/ch/") else "text/plain")
        self.end_headers()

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
        if self.path == "/guide.xml":
            data = guide(chs)
            self.send_response(200)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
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
