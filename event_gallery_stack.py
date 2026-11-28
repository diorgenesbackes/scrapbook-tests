import argparse
import os
from pathlib import Path
import subprocess
import unittest
from urllib.parse import urlencode

from docker_stack import ROOT, available_ports
from event_access_stack import BEFORE, OPENING, EventAccessStackTests
from event_stack import DRAFT, EVENTS


PAGE_FIELDS = {"id", "recordId", "category", "mediaType", "receivedAt", "senderName", "caption", "state", "thumbnail"}
PRIVATE_MARKERS = ("submissions/derived/", "fixture-gallery-bucket", "fixture-gallery-version")
PROBLEM_FIELDS = {"type", "title", "status", "detail", "code", "correlationId", "traceId"}


class EventGalleryStackTests(EventAccessStackTests):
    def seed_gallery(self, event_id, *, extra=0):
        self.assertTrue(event_id.isdecimal())
        self.assertIn(extra, (0, 250))
        sql = (ROOT / "gallery" / "seed.sql").read_text(encoding="utf-8")
        return self.admin_sql(f"\\set event_id {event_id}\n\\set extra {extra}\n" + sql).splitlines()

    @staticmethod
    def gallery_path(event_id):
        return f"{EVENTS}/{event_id}/gallery"

    def assert_private_response(self, headers, data):
        self.assertIn("no-store", {part.strip() for part in headers["Cache-Control"].split(",")})
        for marker in PRIVATE_MARKERS:
            self.assertNotIn(marker, str(data))

    def gallery_success(self, path, **options):
        status, headers, data = self.request(path, **options)
        self.assertEqual(200, status, data)
        self.assert_private_response(headers, data)
        return data

    def gallery_problem(self, path, expected, **options):
        status, headers, data = self.request(path, **options)
        self.assertEqual(expected, (status, data.get("code")))
        self.assert_private_response(headers, data)
        self.assertTrue(set(data) <= PROBLEM_FIELDS, set(data))
        self.assertNotIn("Remetente", str(data))

    def verify_boundary_and_paging(self, event_id, ordered):
        path = self.gallery_path(event_id)
        locked = (403, "EVENT_CONTENT_LOCKED")
        self.gallery_problem(path, locked)
        self.gallery_problem(path + "/" + ordered[0], locked, other=True)
        self.gallery_problem(path, (401, "IDENTITY_AUTHENTICATION_REQUIRED"), anonymous=True)
        self.gallery_problem(path, (404, "RESOURCE_NOT_FOUND"), outsider=True)
        self.set_time(OPENING)

        first = self.gallery_success(path)
        self.assertEqual({"items", "nextCursor", "hasMore"}, set(first))
        self.assertTrue(first["hasMore"] and first["nextCursor"])
        self.assertEqual(ordered[:10], [item["id"] for item in first["items"]])
        self.assertEqual(first["items"], self.gallery_success(path, other=True)["items"])
        for item in first["items"]:
            self.assertEqual(PAGE_FIELDS, set(item))
            self.assertIsNone(item["thumbnail"])
        follow = path + "?" + urlencode({"cursor": first["nextCursor"]})
        second = self.gallery_success(follow)
        self.assertFalse(second["hasMore"])
        self.assertIsNone(second["nextCursor"])
        self.assertEqual(ordered[10:], [item["id"] for item in second["items"]])
        photos = [first["items"][-1], *second["items"]]
        self.assertEqual(["available", "processing", "unavailable", "unavailable"], [item["state"] for item in photos])
        self.assertEqual({"Remetente do conjunto"}, {item["senderName"] for item in photos})
        self.assertEqual({"Legenda do conjunto"}, {item["caption"] for item in photos})
        self.assertEqual(ordered[9:], [item["id"] for item in self.gallery_success(path + "?filter=moment")["items"]])
        self.assertEqual(ordered[:9], [item["id"] for item in self.gallery_success(path + "?filter=testimonial")["items"]])
        self.assertEqual("Depoimento sintético 1", self.gallery_success(path + "/" + ordered[0])["text"])
        self.assertIsNone(self.gallery_success(path + "/" + ordered[-1])["text"])

        invalid = (400, "REQUEST_VALIDATION_FAILED")
        for suffix in ("?filter=unsupported", "?filter=all&filter=moment", "?cursor=broken",
                       "?" + urlencode({"filter": "moment", "cursor": first["nextCursor"]})):
            self.assertEqual(invalid, self.problem(path + suffix))
        self.assertEqual(invalid, self.problem(follow, other=True))
        self.verify_cursor_across_replicas(follow, second)
        print("Abertura em Brasília, autorização, cursor e estados da mídia conferidos.", flush=True)

    def verify_cursor_across_replicas(self, follow, expected):
        _, port, _ = available_ports()
        origin = f"http://127.0.0.1:{port}"
        self.start_identity("gallery-replica", origin, self.owner, self.authorization)
        self.assertEqual(expected, self.gallery_success(follow, identity=(origin, self.authorization)))

    def verify_isolation_and_reclosing(self, original, ordered):
        movable = self.immediate_event(DRAFT["startsAt"])
        self.add_second_owner(movable)
        movable_first = self.seed_gallery(movable)[0]
        path = self.gallery_path(movable)
        self.gallery_problem(path + "/" + ordered[0], (404, "RESOURCE_NOT_FOUND"))
        self.gallery_problem(self.gallery_path(original) + "/" + movable_first, (404, "RESOURCE_NOT_FOUND"))
        self.verify_late_confirmation(movable, path)
        self.gallery_success(path + "/" + movable_first, other=True)
        state = self.request(f"{EVENTS}/{movable}")[2]
        close = {"mode": "scheduled", "opensOn": "2033-03-02", "expectedVersion": state["version"]}
        self.assertEqual(200, self.request(f"{EVENTS}/{movable}/opening-policy", draft=close, method="PUT")[0])
        self.gallery_problem(path, (403, "EVENT_CONTENT_LOCKED"))
        self.gallery_problem(path + "/" + movable_first, (403, "EVENT_CONTENT_LOCKED"), other=True)
        self.admin_sql(f"""
            DELETE FROM scrapbook.event_members WHERE event_members_events_id = {movable}
                AND event_members_accounts_id = {self.other};
        """)
        self.gallery_problem(path, (404, "RESOURCE_NOT_FOUND"), other=True)
        logs = self.stack.logs("service") + self.stack.logs("ui")
        for marker in (*PRIVATE_MARKERS, "Depoimento sintético 1", "Legenda do conjunto"):
            self.assertNotIn(marker, logs)

    def verify_late_confirmation(self, event_id, path):
        first = self.gallery_success(path)
        continuation = path + "?" + urlencode({"cursor": first["nextCursor"]})
        second = self.gallery_success(continuation)
        self.admin_sql(f"""
            INSERT INTO scrapbook.records (
                records_events_id, records_consent_notices_id, category, format, sender_name, message,
                expected_file_count, consented_at, submitted_at, received_at, confirmed_at, state
            )
            SELECT {event_id}, id, 'testimonial', 'text', 'Remetente tardio', 'Confirmação posterior',
                0, timestamp '2027-12-28 15:00:00', timestamp '2027-12-28 15:00:00',
                timestamp '2027-12-28 15:59:59', timestamp '2027-12-28 16:05:00', 'confirmed'
            FROM scrapbook.consent_notices WHERE code = 'fixture-gallery';
        """)
        self.assertEqual(second, self.gallery_success(continuation))
        self.assertEqual("Remetente tardio", self.gallery_success(path)["items"][0]["senderName"])

    def run_gallery_browser(self, event_id):
        environment = self.stack.environment | {
            "PLAYWRIGHT_BASE_URL": self.origin,
            "SCRAPBOOK_TEST_AUTHORIZATION": self.authorization,
            "SCRAPBOOK_TEST_CLOCK_FILE": str(self.clock_file),
            "SCRAPBOOK_TEST_GALLERY_EVENT_ID": event_id,
        }
        if environment.pop("NO_COLOR", None):
            environment.update(FORCE_COLOR="0", DEBUG_COLORS="0")
        subprocess.run(["npm", "exec", "--", "playwright", "test", "--config", "playwright.gallery.config.ts", "event-gallery.spec.ts",
                        "--project", "chromium-desktop", "--project", "android-emulado"], cwd=ROOT,
                       env=environment, check=True, timeout=120)

    def run_gallery_load(self):
        events = [self.immediate_event(DRAFT["startsAt"]) for _ in range(2)]
        for event_id in events:
            self.add_second_owner(event_id)
            self.seed_gallery(event_id, extra=250)
        fixture = []
        for event_id, alternate in zip(events, (False, True), strict=True):
            gallery = self.gallery_path(event_id)
            page = self.gallery_success(gallery, other=alternate)
            detail = gallery + "/" + page["items"][0]["id"]
            for _ in range(15):
                deep = gallery + "?" + urlencode({"cursor": page["nextCursor"]})
                page = self.gallery_success(deep, other=alternate)
            fixture.append((gallery, deep, gallery + "?filter=testimonial", detail))
        out = self.load_output
        out.parent.mkdir(parents=True, exist_ok=True)
        env = {"PATH": self.stack.environment["PATH"], "K6_NO_USAGE_REPORT": "true"}
        for position, (origin, auth, paths) in enumerate(zip(
            (self.origin, self.second_origin), (self.authorization, self.second_authorization), fixture, strict=True
        )):
            prefix = f"SCRAPBOOK_GALLERY_{position}_"
            env.update({prefix + "ORIGIN": origin, prefix + "AUTHORIZATION": auth, **{
                prefix + key: value for key, value in zip(("FIRST", "DEEP", "FILTERED", "DETAIL"), paths, strict=True)
            }})
        subprocess.run(["k6", "run", "--quiet", "--no-color", "--log-output", "none",
                        "--summary-export", str(out), "load/event-gallery.js"], cwd=ROOT, env=env, check=True, timeout=60)

    def test_gallery_flow(self):
        self.configure_clock()
        self.prepare()
        scheduled = self.scheduled_event()
        self.add_second_owner(scheduled)
        ordered = self.seed_gallery(scheduled)
        self.assertEqual(13, len(ordered))
        self.verify_boundary_and_paging(scheduled, ordered)
        self.verify_isolation_and_reclosing(scheduled, ordered)
        if self.browser:
            self.run_gallery_browser(scheduled)
        if self.load_output:
            self.run_gallery_load()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Valida as lembranças em uma stack descartável.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true")
    mode.add_argument("--load-output", type=Path, help="Arquivo novo para o resumo do k6 no laboratório.")
    options = parser.parse_args()
    if options.load_output and options.load_output.exists():
        parser.error("Informe um arquivo novo para a evidência.")
    os.umask(0o077)
    test = EventGalleryStackTests("test_gallery_flow")
    test.browser = options.browser
    test.load_output = options.load_output.resolve() if options.load_output else None
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([test])).wasSuccessful())
