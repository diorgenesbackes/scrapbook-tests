import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import platform
import time
import unittest
from urllib.parse import quote_plus

from media_recovery_stack import MediaRecoveryStackTests, PHOTO_FACT, SMALL
from photo_submission_stack import utc_timestamp


HISTORY_SENDS_PER_EVENT = 8
HISTORY_FILES_PER_SEND = 5
LIVE_SENDS_PER_EVENT = 6
EVENTS = 2
REPLICAS = 2
WINDOW_SECONDS = 300
POLL_SECONDS = 0.5


def summarize(rows, expected, observed_at):
    counts = Counter()
    durations = []
    for row in rows:
        start, ready, failed = (row[key] for key in ("start", "ready", "failed"))
        if start is None:
            counts["notAdmitted"] += 1
        elif ready is not None:
            seconds = (ready - start).total_seconds()
            if seconds < 0:
                raise ValueError("Prontidão anterior ao início da medição.")
            durations.append(seconds)
            counts["readyWithinWindow" if seconds <= WINDOW_SECONDS else "readyAfterWindow"] += 1
        elif failed is not None:
            counts["failed"] += 1
        else:
            elapsed = (observed_at - start).total_seconds()
            counts["pendingAtWindow" if elapsed >= WINDOW_SECONDS else "pendingBeforeWindow"] += 1
    durations.sort()
    return {
        "expected": expected,
        "observed": len(rows),
        "notConfirmed": expected - len(rows),
        **{state: counts[state] for state in ("notAdmitted", "readyWithinWindow", "readyAfterWindow",
            "failed", "pendingAtWindow", "pendingBeforeWindow")},
        "readyWithinWindowPercent": 100 * counts["readyWithinWindow"] / len(rows) if rows else None,
        "readyLatencySeconds": {
            "n": len(durations),
            **{f"p{percent}": durations[math.ceil(percent * len(durations) / 100) - 1] if durations else None
                for percent in (50, 95, 99)},
            "max": durations[-1] if durations else None,
        },
    }


def overlaps(history, at):
    return at is not None and any(row["start"] is not None and row["start"] <= at
        and (row["ready"] is None or row["ready"] > at)
        and (row["failed"] is None or row["failed"] > at) for row in history)


class MediaRecoveryLoadTests(MediaRecoveryStackTests):
    output: Path

    def configure_clock(self):
        # Persist actual commit times on this disposable database while the app and CLI use their real UTC clock.
        override = self.stack.env_file.parent / "load-commit-clock.compose.json"
        override.write_text(json.dumps({"services": {"postgres": {
            "command": ["postgres", "-c", "track_commit_timestamp=on"],
        }}}), encoding="utf-8")
        self.stack.compose.extend(("--file", str(override)))

    def set_time(self, value):
        pass

    def stage(self, code, count):
        photos = [SMALL.sample()] * count
        draft = self.draft_moment(code, photos)
        path, bearer = self.admit(code, draft)
        uploads = self.upload_group(path, bearer, draft, photos)
        return path, bearer, uploads

    def publish_uploads(self, attempts, size):
        uploads = [upload for _, _, group in attempts for upload in group]
        for start in range(0, len(uploads), 10):
            observed = utc_timestamp(datetime.now(timezone.utc))
            envelope = {"Records": [{
                "eventVersion": "2.1", "eventSource": "aws:s3", "eventTime": observed,
                "eventName": "ObjectCreated:Put", "s3": {"bucket": {"name": self.storage["bucket"]},
                    "object": {"key": quote_plus(key), "versionId": version, "size": size}},
            } for key, version in uploads[start:start + 10]]}
            self.aws(("sqs", "send-message"), "--queue-url", self.storage["queueUrl"],
                "--message-body", json.dumps(envelope))

    def wait_for_receipt(self, attempt):
        path, bearer, _ = attempt
        return self.wait_for_status(path, bearer, "confirmed")

    def snapshot(self, events):
        event_a, event_b = events
        output = self.admin_sql(f"""
            SELECT clock_timestamp();
            SELECT r.records_events_id, r.confirmed_at AT TIME ZONE 'America/Sao_Paulo',
                pg_xact_commit_timestamp(history.xmin), j.is_historical,
                CASE WHEN j.state = 'completed' AND f.processing_state = 'available'
                    AND variants.ready_count = 2 THEN variants.ready_at END,
                CASE WHEN j.state = 'failed' THEN pg_xact_commit_timestamp(j.xmin) END
            FROM scrapbook.records r
            JOIN scrapbook.files f ON f.files_records_id = r.id
            LEFT JOIN scrapbook.processing_jobs j ON j.processing_jobs_files_id = f.id
                AND j.profile_version = f.profile_version AND j.kind = 'photo_prepare'
            LEFT JOIN scrapbook.audit_entries history ON history.audit_entries_events_id = r.records_events_id
                AND history.subject_id = f.id AND history.action = 'media.history' AND history.outcome = 'success'
            LEFT JOIN LATERAL (
                SELECT count(*) AS ready_count, max(pg_xact_commit_timestamp(v.xmin)) AS ready_at
                FROM scrapbook.file_variants v
                JOIN scrapbook.storage_objects o ON o.id = v.file_variants_storage_objects_id
                    AND o.storage_objects_files_id = f.id AND o.state = 'stored' AND o.kind = 'derived'
                WHERE v.file_variants_files_id = f.id AND v.profile_version = f.profile_version
                    AND v.state = 'ready' AND v.kind IN ('image', 'thumbnail')
            ) variants ON true
            WHERE r.records_events_id IN ({event_a}, {event_b}) AND r.state = 'confirmed' AND f.kind = 'photo';
        """).splitlines()
        cohorts = {"history": [], "live": []}
        for line in output[1:]:
            event, confirmed, admitted, historical, ready, failed = line.split("|")
            confirmed = datetime.fromisoformat(confirmed)
            group = "history" if confirmed < self.history_before else "live"
            self.assertIn(historical, ("", "t" if group == "history" else "f"),
                "O trabalho foi admitido na coorte errada.")
            cohorts[group].append({"event": "A" if int(event) == event_a else "B", "confirmed": confirmed,
                "start": (datetime.fromisoformat(admitted) if admitted else None) if group == "history" else confirmed,
                "ready": datetime.fromisoformat(ready) if ready else None,
                "failed": datetime.fromisoformat(failed) if failed else None})
        return datetime.fromisoformat(output[0]), cohorts

    def report(self, target, snap):
        observed, groups = snap
        history, live = groups["history"], groups["live"]
        target["liveConfirmedWithAdmittedHistoryOutstanding"] = sum(overlaps(history, row["confirmed"]) for row in live)
        target["liveReadyWithAdmittedHistoryOutstanding"] = sum(overlaps(history, row["ready"]) for row in live)
        for name, expected_each in (("history", HISTORY_SENDS_PER_EVENT * HISTORY_FILES_PER_SEND),
                ("live", LIVE_SENDS_PER_EVENT)):
            rows = groups[name]
            target[name] = summarize(rows, expected_each * EVENTS, observed) | {"byEvent": {
                event: summarize([row for row in rows if row["event"] == event], expected_each, observed)
                for event in ("A", "B")}}

    def observe(self, events):
        end = time.monotonic() + WINDOW_SECONDS
        while True:
            observed, groups = self.snapshot(events)
            unfinished = [row for rows in groups.values() for row in rows if row["ready"] is None
                and row["failed"] is None and (row["start"] is None
                    or (observed - row["start"]).total_seconds() < WINDOW_SECONDS)]
            if not unfinished or time.monotonic() >= end:
                return observed, groups
            time.sleep(POLL_SECONDS)

    def measure(self, events, live_attempts, size, report, snapshots):
        history_files_per_event = HISTORY_SENDS_PER_EVENT * HISTORY_FILES_PER_SEND
        with ThreadPoolExecutor(max_workers=4) as tasks:
            scans = [tasks.submit(self.recover, "history", event, 0, history_files_per_event, apply=True)
                for event in events]

            def history_started():
                snapshot = self.snapshot(events)
                snapshots.append(snapshot)
                observed, groups = snapshot
                return sum(overlaps([row], observed) for row in groups["history"])

            starting = time.monotonic()
            report["historyOutstandingBeforeLiveRelease"] = self.wait_for(history_started,
                "O backlog histórico não chegou a ter trabalho admitido e em aberto.")
            releasing = time.monotonic()
            notifications = [tasks.submit(self.publish_uploads, attempts, size) for attempts in live_attempts]
            for notification in notifications:
                notification.result()
            report["liveNotificationBurstSeconds"] = round(time.monotonic() - releasing, 3)
            batches = [scan.result() for scan in scans]
            report["historyScan"] = [{key: batch[key] for key in ("examined", "changed", "rejected", "deferred")}
                for batch in batches]
        with ThreadPoolExecutor(max_workers=6) as requests:
            report["liveReceipts"] = len(list(requests.map(self.wait_for_receipt, (attempt
                for attempts in live_attempts for attempt in attempts))))
        snapshots.append(self.observe(events))
        report["measurementSeconds"] = round(time.monotonic() - starting, 3)

    def test_history_under_live_load(self):
        size = len(SMALL.sample()[0])
        history_count = HISTORY_SENDS_PER_EVENT * HISTORY_FILES_PER_SEND * EVENTS
        report = {"profile": {"python": platform.python_version(), "target": "loopback", "events": EVENTS,
            "replicas": REPLICAS, "liveOnlyPhotoSlotsPerReplica": 1, "historyEligiblePhotoSlotsPerReplica": 1,
            "media": "JPEG 32×32", "bytesPerFile": size,
            "historySendsPerEvent": HISTORY_SENDS_PER_EVENT, "historyFilesPerSend": HISTORY_FILES_PER_SEND,
            "liveSendsPerEvent": LIVE_SENDS_PER_EVENT, "liveFilesPerSend": 1,
            "windowSeconds": WINDOW_SECONDS, "observationPollSeconds": POLL_SECONDS,
            "percentileMethod": "nearest-rank", "historyStart": "commit da admissão",
            "liveStart": "confirmedAt F08", "ready": "commit da promoção de image e thumbnail"}}
        snapshots = []
        try:
            self.configure_recovery()
            first, second = self.create_photo_event("Carga F10 sintética A"), self.create_photo_event("Carga F10 sintética B")
            events, codes = tuple(zip(first, second, strict=True))
            with ThreadPoolExecutor(max_workers=6) as requests:
                historical = list(requests.map(lambda code: self.stage(code, HISTORY_FILES_PER_SEND),
                    codes * HISTORY_SENDS_PER_EVENT))
                self.publish_uploads(historical, size)
                report["historyReceipts"] = len(list(requests.map(self.wait_for_receipt, historical)))
                self.wait_for(lambda: self.stack.app_sql(f"""
                    SELECT count(*) FROM scrapbook.outbox_messages WHERE type = '{PHOTO_FACT}' AND state = 'published';
                """) == str(history_count), "As confirmações históricas não foram publicadas antes de reativar o fluxo novo.")
                live_attempts = tuple(list(requests.map(lambda code: self.stage(code, 1), [code] * LIVE_SENDS_PER_EVENT))
                    for code in codes)
            self.history_before = datetime.fromisoformat(self.stack.app_sql("SELECT clock_timestamp();")).astimezone(timezone.utc)
            self.history_before = self.history_before.replace(microsecond=0) + timedelta(seconds=1)
            self.wait_for(lambda: datetime.now(timezone.utc) > self.history_before, "O corte histórico ainda não chegou.")
            snapshots.append(self.snapshot(events))
            self.assertEqual(history_count, len(snapshots[-1][1]["history"]))
            self.assertTrue(all(row["start"] is None for row in snapshots[-1][1]["history"]))
            self.assertEqual(self.queue, self.subscribe("fixture-f1001-photos"))
            self.measure(events, live_attempts, size, report, snapshots)
        finally:
            if snapshots:
                self.report(report, snapshots[-1])
            (self.output / "readiness.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for scan in report["historyScan"]:
            self.assertEqual({"examined": history_count // EVENTS, "changed": history_count // EVENTS,
                "rejected": 0, "deferred": 0}, scan)
        self.assertGreater(report["liveConfirmedWithAdmittedHistoryOutstanding"], 0,
            "Nenhum envio novo confirmou durante a drenagem do histórico.")
        self.assertGreater(report["liveReadyWithAdmittedHistoryOutstanding"], 0,
            "Nenhuma mídia nova ficou pronta durante a drenagem do histórico.")
        for name in ("history", "live"):
            self.assertEqual(0, report[name]["notConfirmed"])
            self.assertEqual(0, report[name]["notAdmitted"])
            self.assertEqual(0, report[name]["pendingBeforeWindow"])
        self.assertGreaterEqual(report["live"]["readyWithinWindowPercent"], 95)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Mede admissões históricas concorrentes com novas confirmações F10 em loopback.")
    parser.add_argument("--output", type=Path, required=True, help="Pasta nova para readiness.json.")
    output = parser.parse_args().output.resolve()
    os.umask(0o077)
    output.mkdir(mode=0o700, parents=True)
    MediaRecoveryLoadTests.output = output
    suite = unittest.TestSuite([MediaRecoveryLoadTests("test_history_under_live_load")])
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
