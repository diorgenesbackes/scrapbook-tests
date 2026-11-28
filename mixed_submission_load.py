import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import time
import unittest
from urllib.parse import quote_plus

from audio_media_processing_stack import AudioMediaProcessingStackTests
from docker_stack import ROOT
from mixed_media_readiness import WINDOW_SECONDS, summarize
from photo_stack import photo_fixture
from photo_submission_stack import FIRST_FACT, PHOTO_FACT, PhotoSubmissionStackTests, utc_timestamp
from submission_stack import NOTICE
from video_media_processing_stack import VideoCase, reference_video


class MixedSubmissionLoadTests(PhotoSubmissionStackTests):
    output: Path

    def start_identity(self, suffix, origin, account, authorization):
        pass

    def collect_receipts(self, stopping):
        published = set()
        while not stopping.is_set():
            versions = self.aws(("s3api", "list-object-versions"), "--bucket", self.storage["bucket"],
                "--prefix", "submissions/temporary/").get("Versions", [])
            records = [item for item in versions if (item["Key"], item["VersionId"]) not in published]
            for offset in range(0, len(records), 10):
                batch = records[offset:offset + 10]
                self.publish_receipts(batch)
                published.update((item["Key"], item["VersionId"]) for item in batch)
            stopping.wait(0.4)
        return len(published)

    def publish_receipts(self, batch, *, observed_at=None):
        envelope = {"Records": [{
            "eventVersion": "2.1",
            "eventSource": "aws:s3",
            "eventTime": observed_at or utc_timestamp(datetime.fromisoformat(item["LastModified"])),
            "eventName": "ObjectCreated:Put",
            "s3": {
                "bucket": {"name": self.storage["bucket"]},
                "object": {"key": quote_plus(item["Key"]), "versionId": item["VersionId"], "size": item["Size"]},
            },
        } for item in batch]}
        self.aws(("sqs", "send-message"), "--queue-url", self.storage["queueUrl"],
            "--message-body", json.dumps(envelope))

    def run_k6(self, environment):
        service_ids = self.stack.compose_command("ps", "-q", "service", "postgres").stdout.splitlines()
        self.assertEqual(2, len(service_ids))
        containers = [*service_ids, self.storage["container"]]
        if hasattr(self, "provider_container"):
            containers.append(self.provider_container)
        with (self.output / "resources.jsonl").open("w", encoding="utf-8") as resources:
            monitor = subprocess.Popen(["docker", "stats", "--format", "{{json .}}", *containers],
                env=self.stack.environment, stdout=resources)
            try:
                return run_k6(self.output, environment)
            finally:
                monitor.terminate()
                monitor.wait(timeout=10)

    def record_database(self):
        records = self.stack.app_sql("""
            SELECT record.records_events_id, record.format, record.state, count(*)
            FROM scrapbook.records AS record
            GROUP BY record.records_events_id, record.format, record.state
            ORDER BY record.records_events_id, record.format, record.state;
        """)
        facts = self.stack.app_sql(f"""
            SELECT type, count(*) FROM scrapbook.outbox_messages
            WHERE type IN ('{FIRST_FACT}', '{PHOTO_FACT}') GROUP BY type ORDER BY type;
        """)
        (self.output / "database.json").write_text(json.dumps({
            "records": [line.split("|") for line in records.splitlines()],
            "facts": [line.split("|") for line in facts.splitlines()],
        }), encoding="utf-8")
        return records, facts

    def run_local_load(self, first, second):
        representative = self.stack.env_file.parent / "photo-mixed.png"
        photo_fixture(representative)
        environment = load_environment(self.origin, self.storage["endpoint"], first, second, NOTICE, representative)
        stop = Event()
        with ThreadPoolExecutor(max_workers=1) as observer:
            receipts = observer.submit(self.collect_receipts, stop)
            try:
                status = self.run_k6(environment)
            finally:
                stop.set()
        receipt_count = receipts.result()
        write_json(self.output / "receipts.json", {"syntheticEvents": receipt_count})
        return status, receipt_count, record_journeys(self.output)

    def check_local_load(self, events, result):
        status, receipt_count, _ = result
        records, facts = self.record_database()
        self.assertEqual(0, status, "Consulte as evidências de status, checks e latência da rodada.")
        self.assertEqual(170, receipt_count)
        self.assertEqual("\n".join(f"{event}|{kind}|confirmed|{amount}"
            for event in events for kind, amount in (("audio", 20), ("photo", 35), ("text", 25), ("video", 20))),
            records)
        self.assertEqual(f"{FIRST_FACT}|2\n{PHOTO_FACT}|170", facts)

    def test_mixed_submission_load(self):
        self.configure_photos(enable_video=True, enable_audio=True)
        self.prepare()
        self.set_photo_clock()
        id_a, first = self.create_photo_event("Carga F08 sintética A")
        id_b, second = self.create_photo_event("Carga F08 sintética B")
        self.seed_notice(NOTICE, "2020-01-01T00:00:00Z")
        result = self.run_local_load(first, second)
        self.check_local_load((id_a, id_b), result)
        self.assertEqual(200, result[2])


class MixedMediaReadinessLoadTests(MixedSubmissionLoadTests, AudioMediaProcessingStackTests):
    def publish_receipts(self, batch):
        # Moto reports LastModified in whole seconds. Observe the confirmed PUT with the database clock.
        observed_at = datetime.fromisoformat(self.stack.app_sql("SELECT clock_timestamp();")).astimezone(timezone.utc)
        super().publish_receipts(batch, observed_at=observed_at.isoformat(timespec="microseconds").replace("+00:00", "Z"))

    def configure_clock(self):
        workspace = self.stack.env_file.parent
        self.clock_file = workspace / "provider-clock"
        override = workspace / "mixed-readiness.compose.json"
        write_json(override, {"services": {"postgres": {
            "command": ["postgres", "-c", "track_commit_timestamp=on"],
        }}})
        self.stack.compose.extend(("--file", str(override)))

    def configure_video_reference(self):
        self.video_references = self.stack.env_file.parent / "mixed-video-reference"
        self.video_references.mkdir()
        case = VideoCase("referência mista", ROOT / "media/fixtures/short.mp4", 640, 360, "24", 0)
        target = self.video_references / "short.mp4"
        reference_video(case, target)
        write_json(self.video_references / "catalog.json", [{
            "file": target.name, "width": case.width, "height": case.height, "rate": case.rate,
            "rotation": case.rotation, "channels": case.channels,
        }])

    def database_clock(self):
        before = time.monotonic()
        instant = float(self.stack.app_sql("SELECT extract(epoch FROM clock_timestamp());"))
        after = time.monotonic()
        return instant - after, instant - before

    def readiness_snapshot(self, event_a, event_b):
        query = (ROOT / "load" / "mixed-media-readiness.sql").read_text(encoding="utf-8")
        command = self.stack.compose_command(
            "exec", "-T", "-e", "PGPASSWORD", "postgres", "psql", "-qAtX",
            "-v", "ON_ERROR_STOP=1", "-v", f"event_a={event_a}", "-v", f"event_b={event_b}",
            "-h", "postgres", "-U", "scrapbook_app", "-d", "scrapbook",
            env={"PGPASSWORD": self.stack.password}, stdin=query,
        )
        return json.loads(command.stdout)

    def test_mixed_media_readiness(self):
        self.configure_video_reference()
        self.configure_audio_processing(enable_video=True)
        id_a, first = self.create_photo_event("Carga F10 sintética A")
        id_b, second = self.create_photo_event("Carga F10 sintética B")
        self.assertEqual("on", self.stack.app_sql("SHOW track_commit_timestamp;"))
        clock = [self.database_clock()]
        with ThreadPoolExecutor(max_workers=1) as executor:
            traffic = executor.submit(self.run_local_load, first, second)
            while not traffic.done():
                time.sleep(2)
                clock.append(self.database_clock())
            observation_ends = time.monotonic() + WINDOW_SECONDS
            while time.monotonic() < observation_ends:
                time.sleep(min(2, max(0, observation_ends - time.monotonic())))
                clock.append(self.database_clock())
        snapshot = self.readiness_snapshot(id_a, id_b)
        clock.append(self.database_clock())
        gap = max(lower for lower, _ in clock) - min(upper for _, upper in clock)
        clock_invalid = gap > 0.5
        write_json(self.output / "clock.json", {
            "samples": len(clock), "offsetGapMs": max(0, gap * 1000), "limitMs": 500,
        })
        if clock_invalid:
            snapshot["timingSource"] = None
        write_json(self.output / "readiness.private.json", snapshot)
        try:
            report = summarize(snapshot)
        except ValueError as error:
            report = {
                "status": "inconclusive",
                "reasons": ["clock_discontinuity" if clock_invalid else "invalid_evidence"],
                "detail": str(error),
            }
        write_json(self.output / "readiness.json", report)
        self.check_local_load((id_a, id_b), traffic.result())
        self.assertEqual("passed", report["status"], "Consulte readiness.json para o resultado da F10.")


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_environment(origin, storage, first, second, notice, photo):
    return {
        "PATH": os.environ["PATH"],
        "SCRAPBOOK_LOAD_ORIGIN": origin,
        "SCRAPBOOK_LOAD_STORAGE_ORIGIN": storage,
        "SCRAPBOOK_LOAD_PUBLIC_CODE_A": first,
        "SCRAPBOOK_LOAD_PUBLIC_CODE_B": second,
        "SCRAPBOOK_LOAD_NOTICE_CODE": notice,
        "SCRAPBOOK_LOAD_PHOTO": str(photo),
    }


def run_k6(output, environment):
    summary = output / "summary.json"
    samples = output / "samples.jsonl"
    with tempfile.TemporaryDirectory(prefix="scrapbook-mixed-k6-") as temporary:
        config = Path(temporary) / "k6.json"
        write_json(config, {})
        with (output / "k6.log").open("w", encoding="utf-8") as log:
            try:
                return subprocess.run(["k6", "run", "--quiet", "--log-output", "none", "--no-usage-report",
                    "--include-system-env-vars", "--config", str(config), "--summary-export", str(summary),
                    "--out", f"json={samples}", str(ROOT / "load" / "mixed-submission.js")],
                    env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=150).returncode
            finally:
                if summary.exists():
                    data = json.loads(summary.read_text(encoding="utf-8"))
                    data.pop("setup_data", None)
                    write_json(summary, data)


def record_journeys(output):
    points = []
    path = output / "samples.jsonl"
    if not path.exists():
        return 0
    with path.open(encoding="utf-8") as source:
        for row in map(json.loads, source):
            if row["type"] == "Point" and row["metric"] in ("mixed_started", "mixed_completed", "mixed_confirmed"):
                points.append((row["data"]["time"], row["metric"], row["data"]["tags"]))
    in_flight, peak = 0, 0
    totals = Counter()
    for _, metric, tags in sorted(points, key=lambda point: point[0]):
        totals[(metric, tags["synthetic_event"], tags["format"])] += 1
        if metric == "mixed_started":
            in_flight += 1
            peak = max(peak, in_flight)
        elif metric == "mixed_completed":
            in_flight -= 1
    journeys = [
        {"metric": key[0], "event": key[1], "format": key[2], "total": count}
        for key, count in sorted(totals.items())
    ]
    write_json(output / "journeys.json", {"peakLogicalAttemptsInFlight": peak, "journeys": journeys})
    return peak


def run_deployed(target, storage, output):
    with tempfile.TemporaryDirectory(prefix="scrapbook-mixed-fixture-") as temporary:
        representative = Path(temporary) / "photo-mixed.png"
        photo_fixture(representative)
        environment = load_environment(target, storage, os.environ.get("SCRAPBOOK_LOAD_PUBLIC_CODE_A", ""),
            os.environ.get("SCRAPBOOK_LOAD_PUBLIC_CODE_B", ""), os.environ.get("SCRAPBOOK_LOAD_NOTICE_CODE", ""),
            representative)
        status = run_k6(output, environment | {"SCRAPBOOK_LOAD_MODE": "deployed"})
        record_journeys(output)
        return status


def main():
    parser = argparse.ArgumentParser(description="Mede 200 envios mistos em dois eventos sintéticos.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--readiness", action="store_true", help="Mede a prontidão da F10 no laboratório descartável.")
    mode.add_argument("--target", help="Origem HTTPS explícita do ambiente autorizado.")
    parser.add_argument("--storage-origin", help="Origem HTTPS exata dos PUTs autorizados para --target.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (args.target is None) != (args.storage_origin is None):
        parser.error("--target e --storage-origin são necessários juntos.")
    output = args.output.resolve()
    os.umask(0o077)
    output.mkdir(mode=0o700, parents=True)
    if args.target is not None:
        return run_deployed(args.target, args.storage_origin, output)
    test = MixedMediaReadinessLoadTests("test_mixed_media_readiness") if args.readiness else \
        MixedSubmissionLoadTests("test_mixed_submission_load")
    test.output = output
    suite = unittest.TestSuite([test])
    return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
