from datetime import datetime, timedelta, timezone
import unittest

from media_recovery_load import overlaps, summarize


START = datetime(2026, 11, 28, tzinfo=timezone.utc)


def after(seconds):
    return START + timedelta(seconds=seconds)


def row(start=START, ready=None, failed=None):
    return {"start": start, "ready": ready, "failed": failed}


class MediaRecoveryLoadMetricsTests(unittest.TestCase):
    def test_empty_cohort(self):
        result = summarize([], 3, START)
        self.assertEqual(3, result["notConfirmed"])
        self.assertIsNone(result["readyWithinWindowPercent"])
        self.assertEqual({"n": 0, "p50": None, "p95": None, "p99": None, "max": None}, result["readyLatencySeconds"])

    def test_readiness_boundary_and_nearest_rank(self):
        result = summarize([row(ready=after(301)), row(ready=after(300)), row(ready=after(1))], 3, after(310))
        self.assertEqual(2, result["readyWithinWindow"])
        self.assertEqual(1, result["readyAfterWindow"])
        self.assertAlmostEqual(100 * 2 / 3, result["readyWithinWindowPercent"])
        self.assertEqual({"n": 3, "p50": 300, "p95": 301, "p99": 301, "max": 301}, result["readyLatencySeconds"])

    def test_missing_failed_and_pending_count_outside_the_numerator(self):
        result = summarize([row(start=None), row(failed=after(50)), row(), row(start=after(1)), row(ready=after(8))],
            6, after(300))
        self.assertEqual(1, result["notConfirmed"])
        self.assertEqual(1, result["notAdmitted"])
        self.assertEqual(1, result["failed"])
        self.assertEqual(1, result["pendingAtWindow"])
        self.assertEqual(1, result["pendingBeforeWindow"])
        self.assertEqual(20, result["readyWithinWindowPercent"])

    def test_reversed_timestamps_fail(self):
        with self.assertRaisesRegex(ValueError, "Prontidão anterior"):
            summarize([row(ready=after(-1))], 1, START)

    def test_overlap_uses_admission_and_terminal_commit_boundaries(self):
        self.assertFalse(overlaps([row(start=None)], START))
        self.assertFalse(overlaps([row(start=after(1))], START))
        self.assertFalse(overlaps([row()], None))
        self.assertFalse(overlaps([row(ready=after(10))], after(10)))
        self.assertFalse(overlaps([row(failed=after(10))], after(10)))
        self.assertTrue(overlaps([row(ready=after(10))], START))
        self.assertTrue(overlaps([row(failed=after(10))], START))
        self.assertTrue(overlaps([row()], after(10)))


if __name__ == "__main__":
    unittest.main()
