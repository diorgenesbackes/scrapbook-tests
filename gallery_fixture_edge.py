from base64 import b64decode
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qsl, urlsplit


KEY_ID = "fixture-gallery-key"
PHOTO_PATH = re.compile(r"/submissions/derived/[1-9][0-9]*/[a-f0-9]{32}/(?:image|thumbnail)\.jpg")


class GalleryFixtureEdge:
    def __init__(self, directory, clock_file, fetch):
        private = directory / "gallery-private.pem"
        public = directory / "gallery-public.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", str(private)], capture_output=True, check=True, timeout=15)
        private.chmod(0o600)
        subprocess.run(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
                       capture_output=True, check=True, timeout=10)
        self.private_pem = private.read_text(encoding="ascii")
        self.public_key = public
        self.clock_file = clock_file
        self.fetch = fetch
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.make_handler())
        host, port = self.server.server_address
        self.origin = f"http://{host}:{port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def version_from_grant(self, target):
        parts = urlsplit(target)
        if not PHOTO_PATH.fullmatch(parts.path) or not parts.query.startswith("versionId="):
            return None
        try:
            pairs = parse_qsl(parts.query, strict_parsing=True, max_num_fields=5)
            fields = dict(pairs)
            if len(pairs) != 5 or fields.keys() != {"versionId", "Expires", "Signature", "Key-Pair-Id", "Hash-Algorithm"}:
                return None
            version = fields["versionId"]
            deadline = int(fields["Expires"])
            clock = datetime.fromisoformat(self.clock_file.read_text(encoding="ascii"))
            if (not version or version == "null" or deadline <= clock.timestamp()
                    or fields["Key-Pair-Id"] != KEY_ID or fields["Hash-Algorithm"] != "SHA256"):
                return None
            resource = self.origin + parts.path + "?" + parts.query.split("&", 1)[0]
            policy = json.dumps({"Statement": [{"Resource": resource,
                "Condition": {"DateLessThan": {"AWS:EpochTime": deadline}}}]}, separators=(",", ":")).encode()
            signature = b64decode(fields["Signature"].translate(str.maketrans("-_~", "+=/")), validate=True)
        except (OSError, ValueError):
            return None

        with TemporaryDirectory(prefix="scrapbook-gallery-proof-") as temporary:
            signature_file = Path(temporary) / "signature"
            signature_file.write_bytes(signature)
            verified = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.public_key),
                "-signature", str(signature_file)], input=policy, capture_output=True, timeout=5)
        return (parts.path[1:], version) if verified.returncode == 0 else None

    def make_handler(self):
        edge = self

        class GalleryFixtureHandler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_HEAD(self):
                self.serve_media(include_body=False)

            def do_GET(self):
                self.serve_media(include_body=True)

            def serve_media(self, *, include_body):
                reference = edge.version_from_grant(self.path)
                if reference is None:
                    self.respond(403)
                    return

                body = edge.fetch(*reference)
                if body is None:
                    self.respond(404)
                    return

                content_range = None
                range_header = self.headers.get("Range")
                if range_header:
                    interval = re.fullmatch(r"bytes=([0-9]+)-([0-9]+)", range_header)
                    if interval is None:
                        self.respond(416)
                        return
                    start, end = map(int, interval.groups())
                    end = min(end, len(body) - 1)
                    if start > end:
                        self.respond(416)
                        return
                    content_range = f"bytes {start}-{end}/{len(body)}"
                    body = body[start:end + 1]

                self.respond(206 if content_range else 200, body=body, include_body=include_body,
                             content_range=content_range)

            def respond(self, status, *, body=b"", include_body=False, content_range=None):
                self.send_response(status)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                if status in (200, 206):
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Accept-Ranges", "bytes")
                if content_range:
                    self.send_header("Content-Range", content_range)
                self.end_headers()
                if include_body:
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        return

        return GalleryFixtureHandler
