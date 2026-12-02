#!/usr/bin/env python3
"""release 시험 환경을 켰을 때만 울리는 접속 경보. 서버 변경 없이 JSON 출력."""
import json
import sys

sys.dont_write_bytecode = True
from generate import rule


def provisioning():
    metric = 'probe_success{job="integrations/blackbox/release",host="dev",target="release"}'
    probe_ok = 'min(' + metric + ' and (time() - timestamp(' + metric + ') < 180)) or on() vector(0)'
    # ject-release가 켤 때 1, 끌 때 0을 쓴다. 지표가 없으면 꺼진 것으로 본다.
    turned_off = '(1 - max(ject_release_enabled{host="dev"})) or on() vector(1)'
    expr = '(' + probe_ok + ') + on() (' + turned_off + ')'
    alert = rule('ject-release-probe-fail', 'release 접속 실패 또는 지표 누락', expr,
                 'lt', 1, '3m', 'warning', 'release HTTPS /readyz 응답 실패',
                 'ject-release up으로 켠 상태에서 HTTPS /readyz가 3분 넘게 실패했습니다. '
                 '개발 VM에서 sudo ject-release status와 docker logs ject-release-release-be-1을 확인하세요. '
                 '쓰지 않을 때는 sudo ject-release down으로 끄면 경보도 멈춥니다.')
    return {'apiVersion': 1, 'groups': [{'orgId': 1, 'name': 'ject-release-opt-in',
            'folder': 'JECT', 'interval': '1m', 'rules': [alert]}]}


if __name__ == '__main__':
    print(json.dumps(provisioning(), ensure_ascii=False, indent=2))
