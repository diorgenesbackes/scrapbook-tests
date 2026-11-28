import argparse
from base64 import b64encode
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from docker_stack import ROOT, available_ports
from gallery_fixture_edge import GalleryFixtureEdge, KEY_ID
from media_processing_stack import MediaProcessingStackTests, ORIENTED, SMALL, TRANSPARENT
from moment_photo_submission_stack import MOMENT_CAPTION


SIGNING_OPTIONS = ("Origin", "Bucket", "KeyPairId", "PrivateKeyPem")


class GalleryPhotoStackTests(MediaProcessingStackTests):
    def configure_photos(self, **settings):
        super().configure_photos(**settings)
        directory = self.stack.env_file.parent
        self.edge = GalleryFixtureEdge(directory, self.clock_file, self.fetch_media)
        self.addCleanup(self.edge.close)
        configuration = dict(zip(SIGNING_OPTIONS,
            (self.edge.origin, self.storage["bucket"], KEY_ID, self.edge.private_pem), strict=True))
        override = directory / "gallery-photos.compose.json"
        override.write_text(json.dumps({"services": {
            "service": {"environment": {"GalleryMedia__" + name: value for name, value in configuration.items()}},
            "ui": {"build": {"args": {"VITE_GALLERY_MEDIA_ORIGIN": self.edge.origin}}},
        }}), encoding="utf-8")
        override.chmod(0o600)
        self.stack.compose.extend(("--file", str(override)))

    def start_identity(self, suffix, origin, account, authorization):
        name = self.stack.project + "-" + suffix
        port = origin.rpartition(":")[2]
        disabled = ("-e", "MediaProcessing__Enabled=false", "-e", "MediaAudioProcessing__Enabled=false",
                    "-e", "MediaAudioProcessing__VideoEnabled=false")
        without_signing = [value for key in SIGNING_OPTIONS for value in ("-e", "GalleryMedia__" + key + "=")]
        self.stack.compose_command("run", "-d", "--no-deps", "--name", name, "-p", f"127.0.0.1:{port}:8080",
            *disabled, *(without_signing if suffix == "no-signer" else ()),
            "service", env=self.identity(account, authorization))
        self.addCleanup(self.remove_other, name)
        self.stack.wait_for_health("/health/ready", 200, "up", port=int(port))

    def fetch_media(self, key, version):
        with TemporaryDirectory(prefix="scrapbook-photo-read-") as directory:
            path = Path(directory) / "object"
            try:
                metadata = self.aws(("s3api", "get-object"), "--bucket", self.storage["bucket"], "--key", key,
                    "--version-id", version, str(path))
            except AssertionError:
                return None
            if metadata["ContentType"] != "image/jpeg" or metadata["VersionId"] != version:
                return None
            return path.read_bytes()

    @staticmethod
    def read_media(url, *, method="GET", headers=None):
        try:
            response = urlopen(Request(url, method=method, headers=headers or {}), timeout=12)
        except HTTPError as error:
            response = error
        with response:
            return response.code, response.headers, response.read()

    def assert_response(self, result, code):
        status, headers, body = result
        self.assertEqual(code, status)
        self.assertIn("no-store", (part.strip() for part in headers["Cache-Control"].split(",")))
        return body

    def grant(self, path, **options):
        return self.request(path + "/media-access", method="POST", draft={"variant": "image"}, **options)

    def assert_grant(self, value, row):
        query = urlsplit(value["url"])
        fields = parse_qs(query.query)
        self.assertEqual(self.edge.origin, f"{query.scheme}://{query.netloc}")
        self.assertTrue(query.path == "/" + row[4] and fields["versionId"] == [row[5]],
            "A autorização deve identificar somente a variante e a versão armazenadas.")
        self.assertEqual(["SHA256"], fields["Hash-Algorithm"])
        expires = datetime.fromisoformat(value["expiresAt"]).timestamp()
        now = datetime.fromisoformat(self.clock_file.read_text(encoding="ascii")).timestamp()
        self.assertEqual(int(now + 120), int(expires))
        self.assertEqual([str(int(expires))], fields["Expires"])

    def assert_served_variant(self, url, row):
        status, headers, body = self.read_media(url)
        self.assertEqual((200, "image/jpeg", "no-store"), (status, headers["Content-Type"], headers["Cache-Control"]))
        self.assertEqual((int(row[6]), row[7]), (len(body), sha256(body).hexdigest()))
        head, _, empty = self.read_media(url, method="HEAD")
        partial, ranged, received = self.read_media(url, headers={"Range": "bytes=0-15"})
        self.assertEqual((200, b"", 206, f"bytes 0-15/{len(body)}", body[:16]),
            (head, empty, partial, ranged["Content-Range"], received))

    def overwrite_latest(self, row, body):
        self.assertNotEqual(row[7], sha256(body).hexdigest())
        path = self.stack.env_file.parent / "new-object-version.jpg"
        path.write_bytes(body)
        result = self.aws(("s3api", "put-object"), "--bucket", row[3], "--key", row[4],
            "--body", str(path), "--content-type", "image/jpeg")
        self.assertTrue(result["VersionId"] != row[5], "O laboratório precisa manter as duas versões.")
        self.assertEqual(sha256(body).digest(),
            sha256(self.fetch_media(row[4], result["VersionId"])).digest())

    def verify_access_and_delivery(self, event, file, rows, other_file):
        gallery = f"/api/v1/events/{event}/gallery"
        item = gallery + f"/file-{file}"
        other = gallery + f"/file-{other_file}"
        image, thumbnail = rows
        page = self.assert_response(self.request(gallery), 200)
        self.assertEqual(2, len(page["items"]))
        self.assertEqual((f"file-{file}", MOMENT_CAPTION), (page["items"][0]["id"], page["items"][0]["caption"]))
        preview = page["items"][0]["thumbnail"]
        self.assert_grant(preview, thumbnail)
        self.assert_served_variant(preview["url"], thumbnail)
        detail = self.assert_response(self.request(item), 200)
        self.assertEqual(("photo", MOMENT_CAPTION), (detail["mediaType"], detail["caption"]))
        self.assertFalse({"url", "thumbnail", "versionId", "bucket", "objectKey"} & detail.keys())
        granted = self.assert_response(self.grant(item, other=True), 200)
        self.assertEqual({"url", "expiresAt", "contentType"}, granted.keys())
        self.assertEqual("image/jpeg", granted["contentType"])
        self.assert_grant(granted, image)
        self.assert_served_variant(granted["url"], image)

        for argument, expected in (
            ({"anonymous": True}, (401, "IDENTITY_AUTHENTICATION_REQUIRED")),
            ({"outsider": True}, (404, "RESOURCE_NOT_FOUND")),
            ({"headers": {"Origin": "https://another.example.invalid"}}, (403, "REQUEST_ORIGIN_REJECTED")),
            ({"headers": {"Content-Type": "text/plain"}}, (415, "UNSUPPORTED_MEDIA_TYPE")),
        ):
            problem = self.assert_response(self.grant(item, **argument), expected[0])
            self.assertEqual(expected[1], problem["code"])
        malformed = (b'{"variant":"image","variant":"thumbnail"}', b'{"variant":"image","url":"fixture"}',
                     b'{"variant":"playback"}')
        for body in malformed:
            self.assert_response(self.request(item + "/media-access", method="POST", raw=body), 400)
        self.assert_response(self.request(item + "/media-access", method="POST", raw=b" " * 1025), 413)
        different_event, _ = self.create_photo_event("Segundo evento sem a foto")
        self.assert_response(self.grant(item.replace(f"/{event}/gallery/", f"/{different_event}/gallery/")), 404)

        unsigned = self.edge.origin + "/" + image[4]
        self.assertEqual(403, self.read_media(unsigned)[0])
        self.assert_private(*self.original(file))
        self.assert_private(image[3], image[4], image[5])
        self.set_time((self.admission + timedelta(seconds=121)).isoformat())
        self.assertEqual(403, self.read_media(granted["url"])[0])
        renewed = self.assert_response(self.grant(item), 200)
        self.assert_grant(renewed, image)
        self.assert_served_variant(renewed["url"], image)

        self.admin_sql(f"UPDATE scrapbook.files SET profile_version = profile_version + 1 WHERE id = {other_file};")
        try:
            blocked = self.assert_response(self.grant(other), 409)
            self.assertEqual("GALLERY_MEDIA_NOT_READY", blocked["code"])
            record = self.assert_response(self.request(other), 200)
            self.assertEqual("unavailable", record["state"])
        finally:
            self.admin_sql(f"UPDATE scrapbook.files SET profile_version = profile_version - 1 WHERE id = {other_file};")

        origin = f"http://127.0.0.1:{available_ports()[0]}"
        self.start_identity("no-signer", origin, self.owner, self.authorization)
        without = (origin, self.authorization)
        fallback = self.assert_response(self.request(gallery, identity=without), 200)
        self.assertEqual([None, None], [entry["thumbnail"] for entry in fallback["items"]])
        failed = self.assert_response(self.grant(item, identity=without), 503)
        self.assertEqual("DEPENDENCY_UNAVAILABLE", failed["code"])
        print("Miniatura, renovação, versão exata, Range e contingência do assinador conferidos.", flush=True)

    def run_browser(self, event, files):
        environment = self.stack.environment | {
            "PLAYWRIGHT_BASE_URL": self.origin,
            "SCRAPBOOK_TEST_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_TEST_CLOCK_FILE": str(self.clock_file),
            "SCRAPBOOK_TEST_PHOTO_EVENT_ID": str(event),
            "SCRAPBOOK_TEST_PHOTO_FILE_ID": str(files[0]),
            "SCRAPBOOK_TEST_SECOND_PHOTO_FILE_ID": str(files[1]),
            "SCRAPBOOK_TEST_PHOTO_ORIGIN": self.edge.origin,
            "SCRAPBOOK_TEST_PHOTO_TIME": self.admission.isoformat(),
        }
        if environment.pop("NO_COLOR", None):
            environment.update(FORCE_COLOR="0", DEBUG_COLORS="0")
        subprocess.run(["npm", "exec", "--", "playwright", "test", "--config", "playwright.gallery.config.ts",
                        "gallery-photos.spec.ts", "--project", "chromium-desktop", "--project", "android-emulado"],
                        cwd=ROOT, env=environment, check=True, timeout=180)

    def run_load(self, event, files):
        for file in files:
            self.wait_for(lambda: len(self.variant_rows(file)) == 2, "Faltou preparar a foto da carga.", timeout=60)
        out = self.load_output
        out.parent.mkdir(parents=True, exist_ok=True)
        env = {"PATH": self.stack.environment["PATH"], "K6_NO_USAGE_REPORT": "true",
            "SCRAPBOOK_GALLERY_ORIGIN": self.origin, "SCRAPBOOK_GALLERY_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_GALLERY_EVENT": str(event), "SCRAPBOOK_GALLERY_PHOTO": str(files[0])}
        subprocess.run(["k6", "run", "--quiet", "--no-color", "--log-output", "none",
                        "--summary-export", str(out), "load/gallery-photos.js"], cwd=ROOT, env=env, check=True, timeout=60)

    def test_private_photos(self):
        self.configure_processing()
        event, code = self.create_photo_event("Galeria sintética de fotos privadas")
        photos = (SMALL,) * 10 if self.load_output else (ORIENTED, TRANSPARENT)
        samples = [photo.sample() for photo in photos]
        submission = self.submit_photos(code, self.draft_moment(code, samples), samples)
        files = self.file_ids(submission[0])
        if self.load_output:
            self.run_load(event, files)
            return

        rows, second = [self.assert_ready(file, photo) for file, photo in zip(files, photos, strict=True)]
        self.add_gallery_owner(event)
        body = self.fetch_media(second[0][4], second[0][5])
        self.overwrite_latest(rows[0], body)
        self.verify_access_and_delivery(event, files[0], rows, files[1])
        if self.browser:
            self.run_browser(event, files)

        logs = self.stack.logs("service") + self.stack.logs("ui")
        for marker in (rows[0][4], rows[0][5], "Signature=", "PRIVATE KEY", MOMENT_CAPTION):
            self.assertTrue(marker not in logs, "Foi encontrado um valor privado nos logs do laboratório.")

    def add_gallery_owner(self, event):
        self.admin_sql(f"""
            INSERT INTO scrapbook.event_members (event_members_events_id, event_members_accounts_id, slot, joined_at)
            VALUES ({event}, {self.other}, 2, CURRENT_TIMESTAMP);
        """)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Valida as fotos privadas com variantes reais em uma stack descartável.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true")
    mode.add_argument("--load-output", type=Path)
    options = parser.parse_args()
    if options.load_output and options.load_output.exists():
        parser.error("Informe um arquivo novo para a evidência de carga.")
    os.umask(0o077)
    case = GalleryPhotoStackTests("test_private_photos")
    case.browser = options.browser
    case.load_output = options.load_output.resolve() if options.load_output else None
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([case])).wasSuccessful())
