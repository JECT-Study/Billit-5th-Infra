"""팀 전용 상태 화면이 운영 관측 데이터나 오래된 성공을 보여주지 않는지 검사한다.

--fixture는 같은 프록시 쿼리를 promtool test rules 입력으로 출력한다.
"""
import json
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1] / "observability/team-grafana"
CONF = (ROOT / "status-proxy.conf").read_text()
QUERY = unquote(re.search(r"proxy_pass http://\$up/api/v1/query\?query=([^;]+);", CONF)[1])


def config(name):
    return json.loads((ROOT / name).read_text())


def rule_fixture():
    specs = [
        ("dev", "dev", "one", "dev", "1 1 1 1 1 1 1 1"),
        ("dev", "dev", "two", "dev", "1 1 1 1 1 1 1 0"),
        ("dev-fe", "dev-fe", "web", "dev", "1 1 _ _ _ _ _ _"),
        ("prod", "prod", "edge", "dev", "1 1 1 1 1 1 1 1"),
        ("release", "release", "other", "dev", "1 1 1 1 1 1 1 1"),
        ("prod", "prod", "wrong-host", "other", "0 0 0 0 0 0 0 0"),
        ("dev", "prod", "wrong-job", "dev", "0 0 0 0 0 0 0 0"),
    ]

    def case(inputs, when, expected):
        return {
            "interval": "30s",
            "input_series": [
                {"series": (f'probe_success{{target="{t}",job="integrations/blackbox/{j}",'
                            f'instance="{i}",host="{h}",internal="hidden"}}'), "values": samples}
                for t, j, i, h, samples in inputs
            ],
            "promql_expr_test": [{"expr": QUERY, "eval_time": when, "exp_samples": [
                {"labels": f'{{target="{key}"}}', "value": val} for key, val in expected.items()
            ]}],
        }

    return {"rule_files": [], "evaluation_interval": "30s", "tests": [
        case(specs, "3m30s", {"dev": 0, "dev-fe": -1, "prod": 1}),  # 180초는 만료
        case(specs, "3m", {"dev": 1, "dev-fe": 1, "prod": 1}),
        case([], "1m", {"dev": -1, "dev-fe": -1, "prod": -1}),
    ]}


class TeamStatusContract(unittest.TestCase):
    def test_only_static_instant_query_reaches_upstream(self):
        self.assertEqual(re.findall(r"^\s*location (.+?) \{", CONF, re.M),
                         ["= /api/v1/query", "@status_error", "/"])
        self.assertEqual(CONF.count("proxy_pass "), 1)
        self.assertIn('location / { return 404; }', CONF)
        self.assertIn('if ($request_method != GET) { return 405; }', CONF)
        self.assertIn("proxy_method GET;", CONF)
        self.assertIn("proxy_pass_request_headers off;", CONF)
        self.assertIn("proxy_pass_request_body off;", CONF)
        self.assertIn('proxy_set_header Content-Length "";', CONF)
        self.assertNotRegex(CONF, r"\$(?:args|arg_|query_string|request_uri|http_|uri\b|request_body)")

    def test_dashboard_uses_only_the_fixed_query_datasource(self):
        ds, = config("provisioning/datasources/status.yaml")["datasources"]
        provider, = config("provisioning/dashboards/status.yaml")["providers"]
        panel, = config("dashboards/status.json")["panels"]
        target, = panel["targets"]
        self.assertEqual(ds["orgId"], provider["orgId"])
        self.assertEqual(ds["url"], "http://team-status-proxy:9191")
        self.assertEqual(ds["jsonData"]["httpMethod"], "GET")
        self.assertEqual(provider["options"]["path"], "/var/lib/grafana/team-status-dashboards")
        self.assertEqual(ds["uid"], panel["datasource"]["uid"])
        self.assertEqual(ds["uid"], target["datasource"]["uid"])
        self.assertTrue(target["instant"])
        self.assertFalse(target["range"])
        self.assertEqual(panel["type"], "stat")
        fields = panel["fieldConfig"]["defaults"]
        self.assertEqual(fields["noValue"], "수집 없음")
        mappings = fields["mappings"][0]["options"]
        self.assertEqual({key for key, value in mappings.items() if value["color"] == "green"}, {"1"})


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"]:
        print(json.dumps(rule_fixture()))
    else:
        unittest.main()
