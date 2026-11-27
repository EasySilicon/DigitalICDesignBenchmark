"""Ordinary weekly quota evidence, without live accounts or CLI calls."""
import copy
import unittest

from benchmark.runner.adapters import claude_weekly_quota_rejection


class ClaudeWeeklyQuotaTest(unittest.TestCase):
    def rows(self):
        return [{'type': 'system', 'subtype': 'init', 'session_id': 'same-session'},
                {'type': 'rate_limit_event', 'session_id': 'same-session', 'uuid': 'event',
                 'rate_limit_info': {'status': 'rejected', 'rateLimitType': 'seven_day',
                  'resetsAt': 2000, 'overageStatus': 'rejected',
                  'unifiedWindows': {'seven_day': {'status': 'rejected', 'resetsAt': 2000},
                                    'five_hour': {'status': 'allowed_warning', 'resetsAt': 3000}}}}]

    def test_regular_weekly_rejection_uses_its_server_reset(self):
        rows = self.rows(); original = copy.deepcopy(rows)
        result = claude_weekly_quota_rejection(rows, 1000)
        self.assertEqual(result['quota_type'], 'seven_day')
        self.assertEqual(result['reason'], 'confirmed_account_weekly_quota')
        self.assertEqual(result['reset_epoch'], 2000)
        self.assertEqual(result['session_id'], 'same-session')
        self.assertEqual(rows, original)

    def test_both_rejected_windows_use_the_later_reset(self):
        rows = self.rows(); info = rows[-1]['rate_limit_info']
        info['rateLimitType'] = 'five_hour'
        info['unifiedWindows']['five_hour']['status'] = 'rejected'
        result = claude_weekly_quota_rejection(rows, 1000)
        self.assertEqual(result['reset_epoch'], 3000)
        self.assertEqual(result['blocked_windows'], {'seven_day': 2000, 'five_hour': 3000})

    def test_overage_denial_is_not_normal_quota_denial(self):
        rows = self.rows(); info = rows[-1]['rate_limit_info']
        info['status'] = 'allowed_warning'
        info['unifiedWindows']['seven_day']['status'] = 'allowed_warning'
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_latest_allowed_event_supersedes_old_rejection(self):
        rows = self.rows(); latest = copy.deepcopy(rows[-1])
        latest['rate_limit_info']['status'] = 'allowed'; rows.append(latest)
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_missing_nonfinite_past_and_boolean_reset_rejected(self):
        for value in [None, 0, 999, 1000, float('nan'), float('inf'), True]:
            rows = self.rows(); info = rows[-1]['rate_limit_info']
            info['resetsAt'] = value; info['unifiedWindows']['seven_day']['resetsAt'] = value
            with self.subTest(value=value):
                self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))
        rows = self.rows(); rows[-1]['rate_limit_info']['unifiedWindows']['five_hour'] = {'status': 'rejected'}
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_explicit_legacy_weekly_event_without_unified_windows(self):
        rows = self.rows(); del rows[-1]['rate_limit_info']['unifiedWindows']
        self.assertEqual(claude_weekly_quota_rejection(rows, 1000)['reset_epoch'], 2000)

    def test_model_specific_and_five_hour_only_events_are_not_relabelled(self):
        for kind in ['seven_day_overage_included', 'five_hour', 'unknown']:
            rows = self.rows(); info = rows[-1]['rate_limit_info']; info['rateLimitType'] = kind
            info['unifiedWindows'].pop('seven_day')
            with self.subTest(kind=kind):
                self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_stale_session_and_malformed_event_rejected(self):
        rows = self.rows(); rows[-1]['session_id'] = 'another-session'
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))
        rows = self.rows(); rows.append({'type': 'rate_limit_event', 'rate_limit_info': None})
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))


if __name__ == '__main__':
    unittest.main()
