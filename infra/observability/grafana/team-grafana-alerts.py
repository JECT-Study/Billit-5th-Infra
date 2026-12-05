#!/usr/bin/env python3
"""팀 Grafana 비로그인 차단 경보. 서버 변경 없이 JSON 출력."""
import json
import sys

sys.dont_write_bytecode = True
from generate import rule


def provisioning():
    selector = '{job="integrations/blackbox/team-grafana",host="dev",target="team-grafana"}'
    metric = 'probe_success' + selector
    expr = ('min by(target) (' + metric + ' and (time() - timestamp(' + metric + ') < 180)) '
            'or on(target) label_replace(vector(0), "target", "team-grafana", "", "")')
    alert = rule('ject-team-grafana-probe-fail', '팀 Grafana 비로그인 차단 실패 또는 지표 누락', expr,
                 'lt', 1, '3m', 'critical', '팀 Grafana HTTPS /api/user 비로그인 검사 실패',
                 '정상 응답은 리다이렉트 없는 TLS 검증 성공 및 HTTP 401입니다. '
                 '200이면 비로그인 접근 권한을 확인하고, 그 밖에는 인증서·게이트웨이·Alloy를 확인하세요.')
    return {'apiVersion': 1, 'groups': [{'orgId': 1, 'name': 'ject-team-grafana-opt-in',
            'folder': 'JECT', 'interval': '1m', 'rules': [alert]}]}


if __name__ == '__main__':
    print(json.dumps(provisioning(), ensure_ascii=False, indent=2))
