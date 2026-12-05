# 팀 전용 상태 화면

개발 VM에서 관리자 Grafana와 별도 Compose 프로젝트·볼륨으로 실행한다. 팀 Grafana는 운영 로그·추적 데이터 소스나 원본 모니터링 네트워크에 연결하지 않는다. Grafana와 상태 프록시 모두 호스트 포트를 열지 않는다. 개발 게이트웨이가 `grafana.billit.kr`의 요청만 `team-grafana:3000`으로 전달한다.

## Google 로그인

기존 개발 프로젝트의 **Grafana 전용** 웹 클라이언트에 `https://grafana.billit.kr/login/google`을 추가하고 기존 localhost 콜백은 유지한다. `/etc/ject/grafana-google.env`의 Google 클라이언트 ID·비밀키를 재사용한다. 앱 로그인용 클라이언트·출시 프로젝트·기존 관리자 인스턴스는 바꾸지 않는다.

팀 인스턴스의 별도 파일 `/etc/ject/team-grafana.env`(root 0600)에 `TEAM_GRAFANA_EMAIL=<승인된 단일 팀 Google 이메일>`을 넣는다. 일반 가입·익명·로컬 비밀번호 인증·최초 관리자 생성을 끈다. 지정 계정만 검증된 Google 이메일과 일치할 때 Viewer로 생성한다. 도메인 전체 허용이나 역할 fallback은 사용하지 않는다. 계정을 교체할 때는 기존 세션을 폐기한 뒤 진행한다.

[Grafana Google 역할 매핑](https://grafana.com/docs/grafana/latest/setup-grafana/configure-access/configure-authentication/google/#configure-role-mapping)과 [사용 버전의 Google 검증 코드](https://github.com/grafana/grafana/blob/v13.2.4/pkg/login/social/connectors/google_oauth.go)를 따른다.

## 첫 기동과 점검

1. 같은 폴더의 `provisioning/`, `dashboards/`, `status-proxy.conf`만 `/etc/ject/team-grafana/`에 설치하고 팀 Compose를 `/opt/ject/compose/team-grafana.yaml`에 둔다. 관리자 설정을 복사하거나 원본 DB를 연결하지 않는다.
2. 이 인스턴스만의 임의 서명 비밀을 최초 1회 생성한다(UID 472, 0400). 이미 있으면 새로 만들지 않는다. 키를 바꾸면 기존 세션·암호화 데이터가 영향을 받는다.
3. sudo로 `docker compose -f /opt/ject/compose/team-grafana.yaml --env-file /etc/ject/team-grafana.env config -q` 후 `up -d` 한다. 출력에 비밀이 포함되는 `config` 전체를 공유하지 않는다.
4. 전용 도메인을 열기 전 개발 게이트웨이에서 상태를 확인한다. 팀 인스턴스 비로그인 `/api/user`는 401, `/login/google`은 Google 로그인으로 이동하고 리디렉션 URI는 전용 HTTPS 주소여야 한다. 승인 계정은 Viewer, 비팀 계정은 거절, 데이터 소스는 상태 프록시 하나여야 한다. 운영·개발 주소와 기존 관리자 터널은 그대로여야 한다.
5. 복구 시 전용 호스트를 먼저 닫고 위 Compose만 `stop`한다. 볼륨이나 서명키를 지우지 않는다.
