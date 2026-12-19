#!/usr/bin/env python3
"""기존 대시보드를 조직별로 배포할 빈 디렉터리에 렌더한다.

python3 infra/observability/team-grafana/render-dashboards.py /tmp/billit-dashboards
"""
import argparse
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "grafana/dashboards"
ORG_DASHBOARDS = {"team": ("overview", "app"), "be": ("overview", "app", "logs", "issues", "health")}

# 팀 인스턴스 자체의 경보 목록이 아니라, 원본 Grafana가 평가한 상태 수를 보여준다.
# 표본이 오래됐으면 0(정상)으로 바꾸지 않는다. 규칙 제목·메시지·내부 라벨도 보내지 않는다.
ALERT_METRIC = 'grafana_alerting_alerts{state=~"alerting|pending|error|recovering"}'
ALERT_EXPR = f"sum by (state) ({ALERT_METRIC} and (time() - timestamp({ALERT_METRIC}) < 180))"


def be_sources(obj):
    if isinstance(obj, dict):
        if obj.get("type") in ("prometheus", "loki") and obj.get("uid") in ("prom", "loki"):
            obj["uid"] = "be-" + obj["uid"]
        for value in obj.values():
            be_sources(value)
    elif isinstance(obj, list):
        for value in obj:
            be_sources(value)


def dashboard(name, org):
    doc = json.loads((SOURCE / f"ject-{name}.json").read_text())
    # 이 도메인은 Tempo를 제공하지 않는다. 원본 관리자 화면에는 링크를 그대로 둔다.
    doc["links"] = [link for link in doc["links"] if link["type"] == "dashboards"]
    if name == "overview":
        panel, = [p for p in doc["panels"] if p["type"] == "alertlist"]
        ds = {"type": "prometheus", "uid": "prom"}
        panel.update({
            "type": "stat",
            "description": "원본 Grafana에서 발생·대기·오류·회복 중인 경보 수입니다. 3분 안에 수집된 값만 표시합니다. 데이터 없음은 경보 0건을 뜻하지 않습니다.",
            "datasource": ds,
            "targets": [{"refId": "A", "datasource": ds.copy(), "expr": ALERT_EXPR,
                         "instant": True, "range": False, "legendFormat": "{{state}}"}],
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "textMode": "value_and_name",
                        "graphMode": "none", "colorMode": "value"},
            "fieldConfig": {"defaults": {"decimals": 0, "noValue": "수집 없음",
                                         "thresholds": {"mode": "absolute", "steps": [
                                             {"value": None, "color": "green"}, {"value": 1, "color": "orange"}]}},
                            "overrides": []},
        })
    if org == "be":
        be_sources(doc)
    return doc


def render(output):
    if output.exists() and any(output.iterdir()):
        raise ValueError("빈 출력 디렉터리가 필요합니다(옛 파일이나 다른 조직 대시보드 혼합 방지)")
    for org, names in ORG_DASHBOARDS.items():
        directory = output / org
        directory.mkdir(parents=True, exist_ok=True)
        for name in names:
            (directory / f"ject-{name}.json").write_text(
                json.dumps(dashboard(name, org), ensure_ascii=False, indent=1) + "\n"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    render(parser.parse_args().output)
