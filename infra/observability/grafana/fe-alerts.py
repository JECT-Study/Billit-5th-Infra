#!/usr/bin/env python3
"""해당 FE 배포 후에만 설치하는 별도 접속 경보. 서버 변경 없이 JSON 출력."""
import json
import sys

sys.dont_write_bytecode = True
from generate import rule


def provisioning(environment="dev"):
    name = {"dev": "개발", "prod": "운영"}[environment]
    prefix = "ject-fe" if environment == "dev" else "ject-prod-fe"
    target = environment + "-fe"
    selector = '{job="integrations/blackbox/%s",host="dev",target="%s"}' % (target, target)
    metric = 'probe_success' + selector
    expr = ('min by(target) (' + metric + ' and (time() - timestamp(' + metric + ') < 180)) '
            f'or on(target) label_replace(vector(0), "target", "{target}", "", "")')
    alert = rule(prefix + '-probe-fail', f'{name} FE 접속 실패 또는 지표 누락', expr,
                 'lt', 1, '3m', 'critical', f'{name} FE HTTPS /healthz 응답 실패',
                 'HTTP 200과 ok 본문, TLS 및 180초 이내 지표를 확인합니다. '
                 f'FE 컨테이너·{name} 웹 라우팅·Alloy를 확인하세요. '
                 'BE /readyz 성공은 FE 정상 증거가 아니며 이 검사도 업무 E2E를 대신하지 않습니다.')
    return {'apiVersion': 1, 'groups': [{'orgId': 1, 'name': prefix + '-opt-in',
            'folder': 'JECT', 'interval': '1m', 'rules': [alert]}]}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=("dev", "prod"), default="dev")
    print(json.dumps(provisioning(parser.parse_args().environment), ensure_ascii=False, indent=2))
