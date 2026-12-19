# 팀 Grafana

팀 도메인 `https://grafana.billit.kr`은 Google 대신 아이디 `admin`과 비밀번호로 로그인한다. 이 공유 계정은 팀 인스턴스의 서버 관리자다. 개요·앱·로그·오류를 모두 조회하며, 개별 팀원을 구분하거나 개인별로 접속을 회수할 수 없다. SSH 전용 관리자 인스턴스와 데이터베이스·세션은 분리한다.

## 배포·확인

- `compose/team-grafana.yaml`을 사용한다. 비어 있는 **새** 팀 전용 Docker 볼륨을 만든 뒤 `/etc/ject/team-grafana.env`에 `TEAM_ADMIN_VOLUME`을 지정한다. 기존 OAuth DB를 재사용하면 예전 사용자와 세션이 남으므로 전환에 사용하지 않는다.
- 관리자 초기 비밀번호는 개발 VM의 `/srv/ject/secrets/team-grafana-admin-password`에서만 읽는다(UID 472가 읽을 수 있는 0400). 로그·Git·팀 채팅에 복사하지 않는다. 기존 DB의 비밀번호는 파일만 바꿔도 갱신되지 않는다.
- `render-dashboards.py`로 생성한 대시보드를 기존 경로에 설치하고 `admin-provisioning/{dashboards,datasources}`를 `/etc/ject/team-grafana/admin-provisioning/`에 설치한다. 기본 조직 하나에 기존 BE용 개요·앱·로그·오류를 모두 등록한다. 두 데이터소스는 기존 읽기 프록시를 사용한다. 경보는 원본 관리자 인스턴스에서만 발송한다.
- 컨테이너는 개발 앱·DB·Redis 망(`ject-dev-net`)에 붙지 않는다. 개발 게이트웨이와는 외부로 나가는 길이 없는 `ject-team-grafana-edge` 망(`install-role.sh dev`가 `--internal`로 만듦)으로, 읽기 프록시와는 `status` 망으로만 통한다. 플러그인 설치 화면은 끄고, 데이터소스 프록시는 `team-be-read:9192`만 허용한다.
- 로그인(`/login`)은 운영 진입점 Nginx가 IP당 분당 10회(순간 5회 추가)로 제한해 넘치면 429를 주고, 그 경로만 접속 IP와 함께 `docker logs ject-edge-nginx-1`에 남긴다(Loki에서는 IP가 가려짐). 실제 IP는 `X-Real-IP`로 Grafana까지 전달돼 IP별 로그인 실패 차단에도 쓰인다.
- 익명 `/api/user`는 401, `/login/google`은 404여야 한다. 웹 로그인 후 관리자 계정 하나, 대시보드 네 개, 실제 지표와 로그 집계를 확인한다. 프록시는 Authorization 헤더를 전달하지 않는다.
- 복구는 이전 Compose와 환경 파일, OAuth 볼륨, 두 게이트웨이 설정을 **함께** 되돌린다. [이전 Google 구성](google-legacy.md)은 복구 참고용이며 현재 도메인 로그인 방식이 아니다. 운영 앱과 SSH 관리자 Grafana는 전환 대상에서 제외한다.
