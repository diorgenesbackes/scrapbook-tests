from datetime import datetime, timezone
import json
import unittest

from media_processing_stack import MediaProcessingStackTests, SMALL
from photo_submission_stack import PHOTO_FACT


class MediaPauseStackTests(MediaProcessingStackTests):
    def start_identity(self, suffix, origin, account, authorization):
        pass

    def configure_clock(self):
        # Keep the API on wall time because the publication lease is also checked by PostgreSQL.
        self.clock_file = self.stack.env_file.parent / "pause-fixture-time"

    def notify_uploaded(self, key, version, _event_time, size, *, operation="Put"):
        observed_at = datetime.fromisoformat(self.stack.app_sql("SELECT clock_timestamp();")).astimezone(timezone.utc)
        super().notify_uploaded(key, version, observed_at, size, operation=operation)

    def prepare(self):
        self.pause_config = self.stack.env_file.parent / "media-pause.compose.json"
        self.write_pause(True)
        self.stack.compose.extend(("--file", str(self.pause_config)))
        super().prepare()

    def write_pause(self, paused):
        self.pause_config.write_text(json.dumps({"services": {"service": {"environment": {
            "MediaProcessing__Paused": str(paused).lower(),
        }}}}), encoding="utf-8")

    def restart_processing(self, *, paused):
        self.write_pause(paused)
        env = self.identity(self.owner, self.authorization)
        self.stack.compose_command("up", "-d", "--force-recreate", "--wait", "service", env=env)
        self.stack.wait_for_health("/health/ready", 200, "up")

    def submit_paused_photo(self, code):
        draft = self.photo_draft(code, *SMALL.sample())
        receipt = self.submit_photos(code, draft, [SMALL.sample()])
        (file,) = self.file_ids(receipt[0])
        self.assert_receipt(code, draft, receipt)
        self.assert_original(file, SMALL.sample()[0])
        state = self.stack.app_sql(f"""
            SELECT event.state, f.processing_state,
                EXISTS (SELECT 1 FROM scrapbook.processing_jobs j WHERE j.processing_jobs_files_id = f.id)
            FROM scrapbook.files f
            JOIN scrapbook.outbox_messages event ON event.type = '{PHOTO_FACT}' AND event.payload->>'fileId' = f.id::text
            WHERE f.id = {file};
        """)
        self.assertEqual(["pending", "pending", "f"], state.split("|"))
        return file, draft, receipt

    def test_pause_and_resume_preserve_confirmed_photos(self):
        self.configure_processing()
        _, code = self.create_photo_event("Pausa da preparação após confirmação")

        first, first_draft, first_receipt = self.submit_paused_photo(code)
        self.restart_processing(paused=False)
        already_ready = self.assert_ready(first, SMALL)
        self.assert_receipt(code, first_draft, first_receipt)

        self.restart_processing(paused=True)
        second, second_draft, second_receipt = self.submit_paused_photo(code)
        self.assertEqual(already_ready, self.variant_rows(first))
        self.assert_receipt(code, first_draft, first_receipt)

        self.restart_processing(paused=False)
        self.assert_ready(second, SMALL)
        self.assertEqual(already_ready, self.variant_rows(first))
        self.assert_receipt(code, second_draft, second_receipt)
        self.wait_queue_drained()


if __name__ == "__main__":
    suite = unittest.TestSuite([MediaPauseStackTests("test_pause_and_resume_preserve_confirmed_photos")])
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
