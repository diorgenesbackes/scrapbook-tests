from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from mixed_media_readiness import main, summarize


CONFIRMED = datetime(2026, 11, 28, tzinfo=timezone.utc)


def timestamp(seconds):
    return (CONFIRMED + timedelta(seconds=seconds)).isoformat()


def cohort():
    media = []
    for event in ('A', 'B'):
        for kind, count in (('photo', 45), ('audio', 20), ('video', 20)):
            media.extend({
                'id': f'{event}-{kind}-{index}',
                'event': event,
                'type': kind,
                'state': 'ready',
                'confirmedAt': timestamp(0),
                'readyCommitAt': timestamp(1),
            } for index in range(count))
    return {'timingSource': 'postgres-commit-timestamp', 'observedAt': timestamp(301), 'media': media}


class MixedMediaReadinessTests(unittest.TestCase):
    def test_deadline_is_inclusive_to_the_microsecond_and_uses_the_confirmation_instant(self):
        data = cohort()
        data['media'][0]['confirmedAt'] = '2026-11-27T21:00:00.500000-03:00'
        data['media'][0]['readyCommitAt'] = timestamp(300.5)
        data['media'][1]['readyCommitAt'] = timestamp(300.000001)

        result = summarize(data)

        self.assertEqual('passed', result['status'])
        self.assertEqual(300, result['windowSeconds'])
        self.assertEqual(169, result['total']['within300Seconds'])
        self.assertEqual(1, result['total']['readyLate'])
        self.assertEqual(90, result['byType']['photo']['confirmed'])
        self.assertEqual(89, result['byType']['photo']['within300Seconds'])
        self.assertEqual(84, result['byEvent']['A']['within300Seconds'])
        self.assertEqual(85, result['byEvent']['B']['within300Seconds'])

    def test_late_failed_and_pending_media_all_stay_in_the_denominator(self):
        data = cohort()
        for row in data['media'][:4]:
            row['readyCommitAt'] = timestamp(301)
        for row in data['media'][45:47]:
            row.update(state='failed', readyCommitAt=None)
        for row in data['media'][65:67]:
            row.update(state='pending', readyCommitAt=None)

        passing = summarize(data)
        total = passing['total']

        self.assertEqual('passed', passing['status'])
        self.assertEqual(95, passing['thresholdPercent'])
        self.assertEqual(170, total['confirmed'])
        self.assertEqual(162, total['within300Seconds'])
        self.assertEqual(4, total['readyLate'])
        self.assertEqual(2, total['failed'])
        self.assertEqual(2, total['pending'])
        self.assertAlmostEqual(100 * 162 / 170, total['readyPercent'], places=2)
        self.assertEqual(2, passing['byType']['audio']['failed'])
        self.assertEqual(2, passing['byType']['video']['pending'])
        self.assertEqual(8, passing['byEvent']['A']['confirmed'] - passing['byEvent']['A']['within300Seconds'])

        data['media'][67].update(state='pending', readyCommitAt=None)
        failing = summarize(data)

        self.assertEqual('failed', failing['status'])
        self.assertEqual(170, failing['total']['confirmed'])
        self.assertEqual(161, failing['total']['within300Seconds'])
        self.assertEqual(3, failing['total']['pending'])

    def test_percentiles_use_nearest_rank_of_ready_commits_in_milliseconds(self):
        data = cohort()
        for row in data['media']:
            row.update(state='failed', readyCommitAt=None)
        for index, seconds in enumerate((300, 0.005, 1.250, 301)):
            data['media'][index].update(state='ready', readyCommitAt=timestamp(seconds))

        result = summarize(data)

        self.assertEqual('failed', result['status'])
        self.assertEqual({'count': 4, 'p50': 1250, 'p95': 301000, 'p99': 301000, 'max': 301000},
                         result['total']['readyLatencyMs'])
        self.assertEqual({'count': 0, 'p50': None, 'p95': None, 'p99': None, 'max': None},
                         result['byType']['video']['readyLatencyMs'])

    def test_incomplete_window_prevents_a_verdict_even_when_that_media_is_ready(self):
        data = cohort()
        row = data['media'][-1]
        row['confirmedAt'] = timestamp(1.000001)
        row['readyCommitAt'] = timestamp(2)

        incomplete = summarize(data)

        self.assertEqual('inconclusive', incomplete['status'])
        self.assertEqual(1, incomplete['total']['incompleteWindow'])
        self.assertEqual(1, incomplete['byEvent']['B']['incompleteWindow'])

        row['confirmedAt'] = timestamp(1)
        complete = summarize(data)

        self.assertEqual('passed', complete['status'])
        self.assertEqual(0, complete['total']['incompleteWindow'])

    def test_profile_is_checked_per_event_and_media_type_even_with_all_170_media(self):
        data = cohort()
        data['media'][0]['event'] = 'B'
        data['media'][130]['event'] = 'A'

        result = summarize(data)

        self.assertEqual('inconclusive', result['status'])
        self.assertTrue(result['reasons'])
        self.assertEqual(170, result['total']['confirmed'])
        self.assertEqual(85, result['byEvent']['A']['confirmed'])
        self.assertEqual(85, result['byEvent']['B']['confirmed'])

    def test_unknown_timing_source_and_invalid_observation_instant_are_rejected(self):
        for field, value in (('timingSource', 'client-poll'), ('observedAt', '2026-11-28T00:05:01')):
            with self.subTest(field=field):
                data = cohort()
                data[field] = value

                with self.assertRaises(ValueError):
                    summarize(data)

    def test_malformed_media_rows_are_rejected(self):
        for field, value in (
            ('id', ''), ('id', 'A-photo-1'), ('id', 15), ('event', 'C'), ('type', 'document'),
            ('state', 'processing'), ('state', 'failed'), ('state', 'pending'), ('readyCommitAt', None),
            ('readyCommitAt', timestamp(-0.000001)), ('readyCommitAt', timestamp(301.000001)),
            ('confirmedAt', '2026-11-28T00:00:00'),
        ):
            with self.subTest(field=field, value=value):
                data = cohort()
                data['media'][0][field] = value

                with self.assertRaises(ValueError):
                    summarize(data)

    def test_cli_reports_invalid_input_without_exposing_export_contents(self):
        marker = 'asset-id-in-invalid-export'
        data = cohort()
        data['media'][0].update(id=marker, state=marker)

        exit_code, output = self.run_report(data)

        self.assertEqual(2, exit_code)
        self.assertEqual('inconclusive', json.loads(output)['status'])
        self.assertNotIn(marker, output)

    def test_cli_propagates_the_verdict_to_its_exit_status(self):
        for pending, status, expected_exit in ((8, 'passed', 0), (9, 'failed', 1), (0, 'inconclusive', 2)):
            with self.subTest(status=status):
                data = cohort()
                if status == 'inconclusive':
                    data['media'] = data['media'][:-1]
                for row in data['media'][:pending]:
                    row.update(state='pending', readyCommitAt=None)

                exit_code, output = self.run_report(data)

                self.assertEqual(expected_exit, exit_code)
                self.assertEqual(status, json.loads(output)['status'])

    @staticmethod
    def run_report(data):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory, 'export.json')
            output_path = Path(directory, 'report.json')
            input_path.write_text(json.dumps(data), encoding='utf-8')

            exit_code = main([str(input_path), '--output', str(output_path)])
            return exit_code, output_path.read_text(encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
