"""생성된 대시보드가 원본 패널을 잃거나 팀 조직에 원본 로그 소스를 제공하지 않는지 검사."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "observability/team-grafana"
MODULE = runpy.run_path(str(ROOT / "render-dashboards.py"))
SOURCE = MODULE["SOURCE"]


def read(path):
    return json.loads(path.read_text())


def sources(obj):
    if isinstance(obj, list):
        for child in obj:
            yield from sources(child)
    if isinstance(obj, dict):
        if obj.get("type") in ("prometheus", "loki") and "uid" in obj:
            yield obj["uid"]
        for child in obj.values():
            yield from sources(child)


class TeamStatusContract(unittest.TestCase):
    def test_organization_dashboard_set_and_source_panels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            MODULE["render"](root)
            for org, names, count in [
                ("team", {"overview", "app"}, 56),
                ("be", {"overview", "app", "logs", "issues", "health"}, 98),
            ]:
                actual = {f.stem.removeprefix("ject-"): read(f) for f in (root / org).glob("*.json")}
                self.assertEqual(set(actual), names)
                self.assertEqual(sum(p["type"] != "row" for doc in actual.values() for p in doc["panels"]), count)
                for name, doc in actual.items():
                    orig = read(SOURCE / f"ject-{name}.json")
                    self.assertEqual(doc["uid"], orig["uid"])
                    self.assertEqual(doc["title"], orig["title"])
                    self.assertTrue(all(link["type"] == "dashboards" for link in doc["links"]))
                    self.assertEqual([p["id"] for p in doc["panels"]], [p["id"] for p in orig["panels"]])
                    for panel, old in zip(doc["panels"], orig["panels"]):
                        self.assertEqual(panel["title"], old["title"])
                        self.assertEqual(panel["gridPos"], old["gridPos"])
                        if old["type"] == "alertlist":
                            self.assertEqual(panel["type"], "stat")
                            self.assertIn("grafana_alerting_alerts", panel["targets"][0]["expr"])
                            self.assertIn("timestamp(", panel["targets"][0]["expr"])
                            self.assertEqual(panel["fieldConfig"]["defaults"]["noValue"], "수집 없음")
                        else:
                            self.assertEqual(panel["type"], old["type"])
                            self.assertEqual([t.get("expr") for t in panel.get("targets", [])],
                                             [t.get("expr") for t in old.get("targets", [])])
                    self.assertTrue(set(sources(doc)) <= ({"prom", "loki"} if org == "team" else {"be-prom", "be-loki"}))

    def test_output_must_not_mix_with_old_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "old.json").touch()
            with self.assertRaises(ValueError):
                MODULE["render"](root)
            self.assertEqual(list(root.iterdir()), [root / "old.json"])

    def test_org_sources_and_providers(self):
        cfg = ROOT / "provisioning"
        ds = read(cfg / "datasources/teams.yaml")["datasources"]
        self.assertEqual({(s["orgId"], s["uid"], s["url"]) for s in ds}, {
            (1, "prom", "http://team-query-proxy:9191/prom"), (1, "loki", "http://team-query-proxy:9191/loki"),
            (2, "be-prom", "http://team-be-read:9192/prom"), (2, "be-loki", "http://team-be-read:9192/loki"),
        })
        for s in ds:
            self.assertFalse(s["editable"])
            if s["orgId"] == 2:
                self.assertTrue(s["basicAuth"])
                self.assertEqual(s["secureJsonData"], {"basicAuthPassword": "$TEAM_BE_READ_PASSWORD"})
            else:
                self.assertNotIn("secureJsonData", s)
        providers = read(cfg / "dashboards/teams.yaml")["providers"]
        self.assertEqual({(p["orgId"], p["options"]["path"]) for p in providers}, {
            (1, "/var/lib/grafana/team-status-dashboards/team"),
            (2, "/var/lib/grafana/team-status-dashboards/be"),
        })


if __name__ == "__main__":
    unittest.main()
