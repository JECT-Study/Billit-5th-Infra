# 팀 대시보드 조회 게이트

팀 조직에만 사용한다. Grafana의 데이터 소스 주소는 Prometheus `http://team-query-proxy:9191/prom`과 Loki `http://team-query-proxy:9191/loki`다. BE용 로그 조회는 이 게이트를 통과하지 않는다. 기존 개요·앱의 고정 표현식과 승인된 경보 집계만 조회한다. 새 패널을 추가하면 원본 쿼리를 검토한 뒤 `queries.json`과 테스트를 함께 갱신한다. 호스트 변수는 dev·prod-app·전체, 기간은 최대 14일이며 원본 수집 주기·보존 기간은 그대로다.

개발 VM에서 `gate.py`, `queries.json`, `routes.json`을 `/opt/ject/team-query-gate/`에 root 소유 0644로 설치한다. systemd unit은 `/etc/systemd/system/ject-team-query-gate.service`에, Nginx 릴레이 설정 `relay.conf`는 `/etc/ject/team-grafana/query-relay.conf`에 설치한다. 게이트는 TCP를 수신하지 않으며 별도 환경 파일이 필요 없다.

먼저 `systemctl daemon-reload`와 `systemctl enable --now ject-team-query-gate.service`로 전용 Unix 소켓을 만든다. 기존 unit을 교체할 때는 `systemctl restart ject-team-query-gate.service`로 다시 시작한다. 상위 디렉터리 `/run/ject-team-query-gate`(0700)는 게이트의 전용 계정만 접근한다. 팀 릴레이에만 하위 디렉터리 `/run/ject-team-query-gate/proxy`(0755)를 `/run/team-query:ro`로 바인드한다. 소켓(0666)만 마운트하지 않는 이유는 재시작 후 새 소켓 inode를 사용하기 위해서다. 루트 경로를 마운트하거나 권한을 완화하지 않는다.

그 뒤 팀 전용 내부 네트워크의 Nginx 릴레이를 기동한다. 릴레이에 호스트 포트나 외부 네트워크를 연결하지 않는다. 일반 호스트 사용자는 상위 경로를 통과할 수 없고 릴레이는 원본 서비스나 로그인 쿠키·토큰을 전달하지 않는다. 응답은 숫자 시계열과 허용된 라벨만 남긴다. 알 수 없는 쿼리는 403, 원본 수집 실패는 503이며 정상 값으로 바꾸지 않는다.

계약 검사: `python3 -m unittest discover -s infra/tests -p test_team_query_gate.py`. 실제 배포 검증은 릴레이 네트워크에서 `GET /prom/api/v1/label/host/values`와 팀 대시보드의 실제 집계 쿼리로 확인한다.
