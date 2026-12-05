import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'observability/grafana'))
spec = importlib.util.spec_from_file_location('team_grafana_alerts', ROOT / 'observability/grafana/team-grafana-alerts.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
RULE = module.provisioning()['groups'][0]['rules'][0]
EXPR = RULE['data'][0]['model']['expr']


def fixture():
    series = 'probe_success{host="dev",job="integrations/blackbox/team-grafana",target="team-grafana"}'
    cases = [('healthy', [{'series': series, 'values': '1x6'}], 1),
             ('failed', [{'series': series, 'values': '0x6'}], 0),
             ('missing', [], 0),
             ('stale', [{'series': series, 'values': '1 _ _ _ _'}], 0),
             ('other_target', [{'series': series.replace('team-grafana', 'dev'), 'values': '1x6'}], 0)]
    return {'evaluation_interval': '1m', 'tests': [
        {'name': name, 'interval': '1m', 'input_series': items,
         'promql_expr_test': [{'expr': EXPR, 'eval_time': '4m',
                              'exp_samples': [{'labels': '{target="team-grafana"}', 'value': value}]}]}
        for name, items, value in cases]}


class TeamGrafanaProbeTests(unittest.TestCase):
    def test_probe_accepts_only_anonymous_https_401(self):
        value = (ROOT / 'observability/alloy/team-grafana.alloy.example').read_text()
        for expected in ('https://grafana.billit.kr/api/user', 'method: GET', 'valid_status_codes: [401]',
                         'fail_if_not_ssl: true', 'no_follow_redirects: true'):
            self.assertIn(expected, value)
        for forbidden in ('insecure_skip_verify', 'authorization', 'headers:', 'basic_auth'):
            self.assertNotIn(forbidden, value)

    def test_anonymous_check_alert_threshold(self):
        self.assertEqual(RULE['for'], '3m')
        self.assertEqual(RULE['data'][1]['model']['conditions'][0]['evaluator'], {'type': 'lt', 'params': [1]})
        self.assertEqual(len(fixture()['tests']), 5)
        self.assertIn('timestamp', EXPR)


if __name__ == '__main__':
    if '--promtool-fixture' in sys.argv:
        print(json.dumps(fixture()))
    else:
        unittest.main()
