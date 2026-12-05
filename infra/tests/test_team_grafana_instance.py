"""팀 상태 Grafana: Compose의 실제 병합 결과로 관리자 계정과 네트워크 격리를 확인한다."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose" / "team-grafana-google-legacy.yaml"


def render(volume):
    env = {**os.environ, "TEAM_GRAFANA_VOLUME": volume,
           "TEAM_BE_READ_PASSWORD": "test-fixture-only"}
    # CI와 로컬 모두 실제 OAuth 파일 대신 동일한 위치에 빈 시험 파일을 연결한다.
    source = COMPOSE.read_text()
    oauth_env = "/etc/ject/grafana-google.env"
    if source.count(oauth_env) != 1:
        raise AssertionError("팀 Google 환경 파일 경로를 확인하세요")
    with tempfile.TemporaryDirectory() as directory:
        fixture = Path(directory) / "google.env"
        fixture.touch()
        model = Path(directory) / "compose.yaml"
        model.write_text(source.replace(oauth_env, str(fixture)))
        return subprocess.run(["docker", "compose", "-f", str(model), "config",
                               "--format", "json"], env=env, capture_output=True, text=True)


class TeamGrafanaInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = render("ject-team-status-orgs-fixture")
        if r.returncode:
            raise RuntimeError(r.stderr)
        cls.config = json.loads(r.stdout)
        cls.grafana = cls.config["services"]["team-grafana"]
        cls.proxy = cls.config["services"]["team-be-read"]
        cls.relay = cls.config["services"]["team-query-proxy"]

    def test_missing_preprovisioned_volume_fails_closed(self):
        self.assertNotEqual(render("").returncode, 0)

    def test_no_local_or_anonymous_login_or_admin_bootstrap(self):
        cfg = self.grafana["environment"]
        for key in ["AUTH_ANONYMOUS_ENABLED", "AUTH_BASIC_ENABLED", "AUTH_PROXY_ENABLED",
                    "USERS_ALLOW_SIGN_UP", "USERS_ALLOW_ORG_CREATE",
                    "SNAPSHOTS_ENABLED", "SNAPSHOTS_EXTERNAL_ENABLED", "PUBLIC_DASHBOARDS_ENABLED"]:
            self.assertEqual(cfg["GF_" + key], "false", key)
        for key in ["SECURITY_DISABLE_INITIAL_ADMIN_CREATION", "AUTH_DISABLE_LOGIN_FORM",
                    "AUTH_DISABLE_LOGIN", "SECURITY_COOKIE_SECURE"]:
            self.assertEqual(cfg["GF_" + key], "true", key)

    def test_only_preprovisioned_users_and_memberships_are_used(self):
        cfg = self.grafana["environment"]
        self.assertEqual(cfg["GF_AUTH_GOOGLE_ALLOW_SIGN_UP"], "false")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_SKIP_ORG_ROLE_SYNC"], "true")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_ALLOW_ASSIGN_GRAFANA_ADMIN"], "false")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_VALIDATE_ID_TOKEN"], "true")
        self.assertEqual(cfg["GF_AUTH_OAUTH_ALLOW_INSECURE_EMAIL_LOOKUP"], "true")
        self.assertEqual(cfg["GF_SERVER_ROOT_URL"], "https://grafana.billit.kr/")
        self.assertTrue(self.config["volumes"]["team-data"]["external"])
        self.assertEqual(self.config["volumes"]["team-data"]["name"], "ject-team-status-orgs-fixture")

    def test_db_and_networks_are_isolated(self):
        self.assertEqual(set(self.grafana["networks"]), {"ject-dev-net", "status"})
        self.assertEqual(set(self.proxy["networks"]), {"ject-obs-net", "status"})
        self.assertTrue(self.config["networks"]["status"]["internal"])
        self.assertEqual(set(self.relay["networks"]), {"status"})
        self.assertNotIn("extra_hosts", self.grafana)
        self.assertIn("/prom/api/v1/label/host/values", self.relay["healthcheck"]["test"][-1])
        socket_mount = next(v for v in self.relay["volumes"] if v["target"] == "/run/team-query")
        self.assertEqual(socket_mount["source"], "/run/ject-team-query-gate/proxy")
        self.assertTrue(socket_mount["read_only"])
        for s in (self.grafana, self.proxy, self.relay):
            self.assertNotIn("ports", s)
        volumes = {v["target"]: v for v in self.grafana["volumes"]}
        self.assertEqual(volumes["/var/lib/grafana"]["source"], "team-data")
        for kind in ("dashboards", "datasources"):
            self.assertTrue(volumes["/etc/grafana/provisioning/" + kind]["read_only"])
        self.assertTrue(volumes["/var/lib/grafana/team-status-dashboards"]["read_only"])
        self.assertNotIn("/srv/ject/observability/grafana", str(volumes))
        self.assertIn("/srv/ject/secrets/team-grafana-signing-key",
                      str(self.config["secrets"]["signing-key"]))

    def test_separate_datasource_endpoints_for_team_and_be(self):
        root = ROOT / "observability/team-grafana"
        ds = json.loads((root / "provisioning/datasources/teams.yaml").read_text())["datasources"]
        for item in ds:
            if item["orgId"] == 1:
                self.assertTrue(item["url"].startswith("http://team-query-proxy:9191/"))
                self.assertNotIn("secureJsonData", item)
            else:
                self.assertEqual(item["orgId"], 2)
                self.assertTrue(item["url"].startswith("http://team-be-read:9192/"))
                self.assertEqual(item["secureJsonData"]["basicAuthPassword"], "$TEAM_BE_READ_PASSWORD")
        self.assertEqual(len(ds), 4)


if __name__ == "__main__":
    unittest.main()
