import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
import secrets
import subprocess
import unittest
from uuid import UUID

from docker_stack import ROOT
from media_processing_stack import FAILURE_FACT, PHOTO_FACT, MediaProcessingStackTests, SMALL


OPERATOR = "fixture_media_operator"
UNPRIVILEGED = "fixture_media_unprivileged"
INCIDENT = "F10-STORY-004"
REVISION = "1" * 40


class MediaRecoveryStackTests(MediaProcessingStackTests):
    def configure_clock(self):
        super().configure_clock()
        runner = (self.stack.env_file.parent / "service-clock" / "ScrapBook.Api" / "Runners"
            / "MediaPreparationRecoveryRunner.cs")
        contents = runner.read_text(encoding="utf-8")
        registration = "services.AddSingleton(TimeProvider.System);"
        self.assertEqual(1, contents.count(registration))
        runner.write_text(contents.replace(registration,
            "services.AddSingleton<TimeProvider, EventFixtureTimeProvider>();"), encoding="utf-8")

    def configure_recovery(self):
        self.configure_processing()
        self.history_before = self.admission + timedelta(seconds=1)
        self.operator_password = secrets.token_hex(32)
        self.admin_sql(f"""
            CREATE ROLE {OPERATOR} LOGIN PASSWORD '{self.operator_password}';
            CREATE ROLE {UNPRIVILEGED} LOGIN PASSWORD '{self.operator_password}';
            GRANT CONNECT ON DATABASE scrapbook TO {OPERATOR}, {UNPRIVILEGED};
            GRANT scrapbook_media_operator TO {OPERATOR} WITH INHERIT TRUE, SET FALSE;
        """)
        subscriptions = self.aws(("sns", "list-subscriptions-by-topic"), "--topic-arn", self.topic)["Subscriptions"]
        (subscription,) = subscriptions
        self.aws(("sns", "unsubscribe"), "--subscription-arn", subscription["SubscriptionArn"])
        self.observer = self.subscribe("fixture-f1004-observer")

    def recover(self, mode, *selection, code="OK", exit_code=0, apply=False, user=OPERATOR, enabled=True):
        environment = {
            "DOTNET_ENVIRONMENT": "Development",
            "MediaRecovery__Enabled": str(enabled).lower(),
            "ConnectionStrings__ScrapBookMediaRecovery": (
                f"Host=postgres;Port=5432;Database=scrapbook;Username={user};Password={self.operator_password};"
                "Timeout=5;GSS Encryption Mode=Disable"
            ),
        }
        if mode == "history":
            environment["MediaRecovery__HistoryBeforeUtc"] = self.history_before.strftime("%Y-%m-%dT%H:%M:%S.0000000+00:00")
        options = [argument for key in environment for argument in ("-e", key)]
        result = self.stack.compose_command("exec", "-T", *options, "service", "dotnet", "ScrapBook.Api.dll",
            "media-recover", mode, *map(str, selection), INCIDENT, REVISION, *(("--apply",) if apply else ()),
            env=environment, check=False)
        response = result.stderr if exit_code else result.stdout
        self.assertEqual(exit_code, result.returncode, result.stdout + result.stderr)
        try:
            data = json.loads(response)
        except json.JSONDecodeError:
            self.fail(f"Saída inválida do CLI {mode}. stdout={result.stdout!r}, stderr={result.stderr!r}")
        self.assertEqual(code, data["code"])
        self.assertEqual("", result.stdout if exit_code else result.stderr)
        return data

    def assert_batch(self, data, cursor, examined, changed, rejected=0, deferred=0):
        self.assertEqual({"code": "OK", "nextId": str(cursor), "examined": examined, "changed": changed,
            "rejected": rejected, "deferred": deferred}, data)

    def submit_for_recovery(self, code, *, received_at=None):
        draft = self.photo_draft(code, *SMALL.sample())
        submission = self.submit_photos(code, draft, [SMALL.sample()], received_at=received_at)
        (file,) = self.file_ids(submission[0])
        envelope, message = self.capture_envelope(self.observer, file)
        return file, draft, submission, envelope, message

    def job(self, file):
        job = self.stack.app_sql(f"""
            SELECT id, state, retry_cycle, attempt_count, is_historical, confirmation_message_id,
                   confirmation_correlation_id, confirmed_at
            FROM scrapbook.processing_jobs WHERE processing_jobs_files_id = {file};
        """)
        return job.split("|") if job else []

    def delivery(self, message):
        return self.stack.app_sql(f"""
            SELECT encode(payload_hash, 'hex'), state, attempt_count
            FROM scrapbook.processed_messages WHERE consumer = 'media-preparation' AND source = 'internal'
                AND message_id = '{message}';
        """).splitlines()

    def deliver(self, envelope):
        self.aws(("sqs", "send-message"), "--queue-url", self.queue, "--message-body", envelope)

    def audit(self, event):
        entries = self.admin_sql(f"""
            SELECT json_build_object('action', action, 'subject', subject_id, 'outcome', outcome,
                'reason', reason_code, 'details', after_state, 'correlation', correlation_id)
            FROM scrapbook.audit_entries
            WHERE audit_entries_events_id = {event} AND action LIKE 'media.%' ORDER BY id;
        """).splitlines()
        parsed = [json.loads(row) for row in entries]
        for entry in parsed:
            self.assertEqual({"databasePrincipal", "incident", "correctiveRevision", "cycle", "messageId",
                "requestedEventId"}, set(entry["details"]))
            self.assertEqual((OPERATOR, INCIDENT, REVISION, event), tuple(entry["details"][key]
                for key in ("databasePrincipal", "incident", "correctiveRevision", "requestedEventId")))
            self.assertTrue(UUID(entry["correlation"]).int)
        return parsed

    def test_history(self):
        self.configure_recovery()
        event, code = self.create_photo_event("Recuperação das fotos históricas")
        live_event, live_code = self.create_photo_event("Foto de um envio novo")
        first = self.submit_for_recovery(code)
        fallback = self.submit_for_recovery(code)
        unverified = self.submit_for_recovery(code)
        completed, receipt_only, rejected = (item[0] for item in (first, fallback, unverified))
        live_at = self.history_before + timedelta(seconds=1)
        self.set_time(live_at.isoformat())
        self.admin_sql(f"""
            DELETE FROM scrapbook.outbox_messages WHERE message_id IN ('{fallback[4]}', '{unverified[4]}');
            UPDATE scrapbook.upload_sessions SET request_correlation_id = '00000000-0000-0000-0000-000000000000'
            WHERE upload_sessions_records_id = (SELECT files_records_id FROM scrapbook.files WHERE id = {rejected});
        """)
        self.recover("history", event, 0, 1, code="MEDIA_RECOVERY_DISABLED", exit_code=3, enabled=False)
        self.recover("history", event, 0, 101, code="MEDIA_RECOVERY_INVALID_ARGUMENT", exit_code=2)
        self.recover("history", event, 0, 1, code="MEDIA_RECOVERY_FORBIDDEN", exit_code=3,
            user=UNPRIVILEGED, apply=True)
        self.assert_batch(self.recover("history", event, 0, 1), completed, 1, 0, deferred=1)
        self.assertEqual([], self.job(completed))
        self.assertEqual([], self.delivery(first[4]))
        self.assertEqual([], self.audit(event))

        live, live_draft, live_submission, envelope, _ = self.submit_for_recovery(live_code, received_at=live_at)
        self.assert_batch(self.recover("history", live_event, 0, 1), 0, 0, 0)
        subprocess.run(["docker", "stop", self.stack.project + "-other"], env=self.stack.environment,
            capture_output=True, check=True, timeout=20)
        with self.pause_promotion(file=completed):
            self.assert_batch(self.recover("history", event, 0, 1, apply=True), completed, 1, 1)
            self.wait_for(lambda: self.promotion_sessions(granted=False),
                "O único worker com capacidade histórica não chegou à pausa de promoção.")
            self.assert_batch(self.recover("history", event, completed, 1, apply=True), receipt_only, 1, 1)
            self.assert_batch(self.recover("history", event, receipt_only, 1, apply=True), rejected, 1, 0, rejected=1)
            self.assert_batch(self.recover("history", event, rejected, 1, apply=True), rejected, 0, 0)

            self.deliver(envelope)
            self.assert_ready(live, SMALL)
            self.assertEqual("f", self.job(live)[4])
            self.assertEqual(["running", "1", "1", "t"], self.job(completed)[1:5])
            self.assertEqual(["pending", "1", "0", "t"], self.job(receipt_only)[1:5])
            self.assertEqual([], self.job(rejected))
            self.assert_receipt(live_code, live_draft, live_submission)

        self.assert_ready(completed, SMALL)
        self.assert_batch(self.recover("history", event, 0, 1, apply=True), completed, 1, 0)
        ready = self.wait_for(lambda: self.variant_rows(receipt_only), "A foto admitida pelo recibo não ficou disponível.", 55)
        self.assertEqual(["image", "thumbnail"], [row[0] for row in ready])
        self.assertEqual(["completed", "1", "1", "t"], self.job(receipt_only)[1:5])
        self.assertEqual("0", self.stack.app_sql(f"""
            SELECT count(*) FROM scrapbook.outbox_messages WHERE message_id = '{fallback[4]}';
        """))
        for file, draft, submission, envelope, message in (first, fallback):
            canonical = json.loads(envelope)
            persisted = self.job(file)
            self.assertEqual((message, canonical["correlationId"], datetime.fromisoformat(canonical["data"]["confirmedAt"])),
                (persisted[5], persisted[6], datetime.fromisoformat(persisted[7])))
            self.assertEqual(1, len(self.delivery(message)))
            self.assert_receipt(code, draft, submission)
            self.assert_original(file, SMALL.sample()[0])
        self.assert_receipt(code, unverified[1], unverified[2])
        self.assertEqual([(completed, "success", "MEDIA_HISTORY_OUTBOX"),
            (receipt_only, "success", "MEDIA_HISTORY_RECEIPT"), (rejected, "rejected", "MEDIA_HISTORY_RECEIPT_UNVERIFIED")],
            [(row["subject"], row["outcome"], row["reason"]) for row in self.audit(event)])

    def fail_photo(self, event, code, *, redrive=False):
        file, draft, submission, envelope, message = self.submit_for_recovery(code)
        self.replace_source_checksum(file, "00" * 32)
        if redrive:
            self.recover("redrive", event, message, code="MEDIA_REDRIVE_ADMISSION_PREVIEW")
            self.assertEqual([], self.job(file))
            self.assertEqual([], self.delivery(message))
            self.recover("redrive", event, message, code="MEDIA_REDRIVE_ADMITTED", apply=True)
        else:
            self.deliver(envelope)
        self.assertEqual(["prepare|MEDIA_SOURCE_INTEGRITY|failed|0"], self.wait_for(
            lambda: self.failure_facts(file), "A tentativa não registrou a falha definitiva de verificação.", 55))
        self.replace_source_checksum(file, sha256(SMALL.sample()[0]).hexdigest())
        self.assertEqual(["failed", "1", "1", "f"], self.job(file)[1:5])
        return file, draft, submission, envelope, message

    def reopen_photo(self, event, file):
        self.recover("reopen", event, file, 1, 1, code="MEDIA_REOPEN_PREVIEW")
        self.assertEqual(["failed", "1", "1"], self.job(file)[1:4])
        self.recover("reopen", event, file, 1, 1, code="MEDIA_REOPEN_APPLIED", apply=True)
        self.recover("reopen", event, file, 1, 1, code="MEDIA_REOPEN_JOB_INELIGIBLE", exit_code=3, apply=True)
        ready = self.wait_for(lambda: self.variant_rows(file), "A foto após a reabertura não ficou disponível.", 55)
        self.assertEqual(["image", "thumbnail"], [row[0] for row in ready])
        self.assertEqual(["completed", "2", "1"], self.job(file)[1:4])
        self.assertEqual(["1|failed|MEDIA_SOURCE_INTEGRITY", "2|succeeded|"], self.stack.app_sql(f"""
            SELECT number, state, error_code FROM scrapbook.processing_attempts
            WHERE processing_attempts_files_id = {file} ORDER BY number;
        """).splitlines())
        return ready

    def test_redrive_reopen(self):
        self.configure_recovery()
        event, code = self.create_photo_event("Reabertura após falha definitiva")
        other_event, other_code = self.create_photo_event("Outro evento para escopo de recuperação")
        orphan, _, _, _, orphan_message = self.submit_for_recovery(other_code)
        file, draft, submission, envelope, message = self.fail_photo(event, code, redrive=True)
        self.assert_receipt(code, draft, submission)
        confirmed = self.confirmed_rows(submission[0])
        self.assertTrue(confirmed)
        original = self.original(file)
        fingerprint = self.job(file)
        delivery = self.delivery(message)
        self.assertEqual(1, len(delivery))
        self.assertEqual(["completed", "1"], delivery[0].split("|")[1:])
        self.recover("redrive", other_event, message, code="MEDIA_REDRIVE_FACT_UNPROVEN", exit_code=3, apply=True)
        self.recover("reopen", other_event, file, 1, 1, code="MEDIA_REOPEN_JOB_NOT_FOUND", exit_code=3, apply=True)
        self.admin_sql(f"""
            DELETE FROM scrapbook.processed_messages WHERE consumer = 'media-preparation' AND source = 'internal'
                AND message_id = '{message}';
        """)
        self.set_time((self.admission + timedelta(days=31)).isoformat())
        self.recover("redrive", other_event, orphan_message, code="MEDIA_REDRIVE_EFFECT_UNPROVEN", exit_code=3, apply=True)
        self.assertEqual([], self.job(orphan))
        self.assertEqual([], self.delivery(orphan_message))
        self.recover("redrive", event, message, code="MEDIA_REDRIVE_PROTECTION_PREVIEW")
        self.assertEqual([], self.delivery(message))
        self.assertEqual(fingerprint, self.job(file))
        self.recover("redrive", event, message, code="MEDIA_REDRIVE_PROTECTION_RESTORED", apply=True)
        self.recover("redrive", event, message, code="MEDIA_REDRIVE_ALREADY_PROTECTED", apply=True)
        self.assertEqual(delivery, self.delivery(message))
        self.assertEqual(fingerprint, self.job(file))

        ready = self.reopen_photo(event, file)
        self.deliver(envelope)
        self.deliver(envelope)
        self.wait_queue_drained()
        self.assertEqual(ready, self.variant_rows(file))
        self.assertEqual(fingerprint[0], self.job(file)[0])
        self.assertEqual(fingerprint[4:], self.job(file)[4:])
        self.assertEqual(delivery, self.delivery(message))
        self.assertEqual("1|1", self.stack.app_sql(f"""
            SELECT count(*), count(DISTINCT message_id) FROM scrapbook.outbox_messages
            WHERE type = '{FAILURE_FACT}' AND causation_id = '{message}' AND payload ->> 'fileId' = '{file}';
        """))
        self.assertEqual(original, self.original(file))
        self.assert_original(file, SMALL.sample()[0])
        self.assertEqual(confirmed, self.confirmed_rows(submission[0]))
        self.assertEqual(404, self.get_status(*submission[:2])[0])
        reopen_audit = [row for row in self.audit(event) if row["action"] == "media.reopen"]
        self.assertEqual([("MEDIA_REOPEN_PREVIEW", "success", 1), ("MEDIA_REOPEN_APPLIED", "success", 2),
            ("MEDIA_REOPEN_JOB_INELIGIBLE", "rejected", 2)],
            [(row["reason"], row["outcome"], row["details"]["cycle"]) for row in reopen_audit])
        self.assertTrue(all(row["subject"] == file for row in reopen_audit))

    def failed_objects(self, file):
        return [row.split("|") for row in self.stack.app_sql(f"""
            SELECT object.id, object.object_key, object.state, COALESCE(object.version_id, '')
            FROM scrapbook.storage_objects AS object
            JOIN scrapbook.processing_attempts AS attempt ON attempt.id = object.storage_objects_processing_attempts_id
            WHERE object.storage_objects_files_id = {file} AND attempt.state = 'failed' ORDER BY object.id;
        """).splitlines()]

    def put_cleanup_version(self, key):
        bucket = self.storage["bucket"]
        written = self.aws(("s3api", "put-object"), "--bucket", bucket, "--key", key, "--body", str(ROOT / SMALL.path))
        version = str(UUID(written["VersionId"]))
        head = self.aws(("s3api", "head-object"), "--bucket", bucket, "--key", key, "--version-id", version)
        return version, datetime.fromisoformat(head["LastModified"])

    def record_failed_output_version(self, object_id, version, last_modified):
        self.admin_sql(f"""
            UPDATE scrapbook.storage_objects SET state = 'stored', version_id = '{version}',
                size = {len(SMALL.sample()[0])}, last_modified_at = '{last_modified.isoformat()}',
                observed_at = '{last_modified.isoformat()}', stored_at = '{last_modified.isoformat()}'
            WHERE id = {int(object_id)} AND state = 'planned';
        """)

    def test_cleanup(self):
        self.configure_recovery()
        event, code = self.create_photo_event("Limpeza de versão de uma tentativa encerrada")
        other_event, _ = self.create_photo_event("Outro evento para escopo de limpeza")
        file, draft, submission, _, _ = self.fail_photo(event, code)
        original = self.original(file)
        ready = self.reopen_photo(event, file)
        image, thumbnail = self.failed_objects(file)
        image_id, image_key, _, _ = image
        thumbnail_id, thumbnail_key, _, _ = thumbnail
        self.assertTrue(image_key.endswith("/image.jpg"))
        self.assertTrue(thumbnail_key.endswith("/thumbnail.jpg"))
        self.assertEqual(["planned", ""], image[2:])
        self.assertEqual(["planned", ""], thumbnail[2:])
        cursor = max(int(image_id), int(thumbnail_id))

        stored = self.put_cleanup_version(image_key)
        self.record_failed_output_version(image_id, *stored)
        detached = self.put_cleanup_version(image_key)
        neighbor_key = image_key + ".fixture-neighbor"
        neighbor = self.put_cleanup_version(neighbor_key)
        ambiguous = [self.put_cleanup_version(thumbnail_key), self.put_cleanup_version(thumbnail_key)]
        cutoff = max(instant for _, instant in (stored, detached, neighbor, *ambiguous))
        def current_second():
            return int(self.stack.compose_command("exec", "-T", "service", "date", "-u", "+%s").stdout)

        self.wait_for(lambda: current_second() >= int(cutoff.timestamp()) + 2,
            "O relógio da VM não avançou para a gravação da versão nova.", 10)
        recent = self.put_cleanup_version(image_key)
        self.assertLess(cutoff, recent[1])

        self.assert_batch(self.recover("cleanup", event, 0, 100, apply=True), 0, 0, 0)
        self.set_time((cutoff + timedelta(hours=24, milliseconds=100)).isoformat())
        self.assert_batch(self.recover("cleanup", other_event, 0, 100, apply=True), 0, 0, 0)
        self.recover("cleanup", event, 0, 100, code="MEDIA_RECOVERY_FORBIDDEN", exit_code=3,
            user=UNPRIVILEGED, apply=True)
        before = self.failed_objects(file)
        self.assert_batch(self.recover("cleanup", event, 0, 100), cursor, 2, 0)
        self.assertEqual(before, self.failed_objects(file))
        self.assertEqual({stored[0], detached[0], recent[0]}, self.object_versions(image_key))
        self.assertFalse(any(row["action"] == "media.cleanup" for row in self.audit(event)))

        self.assert_batch(self.recover("cleanup", event, 0, 100, apply=True), cursor, 2, 1, deferred=1)
        after = self.failed_objects(file)
        self.assertEqual([image_id, image_key, "deleted", stored[0]], after[0])
        self.assertEqual(thumbnail, after[1])
        self.assertEqual(f"{image_id}|completed|{stored[0]}|t", self.stack.app_sql(f"""
            SELECT cleanup_jobs_storage_objects_id, state, artifact_version_id, lease_until IS NULL
            FROM scrapbook.cleanup_jobs WHERE action = 'delete_object'
                AND cleanup_jobs_storage_objects_id IN ({int(image_id)}, {int(thumbnail_id)});
        """))
        self.assertEqual({detached[0], recent[0]}, self.object_versions(image_key))
        self.assertEqual({neighbor[0]}, self.object_versions(neighbor_key))
        self.assertEqual({version for version, _ in ambiguous}, self.object_versions(thumbnail_key))
        versions = self.aws(("s3api", "list-object-versions"), "--bucket", self.storage["bucket"], "--prefix", image_key)
        self.assertNotIn(image_key, {item["Key"] for item in versions.get("DeleteMarkers", [])})
        self.assert_batch(self.recover("cleanup", event, cursor, 100, apply=True), cursor, 0, 0)
        self.assertEqual(ready, self.variant_rows(file))
        for row in ready:
            _, body = self.read_object(*row[3:6])
            self.assertEqual(row[7], sha256(body).hexdigest())
        self.assertEqual(original, self.original(file))
        self.assert_original(file, SMALL.sample()[0])
        self.assert_receipt(code, draft, submission)
        cleanup_audit = [row for row in self.audit(event) if row["action"] == "media.cleanup"]
        self.assertEqual([(file, "success", "cleanup_claimed"), (file, "success", "expired_attempt_version_removed")],
            [(row["subject"], row["outcome"], row["reason"]) for row in cleanup_audit])


if __name__ == "__main__":
    cases = {"history": "test_history", "redrive-reopen": "test_redrive_reopen", "cleanup": "test_cleanup"}
    parser = argparse.ArgumentParser(description="Valida a recuperação operacional de mídias em stack descartável.")
    parser.add_argument("case", nargs="?", choices=cases, help="Executa só o cenário informado.")
    selected = parser.parse_args().case
    tests = [cases[selected]] if selected else cases.values()
    suite = unittest.TestSuite(MediaRecoveryStackTests(test) for test in tests)
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
