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
MEDIA_PATH = re.compile(
    r"/submissions/(?:derived/[1-9][0-9]*/[a-f0-9]{32}/(?:image|thumbnail)\.jpg"
    r"|transcode-output/[1-9][0-9]*/[a-f0-9]{32}/playback\.(?:m4a|mp4))")
MEDIA_TYPES = {".jpg": "image/jpeg", ".m4a": "audio/mp4", ".mp4": "video/mp4"}


def byte_interval(value, size):
    match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", value)
    if not match:
        return None
    first, last = match.groups()
    if first:
        start = int(first)
        end = min(int(last), size - 1) if last else size - 1
    elif last and int(last) > 0:
        start, end = max(0, size - int(last)), size - 1
    else:
        return None
    return (start, end) if start <= end else None


class GalleryFixtureEdge:
    def __init__(self, directory, clock_file, fetch):
        self.directory = directory
        self.public_keys = {}
        self.private_pem = self.add_signer(KEY_ID)
        self.clock_file = clock_file
        self.fetch = fetch
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.make_handler())
        host, port = self.server.server_address
        self.origin = f"http://{host}:{port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def add_signer(self, key_id):
        if key_id in self.public_keys or not re.fullmatch(r"[A-Za-z0-9_-]+", key_id):
            raise ValueError("Identificador de chave inválido ou repetido na fixture.")
        private = self.directory / (key_id + "-private.pem")
        public = self.directory / (key_id + "-public.pem")
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", str(private)], capture_output=True, check=True, timeout=15)
        private.chmod(0o600)
        subprocess.run(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
                       capture_output=True, check=True, timeout=10)
        self.public_keys[key_id] = public
        return private.read_text(encoding="ascii")

    def retire_signer(self, key_id):
        del self.public_keys[key_id]

    def write_body(self, output, body):
        output.write(body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def version_from_grant(self, target):
        parts = urlsplit(target)
        if not MEDIA_PATH.fullmatch(parts.path) or not parts.query.startswith("versionId="):
            return None
        try:
            pairs = parse_qsl(parts.query, strict_parsing=True, max_num_fields=5)
            fields = dict(pairs)
            if len(pairs) != 5 or fields.keys() != {"versionId", "Expires", "Signature", "Key-Pair-Id", "Hash-Algorithm"}:
                return None
            version = fields["versionId"]
            deadline = int(fields["Expires"])
            clock = datetime.fromisoformat(self.clock_file.read_text(encoding="ascii"))
            public_key = self.public_keys.get(fields["Key-Pair-Id"])
            if (not version or version == "null" or deadline <= clock.timestamp()
                    or public_key is None or fields["Hash-Algorithm"] != "SHA256"):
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
            verified = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(public_key),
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
                    interval = byte_interval(range_header, len(body))
                    if interval is None:
                        self.respond(416)
                        return
                    start, end = interval
                    content_range = f"bytes {start}-{end}/{len(body)}"
                    body = body[start:end + 1]

                self.respond(206 if content_range else 200, body=body, include_body=include_body,
                             content_range=content_range, content_type=MEDIA_TYPES[Path(reference[0]).suffix])

            def respond(self, status, *, body=b"", include_body=False, content_range=None, content_type=None):
                self.send_response(status)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                if status in (200, 206):
                    self.send_header("Content-Type", content_type)
                    self.send_header("Accept-Ranges", "bytes")
                if content_range:
                    self.send_header("Content-Range", content_range)
                self.end_headers()
                if include_body:
                    try:
                        edge.write_body(self.wfile, body)
                    except (BrokenPipeError, ConnectionResetError):
                        return

        return GalleryFixtureHandler
