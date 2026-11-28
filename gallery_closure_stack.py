import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from threading import Event
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

from docker_stack import ROOT, available_ports
from gallery_fixture_edge import KEY_ID
from gallery_playback_stack import GalleryPlaybackStackTests


APPLICATION_NAME = "scrapbook-gallery-fixture"
ROTATED_KEY = "fixture-gallery-key-next"
FIRST_CHUNK = 256


class GalleryClosureStackTests(GalleryPlaybackStackTests):
    def configure_photos(self, **settings):
        super().configure_photos(**settings)
        override = self.stack.env_file.parent / "gallery-key-ring.compose.json"
        override.write_text(json.dumps({"services": {"service": {"environment": {
            "DataProtection__ApplicationName": APPLICATION_NAME,
        }}}}), encoding="utf-8")
        self.stack.compose.extend(("--file", str(override)))

    def start_replica(self, suffix, configuration):
        name = self.stack.project + "-" + suffix
        port = available_ports()[0]
        arguments = [flag for option in configuration for flag in ("-e", option)]
        self.stack.compose_command("run", "-d", "--no-deps", "--name", name, "-p", f"127.0.0.1:{port}:8080",
            "-e", "MediaProcessing__Enabled=false", "-e", "MediaAudioProcessing__Enabled=false",
            "-e", "MediaAudioProcessing__VideoEnabled=false", *arguments,
            "service", env=self.identity(self.owner, self.authorization) | configuration)
        self.addCleanup(self.remove_other, name)
        self.stack.wait_for_health("/health/ready", 200, "up", port=port)
        return (f"http://127.0.0.1:{port}", self.authorization)

    def close_event(self, event, **options):
        path = f"/api/v1/events/{event}"
        details = self.assert_response(self.request(path, **options), 200)
        return self.assert_response(self.request(path + "/opening-policy", method="PUT", draft={
            "mode": "scheduled", "opensOn": (self.admission + timedelta(days=3)).date().isoformat(),
            "expectedVersion": details["version"],
        }, **options), 200)

    def check_cursor(self, event, replica, isolated):
        root = f"/api/v1/events/{event}/gallery"
        first = self.assert_response(self.request(root), 200)
        self.assertEqual(10, len(first["items"]))
        self.assertTrue(first["hasMore"])
        page = root + "?" + urlencode({"cursor": first["nextCursor"]})
        second = self.assert_response(self.request(page, identity=replica), 200)
        self.assertEqual(2, len(second["items"]))
        self.assertFalse(second["hasMore"])
        self.assertFalse({item["id"] for item in first["items"]} & {item["id"] for item in second["items"]})
        self.assert_response(self.request(page, identity=isolated), 400)
        self.assert_response(self.request(page, other=True), 400)
        other_first = self.assert_response(self.request(root, other=True), 200)
        other_page = root + "?" + urlencode({"cursor": other_first["nextCursor"]})
        return root, page, other_page

    def check_denials(self, root, continuation, other_continuation, details, replica):
        for target in (root, details):
            for identity in ({}, {"identity": replica}, {"other": True}):
                result = self.assert_response(self.request(target, **identity), 403)
                self.assertEqual("EVENT_CONTENT_LOCKED", result["code"])
                self.assertFalse({"items", "url", "senderName", "caption"} & result.keys())
        for target, identity in ((continuation, {}), (continuation, {"identity": replica}),
                (other_continuation, {"other": True})):
            result = self.assert_response(self.request(target, **identity), 403)
            self.assertEqual("EVENT_CONTENT_LOCKED", result["code"])
            self.assertFalse({"items", "url", "senderName", "caption"} & result.keys())
        for identity in ({}, {"identity": replica}, {"other": True}):
            result = self.assert_response(self.grant_playback(details, **identity), 403)
            self.assertEqual("EVENT_CONTENT_LOCKED", result["code"])

    def check_started_transfer(self, grant, old_expiry, digest):
        first_sent = Event()
        complete = Event()
        original = self.edge.write_body

        def send_in_two_parts(output, content):
            output.write(content[:FIRST_CHUNK])
            output.flush()
            first_sent.set()
            if complete.wait(12):
                output.write(content[FIRST_CHUNK:])

        self.edge.write_body = send_in_two_parts
        try:
            with urlopen(grant["url"], timeout=15) as transfer:
                self.assertEqual(200, transfer.status)
                first = transfer.read(FIRST_CHUNK)
                self.assertTrue(first_sent.wait(2))
                self.set_time((old_expiry + timedelta(seconds=1)).isoformat())
                self.assertEqual(403, self.read_media(grant["url"], headers={"Range": "bytes=256-"})[0])
                complete.set()
                self.assertEqual(digest, sha256(first + transfer.read()).hexdigest())
        finally:
            complete.set()
            self.edge.write_body = original

    def verify_rotation_and_closure(self, event, audio, audio_row):
        replacement = self.edge.add_signer(ROTATED_KEY)
        replica = self.start_replica("rotated", {
            "GalleryMedia__KeyPairId": ROTATED_KEY, "GalleryMedia__PrivateKeyPem": replacement,
        })
        isolated = self.start_replica("isolated", {"DataProtection__ApplicationName": APPLICATION_NAME + "-isolated"})
        root, continuation, other_continuation = self.check_cursor(event, replica, isolated)
        detail = root + f"/file-{audio}"
        issued_at = datetime.fromisoformat(self.clock_file.read_text(encoding="ascii"))
        before = self.assert_response(self.grant_playback(detail), 200)
        old_expiry = datetime.fromisoformat(before["expiresAt"])
        self.assertEqual([KEY_ID], parse_qs(urlsplit(before["url"]).query)["Key-Pair-Id"])
        self.assertEqual(120, int(old_expiry.timestamp()) - int(issued_at.timestamp()))

        self.set_time((issued_at + timedelta(seconds=60)).isoformat())
        after = self.assert_response(self.grant_playback(detail, identity=replica), 200)
        new_expiry = datetime.fromisoformat(after["expiresAt"])
        self.assertEqual([ROTATED_KEY], parse_qs(urlsplit(after["url"]).query)["Key-Pair-Id"])
        self.assertEqual(timedelta(seconds=60), new_expiry - old_expiry)
        self.close_event(event, identity=replica)
        self.check_denials(root, continuation, other_continuation, detail, replica)
        for grant in (before, after):
            self.assertEqual(206, self.read_media(grant["url"], headers={"Range": "bytes=0-15"})[0])

        self.check_started_transfer(before, old_expiry, audio_row[6])
        self.edge.retire_signer(KEY_ID)
        self.assertEqual(403, self.read_media(before["url"], headers={"Range": "bytes=256-"})[0])
        self.assertEqual(206, self.read_media(after["url"], headers={"Range": "bytes=0-15"})[0])
        self.set_time((new_expiry + timedelta(seconds=1)).isoformat())
        self.assertEqual(403, self.read_media(after["url"], headers={"Range": "bytes=256-"})[0])
        self.check_denials(root, continuation, other_continuation, detail, replica)
        print("Cursor entre réplicas, isolamento, bloqueio, rotação e transferência já iniciada conferidos.", flush=True)

    def run_closure_browser(self, event, audio):
        environment = self.stack.environment | {
            "PLAYWRIGHT_BASE_URL": self.origin,
            "SCRAPBOOK_TEST_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_TEST_CLOSURE_EVENT": str(event),
            "SCRAPBOOK_TEST_CLOSURE_AUDIO": str(audio),
            "SCRAPBOOK_TEST_CLOSURE_DATE": (self.admission + timedelta(days=3)).date().isoformat(),
        }
        if environment.pop("NO_COLOR", None):
            environment.update(FORCE_COLOR="0", DEBUG_COLORS="0")
        subprocess.run(["npm", "exec", "--", "playwright", "test", "--config", "playwright.gallery.config.ts",
                        "gallery-closure.spec.ts", "--project", "chromium-desktop", "--project", "android-emulado"],
                       cwd=ROOT, env=environment, check=True, timeout=180)

    def run_closure_load(self, event, audio):
        out = self.load_output
        out.parent.mkdir(parents=True, exist_ok=True)
        environment = {"PATH": self.stack.environment["PATH"], "K6_NO_USAGE_REPORT": "true",
            "SCRAPBOOK_GALLERY_ORIGIN": self.origin, "SCRAPBOOK_GALLERY_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_GALLERY_EVENT": str(event), "SCRAPBOOK_GALLERY_AUDIO": str(audio),
            "K6_SUMMARY_TREND_STATS": "avg,min,med,max,p(50),p(90),p(95),p(99),count"}
        subprocess.run(["k6", "run", "--quiet", "--no-color", "--log-output", "none",
                        "--summary-export", str(out), "load/gallery-closure.js"], cwd=ROOT, env=environment,
                       check=True, timeout=60)

    def test_closure(self):
        event, audio, _, _, audio_row, _ = self.prepare_gallery()
        if self.load_output:
            self.run_closure_load(event, audio)
            return
        if self.browser:
            self.run_closure_browser(event, audio)
        self.verify_rotation_and_closure(event, audio, audio_row)
        logs = self.stack.logs("service") + self.stack.logs("ui")
        for field in (audio_row[7], audio_row[5], "Signature=", "PRIVATE KEY", "Depoimento da sequência"):
            self.assertTrue(field not in logs, "Foram encontrados dados privados nos logs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Valida fechamento e rotação de mídia em laboratório descartável.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true")
    mode.add_argument("--load-output", type=Path)
    options = parser.parse_args()
    if options.load_output and options.load_output.exists():
        parser.error("Informe um arquivo novo para a evidência de carga.")
    os.umask(0o077)
    case = GalleryClosureStackTests("test_closure")
    case.browser = options.browser
    case.load_output = options.load_output.resolve() if options.load_output else None
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([case])).wasSuccessful())
