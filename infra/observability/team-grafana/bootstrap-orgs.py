#!/usr/bin/env python3
"""팀용 새 Grafana 볼륨을 네트워크 없는 임시 인스턴스에서 준비한다 (명단 외부 출력 없음)."""
import argparse
import base64
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time

IMAGE = "grafana/grafana:13.2.4"
BOOT_USER = "team-local-bootstrap"
BOOT_EMAIL = "team-local-bootstrap@bootstrap.invalid"
EMAIL = re.compile(r"[a-z0-9][a-z0-9._+-]*@[a-z0-9-]+(?:\.[a-z0-9-]+)+")


def run(*args, **kw):
    return subprocess.run(args, capture_output=True, text=True, check=True, **kw).stdout.strip()


def roster(path):
    if path.stat().st_mode & 0o077:
        raise ValueError("명단은 권한 0600 이하로 제한해야 합니다")
    data = json.loads(path.read_text())
    if set(data) != {"team", "be"} or any(not isinstance(data[k], list) for k in data):
        raise ValueError("team 및 be 명단이 필요합니다")
    all_users = data["team"] + data["be"]
    if (len(data["team"]) != 5 or len(data["be"]) != 3 or
            any(not isinstance(e, str) or not EMAIL.fullmatch(e) or e == BOOT_EMAIL
                for e in all_users) or len(set(all_users)) != 8):
        raise ValueError("공용 포함 일반 5명과 BE 개인 3명이 정확히 한 번씩 필요합니다")
    return all_users, set(data["be"])


def bootstrap(path, volume, signing_key, dashboards):
    all_users, be = roster(path)
    if not re.fullmatch(r"ject-team-status-orgs-[a-z0-9][a-z0-9-]{0,46}", volume):
        raise ValueError("팀 전용 새 볼륨 이름이 필요합니다")
    if not signing_key.is_file():
        raise ValueError("서명키 파일이 필요합니다")
    if volume in run("docker", "volume", "ls", "-q").splitlines():
        raise ValueError("이미 존재하는 볼륨은 절대 덮어쓰지 않습니다")
    for folder in ("team", "be"):
        if json.loads((dashboards / folder / "ject-overview.json").read_text())["uid"] != "ject-overview":
            raise ValueError("조직별 기존 JECT 개요가 없습니다")
    marker = secrets.token_hex(10)
    container = "team-grafana-init-" + marker
    pw = secrets.token_urlsafe(40)
    auth = base64.b64encode(f"{BOOT_USER}:{pw}".encode()).decode()
    run("docker", "image", "inspect", IMAGE, "--format", "{{.Id}}")
    run("docker", "volume", "create", "--label", "team.grafana.init="+marker, volume)
    if run("docker", "volume", "inspect", volume, "--format",
           '{{index .Labels "team.grafana.init"}}') != marker:
        raise RuntimeError("새로 만든 전용 볼륨이 아닙니다")

    def api(method, uri, body=None, org=None):
        # 비밀번호/명단은 호스트/컨테이너 명령 인자나 출력 대신 curl stdin에 넣는다.
        cfg = [f'url = "http://127.0.0.1:3000{uri}"', f'request = "{method}"',
               f'header = "Authorization: Basic {auth}"', 'header = "Content-Type: application/json"',
               'max-time = 10', 'silent', 'show-error', 'write-out = "\\n%{http_code}"']
        if org is not None:
            cfg.append(f'header = "X-Grafana-Org-Id: {org}"')
        if body is not None:
            cfg.append("data-binary = " + json.dumps(json.dumps(body)))
        output = run("docker", "exec", "-i", container, "curl", "--config", "-",
                     input="\n".join(cfg)+"\n")
        raw, status = output.rsplit("\n", 1)
        if not 200 <= int(status) < 300:
            raise RuntimeError(f"격리된 Grafana API {method} {uri} → {status}")
        return json.loads(raw)

    with tempfile.TemporaryDirectory(dir=path.resolve().parent) as td:
        provider = Path(td) / "dashboard-providers"
        provider.mkdir(mode=0o755)
        secret = Path(td) / "bootstrap-password"
        secret.write_text(pw)
        secret.chmod(0o444)  # 0700 임시 디렉터리 안, 컨테이너의 472만 마운트로 읽음
        settings = {"GF_SECURITY_ADMIN_USER": BOOT_USER, "GF_SECURITY_ADMIN_EMAIL": BOOT_EMAIL,
                    "GF_SECURITY_ADMIN_PASSWORD__FILE": "/run/bootstrap-password",
                    "GF_SECURITY_SECRET_KEY__FILE": "/run/instance-key",
                    "GF_UNIFIED_ALERTING_ENABLED": "false", "GF_LOG_LEVEL": "warn",
                    "GF_ANALYTICS_REPORTING_ENABLED": "false", "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
                    "GF_PLUGINS_PREINSTALL_DISABLED": "true"}
        args = [s for k,v in settings.items() for s in ["-e",f"{k}={v}"]]
        run("docker", "run", "-d", "--pull=never", "--network", "none", "--name", container,
            "--memory", "512m", "--cpus", "0.5", *args, "-v", volume+":/var/lib/grafana",
            "-v", str(provider)+":/etc/grafana/provisioning/dashboards:ro",
            "-v", str(dashboards.resolve())+":/var/lib/grafana/team-status-dashboards:ro",
            "-v", str(secret)+":/run/bootstrap-password:ro", "-v", str(signing_key.resolve())+":/run/instance-key:ro", IMAGE)
        try:
            for _ in range(150):
                try:
                    api("GET", "/api/health")
                    break
                except (RuntimeError, subprocess.CalledProcessError):
                    time.sleep(1)
            else:
                raise RuntimeError("격리 Grafana 기동 실패")
            first = api("GET", "/api/user")
            if not (first["id"] == 1 and first["isGrafanaAdmin"] and first["email"] == BOOT_EMAIL):
                raise RuntimeError("임시 관리자 신원 불일치")
            if [o["id"] for o in api("GET", "/api/orgs")] != [1]:
                raise RuntimeError("빈 팀 DB의 초기 조직이 아닙니다")
            api("PUT", "/api/orgs/1", {"name":"Billit Team"})
            if api("POST", "/api/orgs", {"name":"Billit BE"})["orgId"] != 2:
                raise RuntimeError("BE 조직 ID가 2가 아닙니다")
            for email in all_users:
                uid = api("POST", "/api/admin/users", {"email":email, "login":email, "name":email.split("@")[0],
                          "password":secrets.token_urlsafe(40), "OrgId":1})["id"]
                if email in be:
                    api("POST", "/api/orgs/2/users", {"loginOrEmail":email, "role":"Editor"})
                if api("GET", f"/api/users/{uid}")["isGrafanaAdmin"]:
                    raise RuntimeError("팀 사용자의 관리자 권한 발견")
            for oid, expect, role in [(1,set(all_users),"Viewer"), (2,be,"Editor")]:
                members = api("GET", f"/api/orgs/{oid}/users")
                actual = {m["email"]:m["role"] for m in members if m["userId"] != 1}
                if actual != dict.fromkeys(expect, role):
                    raise RuntimeError("허용 명단과 실제 조직 구성이 일치하지 않습니다")
            # 실제 조직이 만들어진 후에만 원본 대시보드를 로드한다.
            # 폴더 이름/UID는 렌더 및 실제 서비스의 provider와 동일해야 중복 생성되지 않는다.
            config = Path(__file__).parent / "provisioning/dashboards/teams.yaml"
            ready = provider / "teams.yaml"
            ready.write_bytes(config.read_bytes())
            ready.chmod(0o644)
            api("POST", "/api/admin/provisioning/dashboards/reload")
            for oid in (1, 2):
                for _ in range(20):
                    if any(d["uid"] == "ject-overview" for d in api("GET", "/api/search?type=dash-db", org=oid)):
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError("조직 홈 대시보드 등록 실패")
                api("PUT", "/api/org/preferences", {"homeDashboardUID":"ject-overview"}, org=oid)
                if api("GET", "/api/org/preferences", org=oid)["homeDashboardUID"] != "ject-overview":
                    raise RuntimeError("조직별 기본 개요가 적용되지 않았습니다")
            # 임시 관리자 자체도 비활성화한다. 보관 또는 재사용하는 관리자 자격은 없다.
            api("POST", "/api/admin/users/1/disable")
            print("공식 API 검증 완료: 팀 Viewer 8명, BE 개인 Editor 3명, 팀원 서버 관리자 0명")
        finally:
            run("docker", "stop", "-t", "12", container)
            run("docker", "rm", "-v", container)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--volume", required=True)
    parser.add_argument("--signing-key", type=Path, required=True)
    parser.add_argument("--dashboards", type=Path, required=True, help="render-dashboards.py의 출력 디렉터리")
    args = parser.parse_args()
    bootstrap(args.roster, args.volume, args.signing_key, args.dashboards)
