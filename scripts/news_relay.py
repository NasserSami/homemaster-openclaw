#!/usr/bin/env python3
"""Remux live news HLS to MPEG-TS for the Samsung TV's DLNA player (cast-news fallback).

Runs as news-relay.service on LAN port 7890. ffmpeg only runs while a client is connected.
"""
import http.server
import socketserver
import subprocess

STREAMS = {
    "/cbc.ts": "https://amg00788-cbc-amg00788c4-xumo-us-3045.playouts.now.amagi.tv/1080p-en-cc/index.m3u8",
    "/citynews.ts": "https://citynewsregional.akamaized.net/hls/live/1024052/Regional_Live_7/Video-3MBPS.m3u8",
}
DLNA_FEATURES = "DLNA.ORG_PN=MPEG_TS_HD_NA;DLNA.ORG_OP=00;DLNA.ORG_CI=1;DLNA.ORG_FLAGS=01700000000000000000000000000000"


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send_stream_headers(self):
        if self.path not in STREAMS:
            self.send_error(404)
            return False
        self.send_response(200)
        self.send_header("Content-Type", "video/mpeg")
        self.send_header("transferMode.dlna.org", "Streaming")
        self.send_header("contentFeatures.dlna.org", DLNA_FEATURES)
        self.send_header("Connection", "close")
        self.end_headers()
        return True

    def do_HEAD(self):
        self.send_stream_headers()

    def do_GET(self):
        self.close_connection = True
        if not self.send_stream_headers():
            return
        ffmpeg = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", STREAMS[self.path],
             "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "mpegts", "pipe:1"],
            stdout=subprocess.PIPE,
        )
        try:
            while chunk := ffmpeg.stdout.read(188 * 512):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            ffmpeg.kill()
            ffmpeg.wait()

    def log_message(self, fmt, *args):
        print(self.client_address[0], fmt % args, flush=True)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


Server(("0.0.0.0", 7890), Handler).serve_forever()
