"""DB 로그: 상태 확인 접속 기록만 버리고 사람·앱 접속 기록은 남기는지, 오류 상세 문구(입력값)를 끄는지 확인."""
import re
from pathlib import Path

INFRA = Path(__file__).resolve().parents[1]


def drop_pattern():
    text = (INFRA / "observability/alloy/common.alloy").read_text()
    raw = re.search(r'expression\s+= "((?:[^"\\]|\\.)*)"\s+drop_counter_reason = "pg_healthcheck"', text)[1]
    return re.compile(re.sub(r"\\(.)", r"\1", raw))


def line(user, db, client, message):
    return f"2026-12-19 16:40:00.000 KST [1] user={user},db={db},client={client} LOG:  {message}"


def test_healthcheck_lines_are_dropped():
    pattern = drop_pattern()
    for message, user in (
        ("connection received: host=127.0.0.1 port=1", "[unknown]"),
        ('connection authenticated: user="ject_admin" method=trust (/x/pg_hba.conf:119)', "ject_admin"),
        ("connection authorized: user=ject_admin database=postgres application_name=pg_isready", "ject_admin"),
        ("connection authorized: user=ject_admin database=postgres application_name=ject-metrics", "ject_admin"),
        ("disconnection: session time: 0:00:00.001 user=ject_admin database=postgres host=127.0.0.1 port=1", "ject_admin"),
    ):
        assert pattern.search(line(user, "postgres", "127.0.0.1", message)), message


def test_people_and_app_lines_are_kept():
    pattern = drop_pattern()
    for text in (
        line("ject_admin", "postgres", "127.0.0.1", "connection authorized: user=ject_admin database=postgres application_name=psql"),
        line("ject_admin", "postgres", "[local]", "connection authorized: user=ject_admin database=postgres application_name=psql"),
        line("ject_app", "ject", "10.20.1.253", "connection authorized: user=ject_app database=ject"),
        line("[unknown]", "[unknown]", "10.20.1.253", "connection received: host=10.20.1.253 port=1"),
        line("ject_admin", "postgres", "127.0.0.1", "statement: CREATE TABLE t(id int)"),
    ):
        assert not pattern.search(text), text


def test_error_detail_is_off():
    for name in ("prod-data", "dev-data", "release"):
        assert "log_error_verbosity=terse" in (INFRA / f"compose/{name}.yaml").read_text()
