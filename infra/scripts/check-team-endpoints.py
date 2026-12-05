"""비밀번호·쿠키·OCI 없이 팀 도메인의 공개 HTTP 계약을 확인한다."""
import json
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url):
    try:
        response = build_opener(NoRedirect()).open(url, timeout=8)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, response.read(256)


def ready(body):
    if body.strip() == b'ready':
        return True
    try:
        value = json.loads(body)
    except (ValueError, UnicodeError):
        return False
    return isinstance(value, dict) and value.get('status') == 'UP'


def check(get=get):
    probes = [
        ('https://grafana.billit.kr/login', 200, None),
        ('https://grafana.billit.kr/login/google', 404, None),
        ('https://grafana.billit.kr/api/user', 401, None),
        ('https://grafana.billit.kr/api/health', 404, None),
        ('https://billit.kr/readyz', 200, ready),
        ('https://dev.billit.kr/readyz', 200, ready),
        ('https://dev.billit.kr/healthz', 200, lambda b: b.strip() == b'ok'),
    ]
    failures = []
    for url, expected, validate in probes:
        try:
            status, body = get(url)
        except OSError as exc:
            failures.append(f'{url}: 연결 실패 ({type(exc).__name__})')
            continue
        if status != expected or (validate and not validate(body)):
            failures.append(f'{url}: HTTP {status}, 예상 상태 {expected} 또는 본문과 불일치')
    return failures


if __name__ == '__main__':
    failures = check()
    if failures:
        raise SystemExit('\n'.join(failures))
    print('공개 HTTPS 7건 통과: 로그인 입구·Google 차단·익명 차단·앱 준비 상태 (인증 후 기능은 별도)')
