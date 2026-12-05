# 팀 Grafana

`grafana.billit.kr`의 팀 조직은 기존 JECT 개요·앱을 조회한다. BE 개인 계정은 우측 프로필의 조직에서 **Billit BE**를 선택해 기존 로그 대시보드까지 볼 수 있다. 팀 계정과 일반 팀원은 이 조직의 회원이 아니다. SSH 터널 뒤의 관리자 Grafana와 DB·서명키·계정 권한은 공유하지 않는다.

## 인증과 권한

- 유일한 외부 인증 제공자는 개발 프로젝트의 Grafana 전용 Google OAuth 클라이언트다. Google ID 토큰의 서명과 이메일 확인을 검증한다. 기존 localhost 및 `https://grafana.billit.kr/login/google` 복귀 주소는 유지한다.
- 승인된 명단을 서비스 시작 전에 생성한다. Google 가입·다른 인증 제공자·비밀번호 로그인·Basic·익명·조직 생성·외부 권한 동기화는 꺼 둔다. 이메일로 기등록 사용자를 찾는 옵션은 **Google 한 곳만** 검증할 때의 계약이다. 추가 제공자를 켜면 안 된다.
- org 1 **Billit Team**: 공용 및 승인된 개인 8명 모두 Viewer. 두 데이터소스는 서버 측 고정 조회 허용 목록 게이트만 사용한다. org 2 **Billit BE**: 승인된 BE 개인 3명만 Editor. 별도 인증이 필요한 읽기 전용 원본 프록시를 사용한다. 팀에는 서버 관리자가 없다. 부트스트랩 전용 로컬 계정은 초기화 끝에 비활성화한다.
- [사용 버전의 Google 구현](https://github.com/grafana/grafana/blob/v13.2.4/pkg/login/social/connectors/google_oauth.go)은 조직 동기화에 Google IAM 그룹을 사용한다. 이를 위해 공유 계정에 광범위한 그룹 권한을 요청하지 않는다.

## 준비와 배포

1. 현 배포 구성·DB를 백업한다. 아래 명단은 개발 VM에만 `/etc/ject/team-grafana-roster.json`(root 0600)으로 두고 저장소나 로그로 보내지 않는다. `{"team":[…],"be":[…]}`: `team`에 팀 공용 주소와 일반 개인 계정(합계 5명), `be`에 BE 개인 계정 3명을 넣는다. 비상용 관리자는 제외한다.
2. 먼저 3번의 조직별 대시보드를 렌더해 둔다. 별도 **새 이름**의 팀 볼륨을 초기화한다. `python3 bootstrap-orgs.py --roster /etc/ject/team-grafana-roster.json --volume ject-team-status-orgs-<배포명> --signing-key /srv/ject/secrets/team-grafana-signing-key --dashboards /etc/ject/team-grafana/dashboards`. 이 명령은 외부 네트워크가 없는 임시 Grafana를 띄우고 공식 API로 조직과 권한을 확인한다. 기존 볼륨은 덮어쓰지 않는다.
3. `render-dashboards.py <빈 배포 디렉터리>`로 생성한 `team/`, `be/`를 `/etc/ject/team-grafana/dashboards/`에 설치한다. 이 폴더의 `provisioning/dashboards/`, `provisioning/datasources/`를 각각 `/etc/ject/team-grafana/provisioning/` 밑으로 설치한다. 원본 Grafana DB는 연결하지 않는다. Google 클라이언트 설정만 기존 비밀 파일에서 재사용한다.
4. `/etc/ject/team-grafana.env`(root 0600)에 `TEAM_GRAFANA_VOLUME`, `TEAM_BE_READ_PASSWORD`를 설정한다. 첫 값은 2번의 새 볼륨, 두 번째는 BE 소스 전용 무작위 비밀이다. `query-gate/relay.conf`를 `/etc/ject/team-grafana/query-relay.conf`에 설치한다. 팀 조회 게이트는 TCP를 열지 않고 호스트의 전용 소켓 디렉터리(`/run/ject-team-query-gate/proxy`)만 릴레이에 읽기 전용으로 마운트한다. 조회 게이트와 BE 읽기 프록시 설정·htpasswd를 별도로 준비하고 인증 없는 BE 프록시 요청이 거절되는지 확인한다. 두 프록시나 Grafana의 포트를 외부에 직접 게시하지 않는다.
5. 공개 경로를 잠시 닫은 뒤 `docker compose --env-file /etc/ject/team-grafana.env -f /opt/ject/compose/team-grafana.yaml config -q`와 `up -d --remove-orphans`로 **팀 전용 프로젝트만** 배포한다. 환경변수 전체가 표시되는 config 출력은 공유하지 않는다. 새 볼륨은 이전 세션을 계승하지 않으므로 기존 사용자는 다시 로그인한다.
6. 도메인에서 비로그인 사용자의 API 401, 명단 밖 계정 거절, 공용/일반 계정의 개요·앱과 원본 소스 접근 거절, BE 개인 계정의 조직 전환과 로그 조회, 기존 앱 상태를 확인한다. org1에는 BE 프록시 비밀번호가 들어간 소스가 없어야 한다. 백엔드 에러를 정상이나 빈 데이터로 취급하지 않는다.

명단 변경 시에도 새 볼륨에 전체 승인자 목록을 검증해 교체한다. 정책에서 제외된 사용자가 있는 경우 이전 볼륨은 외부에 다시 연결하지 않는다. 복구가 필요하면 외부 호스트를 먼저 닫은 뒤 이전 팀 구성·볼륨으로 되돌린다. 관리자 Grafana를 공인 경로에 연결하지 않는다.

## 검증

`python3 -m unittest discover -s infra/tests -p 'test_team*.py'`. 격리 Google 로그인 통합 시험은 저장소 루트에서 `python3 infra/tests/grafana-team-orgs-e2e.py`로 실행한다(로컬 Docker에 기존 Grafana와 Python 이미지가 있어야 한다). 실제 계정·Google 통신 없이 서명한 시험 ID 토큰, 기존 사용자 조회와 조직 전환, 실제 데이터소스·대시보드 권한을 확인한다.
