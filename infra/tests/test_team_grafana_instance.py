"""팀 상태 Grafana: Compose의 실제 병합 결과로 관리자 계정과 네트워크 격리를 확인한다."""
import json
import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose" / "team-grafana.yaml"


def render(email):
    env = {**os.environ, "TEAM_GRAFANA_EMAIL": email}
    return subprocess.run(["docker", "compose", "-f", str(COMPOSE), "config",
                           "--no-env-resolution", "--format", "json"],
                          env=env, capture_output=True, text=True, check=False)


class TeamGrafanaInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = render("team@example.invalid")
        if r.returncode:
            raise RuntimeError(r.stderr)
        cls.config = json.loads(r.stdout)
        cls.grafana = cls.config["services"]["team-grafana"]
        cls.proxy = cls.config["services"]["team-status-proxy"]

    def test_empty_allowlist_fails_closed(self):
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

    def test_google_only_exact_verified_email_gets_viewer(self):
        cfg = self.grafana["environment"]
        self.assertEqual(cfg["GF_AUTH_GOOGLE_ROLE_ATTRIBUTE_PATH"],
                         "email_verified == `true` && email == 'team@example.invalid' && 'Viewer'")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_ROLE_ATTRIBUTE_STRICT"], "true")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_SKIP_ORG_ROLE_SYNC"], "false")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_ALLOW_ASSIGN_GRAFANA_ADMIN"], "false")
        self.assertEqual(cfg["GF_AUTH_GOOGLE_VALIDATE_ID_TOKEN"], "true")
        self.assertEqual(cfg["GF_AUTH_OAUTH_ALLOW_INSECURE_EMAIL_LOOKUP"], "false")
        self.assertEqual(cfg["GF_SERVER_ROOT_URL"], "https://grafana.billit.kr/")

    def test_db_and_networks_are_isolated(self):
        self.assertEqual(set(self.grafana["networks"]), {"ject-dev-net", "status"})
        self.assertEqual(set(self.proxy["networks"]), {"ject-obs-net", "status"})
        self.assertTrue(self.config["networks"]["status"]["internal"])
        for s in (self.grafana, self.proxy):
            self.assertNotIn("ports", s)
        volumes = {v["target"]: v for v in self.grafana["volumes"]}
        self.assertEqual(volumes["/var/lib/grafana"]["source"], "team-data")
        for kind in ("dashboards", "datasources"):
            self.assertTrue(volumes["/etc/grafana/provisioning/" + kind]["read_only"])
        self.assertTrue(volumes["/var/lib/grafana/team-status-dashboards"]["read_only"])
        self.assertNotIn("/srv/ject/observability/grafana", str(volumes))
        self.assertIn("/srv/ject/secrets/team-grafana-signing-key",
                      str(self.config["secrets"]["signing-key"]))

    def test_only_the_fixed_status_datasource_is_provisioned(self):
        root = ROOT / "observability/team-grafana"
        locations = list((root / "provisioning" / "datasources").glob("*"))
        self.assertEqual(len(locations), 1)
        ds = json.loads(locations[0].read_text())["datasources"]
        self.assertEqual([(s["url"], s["orgId"], s["type"]) for s in ds],
                         [("http://team-status-proxy:9191", 1, "prometheus")])


if __name__ == "__main__":
    unittest.main()
