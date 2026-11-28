import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from docker_stack import ROOT
from gallery_fixture_edge import MEDIA_TYPES
from gallery_photo_stack import GalleryPhotoStackTests
from media_processing_stack import SMALL
from submission_stack import NOTICE
from video_media_processing_stack import VideoCase, VideoMediaProcessingStackTests, reference_video, source_video


class GalleryPlaybackStackTests(VideoMediaProcessingStackTests, GalleryPhotoStackTests):
    def prepare_reference(self):
        directory = self.stack.env_file.parent
        sample = source_video(directory / "gallery-input.mp4", 320, 180, 24, audio=True)
        self.case = VideoCase("galeria", sample, 320, 180, "24", 1)
        self.video_references = directory / "video-references"
        self.video_references.mkdir()
        reference = "gallery-reference.mp4"
        reference_video(self.case, self.video_references / reference)
        catalog = [{"file": reference, "width": self.case.width, "height": self.case.height,
                    "rate": self.case.rate, "rotation": self.case.rotation, "channels": self.case.channels}]
        (self.video_references / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")

    def fetch_media(self, key, version):
        with TemporaryDirectory(prefix="scrapbook-playback-read-") as temporary:
            path = Path(temporary) / "object"
            try:
                result = self.aws(("s3api", "get-object"), "--bucket", self.storage["bucket"], "--key", key,
                    "--version-id", version, str(path))
            except AssertionError:
                return None
            if result["ContentType"] != MEDIA_TYPES[Path(key).suffix] or result["VersionId"] != version:
                return None
            return path.read_bytes()

    def seed_text(self, event):
        date = (self.admission - timedelta(seconds=1)).astimezone(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None)
        timestamp = date.isoformat()
        self.admin_sql(f"""
            INSERT INTO scrapbook.records (
                records_events_id, records_consent_notices_id, category, format, sender_name, message,
                expected_file_count, consented_at, submitted_at, received_at, confirmed_at, state
            )
            SELECT {event}, n.id, 'testimonial', 'text', 'Texto anterior ' || sample,
                'Depoimento da sequência ' || sample, 0, '{timestamp}', '{timestamp}', '{timestamp}', '{timestamp}', 'confirmed'
            FROM scrapbook.consent_notices n CROSS JOIN generate_series(1, 9) sample WHERE n.code = '{NOTICE}';
        """)

    def prepare_gallery(self):
        self.prepare_reference()
        self.configure_audio_processing(enable_video=True)
        event, code = self.create_photo_event("Sequência sintética de áudio e vídeo")
        self.add_gallery_owner(event)
        self.seed_text(event)
        _, _, audio, _ = self.submit_audio(code, "m4a")
        audio_row = self.assert_audio_available(audio)
        self.set_time(self.admission.isoformat())
        photo = self.submit_photos(code, self.draft_moment(code, [SMALL.sample()]), [SMALL.sample()])
        photo_file, = self.file_ids(photo[0])
        self.assert_ready(photo_file, SMALL)
        _, _, video, _ = self.submit_video(code, self.case.source)
        video_row = self.verify_video(video, self.case)
        return event, audio, photo_file, video, audio_row, video_row

    def grant_playback(self, item, *, variant="playback", **options):
        return self.request(item + "/media-access", method="POST", draft={"variant": variant}, **options)

    def verify_reference(self, path, row, **identity):
        item = self.assert_response(self.request(path, **identity), 200)
        self.assertEqual(("available", row[8].split("/")[0]), (item["state"], item["mediaType"]))
        self.assertAlmostEqual(float(row[10]), item["durationSeconds"], places=3)
        self.assertFalse({"url", "versionId", "objectKey", "bucket"} & item.keys())
        issued = self.assert_response(self.grant_playback(path, **identity), 200)
        self.assertEqual({"url", "expiresAt", "contentType"}, issued.keys())
        self.assertEqual(row[8], issued["contentType"])
        target = urlsplit(issued["url"])
        query = parse_qs(target.query)
        self.assertEqual(self.edge.origin, f"{target.scheme}://{target.netloc}")
        self.assertTrue(target.path == "/" + row[7] and query["versionId"] == [row[5]],
            "A URL deve apontar para o playback versionado da tentativa ativa.")
        now = datetime.fromisoformat(self.clock_file.read_text(encoding="ascii"))
        expiry = datetime.fromisoformat(issued["expiresAt"])
        self.assertEqual(int(now.timestamp() + 120), int(expiry.timestamp()))
        self.assertEqual([str(int(expiry.timestamp()))], query["Expires"])
        self.assertEqual(["SHA256"], query["Hash-Algorithm"])
        started = perf_counter()
        status, headers, body = self.read_media(issued["url"])
        transfer_ms = (perf_counter() - started) * 1000
        self.assertEqual((200, row[8], "no-store"), (status, headers["Content-Type"], headers["Cache-Control"]))
        self.assertEqual(row[6], sha256(body).hexdigest())
        head, _, empty = self.read_media(issued["url"], method="HEAD")
        result, partial, sample = self.read_media(issued["url"], headers={"Range": "bytes=12-47"})
        self.assertEqual((200, b"", 206, f"bytes 12-47/{len(body)}", body[12:48]),
            (head, empty, result, partial["Content-Range"], sample))
        print(f"Transferência local {row[8]}: {len(body)} bytes em {transfer_ms:.1f} ms.", flush=True)
        return issued["url"], expiry

    def verify_playback(self, event, audio, photo, video, audio_row, video_row):
        gallery = f"/api/v1/events/{event}/gallery"
        audio_path = gallery + f"/file-{audio}"
        video_path = gallery + f"/file-{video}"
        photo_path = gallery + f"/file-{photo}"
        start = datetime.fromisoformat(self.clock_file.read_text(encoding="ascii"))
        url, expiry = self.verify_reference(audio_path, audio_row)
        self.verify_reference(video_path, video_row, other=True)
        for file, row in ((audio, audio_row), (video, video_row)):
            self.assert_private(*self.original(file))
            self.assertEqual(403, self.read_media(self.edge.origin + "/" + row[7])[0])

        for options, status, code in (
            ({"anonymous": True}, 401, "IDENTITY_AUTHENTICATION_REQUIRED"),
            ({"outsider": True}, 404, "RESOURCE_NOT_FOUND"),
            ({"headers": {"Origin": "https://other.example.invalid"}}, 403, "REQUEST_ORIGIN_REJECTED"),
            ({"variant": "image"}, 400, "REQUEST_VALIDATION_FAILED"),
        ):
            denied = self.assert_response(self.grant_playback(audio_path, **options), status)
            self.assertEqual(code, denied["code"])
        self.assert_response(self.grant_playback(photo_path), 400)
        other_event, _ = self.create_photo_event("Outro evento sem a mídia")
        self.assert_response(self.grant_playback(video_path.replace(f"/{event}/gallery/", f"/{other_event}/gallery/")), 404)

        self.set_time((expiry + timedelta(seconds=1)).isoformat())
        self.assertEqual(403, self.read_media(url, headers={"Range": "bytes=48-"})[0])
        renewed, _ = self.verify_reference(audio_path, audio_row)
        self.assertTrue(renewed != url, "A renovação deve gerar uma nova autorização.")
        self.set_time(start.isoformat())
        self.verify_profile_and_closing(event, audio_path, video, video_path, video_row)
        print("Playbacks M4A e MP4, versões, duração, Range, expiração e autorização conferidos.", flush=True)

    def verify_profile_and_closing(self, event, audio_path, video, video_path, video_row):
        self.admin_sql(f"UPDATE scrapbook.file_variants SET duration = NULL WHERE file_variants_files_id = {video};")
        try:
            detail = self.assert_response(self.request(video_path), 200)
            self.assertEqual(("available", None), (detail["state"], detail["durationSeconds"]))
            self.assert_response(self.grant_playback(video_path), 200)
        finally:
            self.admin_sql(f"UPDATE scrapbook.file_variants SET duration = {float(video_row[10])} "
                           f"WHERE file_variants_files_id = {video};")

        self.admin_sql(f"UPDATE scrapbook.files SET profile_version = profile_version + 1 WHERE id = {video};")
        try:
            detail = self.assert_response(self.request(video_path), 200)
            self.assertEqual(("unavailable", None), (detail["state"], detail["durationSeconds"]))
            not_ready = self.assert_response(self.grant_playback(video_path), 409)
            self.assertEqual("GALLERY_MEDIA_NOT_READY", not_ready["code"])
        finally:
            self.admin_sql(f"UPDATE scrapbook.files SET profile_version = profile_version - 1 WHERE id = {video};")

        path = f"/api/v1/events/{event}"
        current = self.assert_response(self.request(path), 200)
        date = (self.admission + timedelta(days=3)).date().isoformat()
        closed = self.assert_response(self.request(path + "/opening-policy", method="PUT",
            draft={"mode": "scheduled", "opensOn": date, "expectedVersion": current["version"]}), 200)
        try:
            denial = self.assert_response(self.grant_playback(audio_path, other=True), 403)
            self.assertEqual("EVENT_CONTENT_LOCKED", denial["code"])
        finally:
            self.assert_response(self.request(path + "/opening-policy", method="PUT",
                draft={"mode": "immediate", "opensOn": None, "expectedVersion": closed["version"]}), 200)

    def run_playback_browser(self, event, audio, photo, video):
        environment = self.stack.environment | {
            "PLAYWRIGHT_BASE_URL": self.origin,
            "SCRAPBOOK_TEST_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_TEST_CLOCK_FILE": str(self.clock_file),
            "SCRAPBOOK_TEST_PLAYBACK_EVENT": str(event),
            "SCRAPBOOK_TEST_PLAYBACK_AUDIO": str(audio),
            "SCRAPBOOK_TEST_PLAYBACK_PHOTO": str(photo),
            "SCRAPBOOK_TEST_PLAYBACK_VIDEO": str(video),
            "SCRAPBOOK_TEST_PLAYBACK_ORIGIN": self.edge.origin,
            "SCRAPBOOK_TEST_PLAYBACK_TIME": self.clock_file.read_text(encoding="ascii"),
        }
        if environment.pop("NO_COLOR", None):
            environment.update(FORCE_COLOR="0", DEBUG_COLORS="0")
        subprocess.run(["npm", "exec", "--", "playwright", "test", "--config", "playwright.gallery.config.ts",
                        "gallery-playback.spec.ts", "--project", "chromium-desktop", "--project", "android-emulado"],
                       cwd=ROOT, env=environment, check=True, timeout=180)

    def run_playback_load(self, event, audio, video):
        out = self.load_output
        out.parent.mkdir(parents=True, exist_ok=True)
        environment = {"PATH": self.stack.environment["PATH"], "K6_NO_USAGE_REPORT": "true",
            "SCRAPBOOK_GALLERY_ORIGIN": self.origin, "SCRAPBOOK_GALLERY_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_GALLERY_EVENT": str(event), "SCRAPBOOK_GALLERY_AUDIO": str(audio),
            "SCRAPBOOK_GALLERY_VIDEO": str(video),
            "K6_SUMMARY_TREND_STATS": "avg,min,med,max,p(50),p(90),p(95),p(99),count"}
        subprocess.run(["k6", "run", "--quiet", "--no-color", "--log-output", "none",
                        "--summary-export", str(out), "load/gallery-playback.js"], cwd=ROOT, env=environment,
                       check=True, timeout=60)

    def test_playback(self):
        event, audio, photo, video, audio_row, video_row = self.prepare_gallery()
        if self.load_output:
            self.run_playback_load(event, audio, video)
            return
        self.verify_playback(event, audio, photo, video, audio_row, video_row)
        if self.browser:
            self.run_playback_browser(event, audio, photo, video)
        logs = self.stack.logs("service") + self.stack.logs("ui")
        for field in (audio_row[7], video_row[7], audio_row[5], video_row[5], "Signature=", "PRIVATE KEY"):
            self.assertTrue(field not in logs, "Foram encontrados dados privados nos logs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Valida playback privado em um laboratório descartável.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true")
    mode.add_argument("--load-output", type=Path)
    options = parser.parse_args()
    if options.load_output and options.load_output.exists():
        parser.error("Informe um arquivo novo para a evidência.")
    os.umask(0o077)
    case = GalleryPlaybackStackTests("test_playback")
    case.browser = options.browser
    case.load_output = options.load_output.resolve() if options.load_output else None
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([case])).wasSuccessful())
