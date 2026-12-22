# 인프라 운영

Billit 서버의 구성, 설치 절차, 모니터링 설정을 정리한다.
개발 서버에는 BE·FE 앱이 자동으로 배포되며, 운영 서버 첫 배포는 준비 중이다.

## 구성

| 경로 | 내용 |
| --- | --- |
| `oci/` | OpenTofu: Compartment `JECT`, VCN(10.20.0.0/16)·공개/데이터/개발 서브넷·IGW·NAT·Service GW, 역할별 NSG, Bastion, VM 3대(A1 1 OCPU/6GB/50GB, Ubuntu 24.04 aarch64), 예약 공인 IP, 비공개 버킷 5개(업로드 2, DB 백업, 접속 기록, 상태 파일 사본), 인스턴스 주체 정책, `ject-developers` 그룹 정책 |
| `cloud-init/` | 관리자 계정만 만드는 최소 부트스트랩 |
| `scripts/bootstrap-host.sh` | Docker Engine·Compose, 로그 순환(10m×3), 서비스 컨테이너 로그 7일 보관(journald), 무인 보안 업데이트(자동 재부팅 없음), 디렉터리, `deploy` 계정, SSH 비밀번호 금지 |
| `scripts/install-role.sh` | 역할별 스크립트·Compose·systemd 설치 |
| `scripts/setup-secrets.sh` | 서버 안에서 비밀값 생성(출력 안 함, 덮어쓰지 않음) |
| `scripts/ject-deploy` | 앱 배포·롤백·상태: flock으로 환경별 순차 배포(최대 600초 대기), digest 고정, 허용 레지스트리, 디스크 확인, healthcheck+readiness+Nginx 경유 확인, 실패 시 이전 이미지 자동 복구, 이력 기록 |
| `scripts/ject-pg-backup` | 운영 DB 백업(매시 5분) → `ject-db-backups` 버킷, 체크섬·행 수 MANIFEST. 7일 보관은 버킷 수명 주기 규칙이 맡는다 |
| `scripts/ject-pg-restore-test` | 버킷 백업을 격리 임시 컨테이너(--network none)에 복원해 행 수 비교(매주 일요일) |
| `scripts/ject-wal-setup`, `compose/prod-wal.yaml`, `scripts/ject-wal-ship` | 운영 DB의 WAL을 운영 앱 VM이 실시간으로 받아 1분마다 버킷에 올린다 |
| `scripts/ject-pg-basebackup`, `scripts/ject-pg-pitr` | 매일 전체 복사본, 원하는 시각으로 되돌린 DB 만들기와 매주 시험 |
| `scripts/ject-pg-restore` | 운영 DB를 백업으로 되돌리는 도구. 목표 시간과 절차는 [BACKUP.md](BACKUP.md) |
| `scripts/ject-cert` | Let's Encrypt 발급·갱신(webroot), 갱신 시에만 Nginx 재적용 |
| `scripts/ject-domain` | 서비스 주소 확인(`show`)·발급 시험(`check`)·전환(`switch`). 옛 이름은 남긴다 |
| `scripts/ject-deploy` (무중단) | BE와 FE는 새 이미지의 예비 앱(`be-standby`, `fe-standby`)을 먼저 띄워 준비를 확인하고, 같은 이름(`be`, `fe`)으로 요청을 나눠 받게 한 뒤 본 컨테이너를 교체하고 예비 앱을 지운다. BE 예비 앱은 예약 작업을 끈다(`APP_SCHEDULING_ENABLED=false`). 본 앱을 교체하는 약 2분 동안 시작할 예정이던 예약 작업은 건너뛰고 다음 시각에 돈다. 하루 한 번 도는 정리 작업 시각(03:00~03:55 KST)에는 배포를 피한다. 자동으로 막지는 않는다. BE는 켜진 직후 첫 응답이 6초 넘게 걸리므로, 앱 포트를 컨테이너 밖에서 거절하도록 닫고 서버 안에서 먼저 호출해 응답이 빨라진 뒤 연다. 닫힌 동안 Nginx는 다른 앱으로 요청을 보낸다. 켜지는 앱의 CPU 우선순위는 열릴 때까지 4분의 1로 낮춰, 요청을 받는 앱이 CPU를 먼저 쓴다. 새 이미지가 준비되지 않으면 동작 중인 앱을 건드리지 않는다. 배포는 기동 시간의 약 2배가 걸린다(개발 약 5분). 두 앱이 잠시 함께 돌므로 DB 변경(Flyway)은 이전 버전 앱이 계속 동작할 수 있게 만든다. 컬럼 삭제와 이름 변경은 그 컬럼을 쓰지 않는 버전을 먼저 배포하고 다음 배포에서 한다. `deploy.conf`의 `ZERO_DOWNTIME=0`이면 예전처럼 바로 교체한다. `DNS_SETTLE`(기본 12초)·`STANDBY_HOLD`(기본 30초)로 대기 시간을 바꾼다. |
| `scripts/ject-host-metrics` + `systemd/ject-host-metrics.{service,timer}` | 3대 공통. 1분마다 컨테이너(재시작 횟수·메모리 부족 종료·상태 확인·메모리·CPU)와 PostgreSQL(연결 수·최대 연결·가장 오래된 트랜잭션·잠금 대기·DB 크기·롤백·교착) 지표를 `/var/lib/ject/textfile/ject_host.prom`에 쓴다. 기존 서버에는 스크립트와 unit 2개를 복사하고 `systemctl enable --now ject-host-metrics.timer`만 실행한다. |
| `scripts/render-nginx.sh` | 인증서 유무에 따라 Nginx 설정 생성. 관리 경로(/actuator 등) 차단, 쿼리 문자열 없는 JSON 접근 로그 |
| `scripts/ject-release` | 개발 VM의 release(시험) 환경 켜기·끄기(`up`·`down`·`status`) |
| `scripts/ject-user` | 개발자 계정 추가·잠금(공개키 검사, 개인키 거부) |
| `scripts/ject-deploy-gate` | `deploy` 계정의 SSH 강제 명령. `ject-deploy deploy|rollback|status <이 VM의 환경> ...`만 검사 후 sudo로 실행(셸·포워딩·주입 불가) |
| `scripts/ject-deploy-key` | 환경별 CI 배포 공개키를 `deploy` 계정에 등록(`from="<Bastion IP>",restrict,command="ject-deploy-gate"`) |
| `compose/` | `prod-edge`(Nginx·Certbot), `prod-app`(앱), `prod-data`(PostgreSQL 17.11·Redis 7.4.11), `dev-*`(개발 앱·DB·게이트웨이), `release`(시험 환경) |
| `systemd/` | 백업·복원 시험·인증서 갱신 타이머, 백업 결과 지표(`ject-backup-metrics`), 알림 중계(`ject-alert-relay`), Grafana·개발 VM 응답 확인(`ject-obs-watch`), OCI 알람의 Discord 전달(`ject-oci-alarm-watch`) |
| `oci/monitoring.tf` | 알림 주제 `ject-alerts`·이메일 구독, VM 응답 없음(3)·메모리 90% 알람, 개발 VM의 발행 권한 |
| `observability/` | Prometheus·Loki·Alloy(공통·앱·관측) 설정, obs-gateway(쓰기 전용), 알림 중계기, Grafana 프로비저닝(`grafana/generate.py`로 규칙·대시보드 생성) |
| `compose/agent.yaml`, `compose/obs.yaml` | 수집기(3대: Node Exporter·Alloy), 관측 스택(개발 VM: Prometheus·Loki·Grafana·obs-gateway) |
| `smoke-app/` | 배포 경로 확인용 이미지(/healthz, /readyz=DB·Redis 연결, /version) |
| `github-workflows/` | 공통 빌드·배포 워크플로 사본과 앱 호출 예시. 연결 방법은 `github-workflows/README.md` |
| `access/` | 팀원 계정·접속 방법(Tailscale, 비상용 Bastion 스크립트) |
| `INCIDENT-RUNBOOK.md` | 개인정보 유출 사고 때의 증거 보존, 접근 차단(계정 잠금·세션 일괄 종료·키 교체·롤백)과 영향 범위 확인 |
| `tests/` | 로컬 통합 시험(`local-e2e.sh` 배포·백업, `local-wal-e2e.sh` WAL·시점 복구, `local-obs-e2e.sh` 모니터링·Swagger·Redis 정책)과 OCI CLI 대역 |

## 서버 배치

| VM(OCI 이름) | 접속 이름(Tailscale) | 서브넷 | 실행(Compose 프로젝트) | 외부에서 열린 포트 |
| --- | --- | --- | --- | --- |
| `ject-prod-app` | `ject-prod-app` | 공개(예약 공인 IP) | `ject-edge`(Nginx·Certbot), `ject-prod`(be, fe), `ject-prod-wal`(WAL 수신), WAL 업로드 타이머 | 80, 443 |
| `ject-prod-data` | `ject-prod-data` | 사설 | `ject-prod-data`(PostgreSQL, Redis), 백업 타이머 | 없음. 5432·6379는 운영 앱 NSG에서만 |
| `ject-dev-obs` | `ject-dev` | 사설 | `ject-dev-gateway`(Nginx :8080), `ject-dev`(be, fe), `ject-dev-data`, `ject-obs`(모니터링), `ject-release`(필요할 때만) | 없음. 8080은 운영 앱 NSG에서만 |

모든 VM에 수집기 `ject-agent`(Node Exporter·Alloy)가 돈다. 서버 도구(`ject-deploy`, `ject-user` 등)는 `/opt/ject/bin`에 있고 `/usr/local/sbin`에 링크돼 있어 `sudo ject-deploy status prod`처럼 쓴다.

SSH 22는 NSG에서 Bastion 엔드포인트 /32만 허용한다(인터넷에 열지 않음). 사설 VM의 아웃바운드는 NAT, Object Storage는 Service Gateway.
사람은 **Tailscale**로 들어간다(`scripts/install-tailscale.sh`, 서버는 `tag:ject`, 팀원은 tcp/22만 허용).
Tailscale은 서버가 바깥으로 연결을 거는 방식이라 NSG에 추가로 열 포트가 없다.
CI는 그대로 Bastion 포트 포워딩 세션(A1+Ubuntu는 관리형 SSH 세션이 안 됨). CI 사용자는 `target.resource.ocid` 조건으로 자기 VM 대상 세션만 만들 수 있고, 세션 조회·VNIC 조회 권한이 따로 필요하다(`oci/storage_iam.tf`).
sshd는 키 로그인만, `AllowGroups ject-admins deploy`, `MaxAuthTries 3`.

## 구축 순서 (요약)

1. `oci/`: `terraform.tfvars`(저장소 제외)에 `tenancy_ocid`, `admin_ssh_public_key` → `tofu plan` → 확인 후 `tofu apply`. 적용 뒤 `bash oci/backup-state.sh`로 상태 파일을 `ject-tfstate` 버킷에 올린다(상태 파일은 저장소에 없고 관리자 PC에만 있다).
2. 각 VM: `infra/`를 `/tmp/ject-infra`로 복사 → `sudo bash bootstrap-host.sh <role>` → `sudo bash install-role.sh <role> <GHCR 소유자>`(팀 이미지의 소유자는 `ject-study`).
3. 데이터 VM: `setup-secrets.sh prod-data` → `/srv/ject/data.env`에 `DATA_BIND_IP=<사설IP>` → `docker compose -p ject-prod-data -f /opt/ject/compose/prod-data.yaml --env-file /srv/ject/data.env up -d --wait`.
4. 앱 VM: 데이터 VM의 앱 DB·Redis 비밀값을 표준입력으로 `setup-secrets.sh prod-app-env <데이터 사설IP>`에 전달(화면 출력 없음) → `render-nginx.sh edge` → `ject-edge` 기동 → `ject-deploy deploy prod be <image@digest>`.
5. 개발 VM: `setup-secrets.sh dev`, `dev-app-env` → `ject-dev-data`, `ject-dev-gateway` 기동 → `ject-deploy deploy dev be ...`. 운영 Nginx의 `DEV_UPSTREAM=<개발 사설IP>:8080`.
6. CI: 환경별 배포 키 공개키를 `ject-deploy-key install <pub> <Bastion 사설 IP>`(운영 앱·개발 VM) → GitHub Environment 비밀값(`github-workflows/README.md`).
7. 서비스 주소: DNS A 레코드(운영 이름, `dev.` 개발 이름, release 환경이 있으면 `release.` 시험 이름을 모두 운영 앱 공인 IP에 연결) → 운영 앱 VM `sudo ject-domain check <운영 이름>`(스테이징 발급 시험) → 운영 앱 VM `sudo ject-domain switch <운영 이름>` → 개발 VM `sudo ject-domain switch <운영 이름>`.
   새 이름이 대표가 되고 옛 이름은 인증서·Nginx에 남아 옛 주소로 빌드한 앱도 계속 동작한다. 운영 앱 VM은 `edge.env`·인증서·`prod-be-auth.env`의 기준 주소를, 개발 VM은 `dev-be-auth.env`의 기준 주소와 외부 감시 주소(`obs.env`)를 바꾸고 BE를 같은 이미지로 다시 띄운다. 지금 값은 `sudo ject-domain show`.
8. 백업: `systemctl start ject-pg-backup` → `ject-pg-restore-test latest` 성공 확인. WAL 백업은 [BACKUP.md](BACKUP.md) 「처음 연결할 때」를 따른다.

## release 환경

개발 서버와 데이터를 나눠 시험할 때 쓰는 BE·DB·Redis 한 벌이다. 평소에는 꺼 두고 개발 VM에서 켜고 끈다.
팀원용 사용법과 문제가 생겼을 때의 조치는 [release 서버](RELEASE.md)에 있다.

```sh
sudo ject-release up                      # 지금 개발 BE 이미지로 켠다(약 1분 30초)
sudo ject-release up ghcr.io/ject-study/ject-be@sha256:<digest>   # 이미지를 골라 켠다
sudo ject-release down                    # 끈다. DB·Redis 데이터는 /srv/ject/release에 남는다
sudo ject-release status
sudo ject-release reset                   # 끄고 release 데이터를 지운다
```

- 주소는 `https://release.billit.kr`(옛 이름 `release.jectbillit.duckdns.org`·`release.129-154-53-38.sslip.io`)다. 꺼져 있으면 503 JSON을 돌려준다.
- 운영 앱 VM `edge.env`의 `RELEASE_DOMAIN` 이름을 인증서와 운영 Nginx에 넣어 개발 게이트웨이로 보내고, 개발 게이트웨이는 `release.`으로 시작하는 이름을 `release-be`로 보낸다. 이름을 바꾸면 `edge.env`를 고치고 `ject-cert issue`.
- DB(`ject_release`)·Redis 비밀번호는 처음 켤 때 만든다. 소셜 로그인 값은 개발과 같고, 초대·약관 링크만 release 주소로 바꾼다. Swagger는 개발과 같은 Basic 인증이다.
- 메모리는 켰을 때 약 500MB를 쓴다(BE 1GB·DB 384MB·Redis 96MB 한도). CPU는 BE 0.5·DB 0.25·Redis 0.1로 묶고 `cpu_shares` 256으로 개발보다 우선순위를 낮췄다.
- 감시: `ject-release`가 켜고 끌 때 Node Exporter textfile 지표 `ject_release_enabled`(1·0)를 쓰고, Alloy가 매분 release HTTPS `/readyz`를 검사한다. 켜져 있는데 3분 넘게 실패하면 경보 `ject-release-probe-fail`(warning)이 기존 팀 경로로 간다. 꺼져 있을 때는 울리지 않는다. 설치는 [경보 런북](observability/ALERT-RUNBOOK.md#release-환경-감시).
- 컨테이너 로그는 기존 수집기가 Loki로 모은다(`service_name`이 `release-be`·`release-db`·`release-redis`).
- 자동 배포는 하지 않는다. 켤 때 고른 이미지(기본은 지금 개발 BE 이미지)로 뜬다.

## 개발 DB pg_cron

개발 DB는 pg_cron이 든 `ject-postgres-cron:17.12` 이미지(`compose/postgres-cron/Dockerfile`)로 돈다. 서버의 가입 중 회원 주기 삭제(서버 `docs/operations/configuration.md` 「가입 중 회원 주기 삭제」)가 이 작업을 쓴다.

- 이미지 변경: `cd /opt/ject/compose && sudo docker compose -f dev-data.yaml build postgres && sudo docker compose -f dev-data.yaml up -d postgres`(DB 재시작 한 번). 기동 설정에 `shared_preload_libraries=pg_cron`, `cron.timezone=Asia/Seoul`이 있다.
- 등록된 작업: `postgres` DB의 `delete-expired-pending-members`, 매일 03:35 KST, `ject_dev` DB에서 `ject_dev_app` 역할로 `delete_expired_pending_members(INTERVAL '24 hours')` 실행.
- 확인: `sudo docker exec ject-dev-data-postgres-1 psql -U ject_admin -d postgres -c "select jobname, active from cron.job" -c "select status, return_message, start_time from cron.job_run_details order by start_time desc limit 5"`.
- 감시: 실패는 서버 로그에 남지 않는다. 성공 로그(`event=pending_member_expired_deleted`)가 26시간 없으면 Grafana 경보 「개발 DB 가입 중 회원 정리 26시간 넘게 성공 없음」이 울린다.
- 멈추기: `select cron.alter_job(job_id := jobid, active := false) from cron.job where jobname = 'delete-expired-pending-members';`
- release 환경과 운영 DB에는 아직 넣지 않았다. 운영 보관 기간이 정해지면 같은 방식으로 넣는다. 운영에 넣을 때는 `ject-pg-restore-test`의 복원 이미지(`PG_IMAGE`)도 pg_cron 이미지로 맞추거나 `cron` 스키마를 비교에서 빼야 한다.

## 모니터링

```text
각 VM: Node Exporter(127.0.0.1:9100) ─┐
       앱 관리 포트(127.0.0.1:18081) ──┼─ Alloy(수집·민감정보 가림) ──▶ 개발 VM obs-gateway(사설 IP 9090·3100, 쓰기 경로만, Basic 인증)
       컨테이너 로그·systemd 로그 ─────┘                                     │
개발 VM: Prometheus(14일·8GB) · Loki(7일) ◀─────────────────────────────────┘
         Grafana(127.0.0.1:3000) ── 알림 ──▶ ject-alert-relay(127.0.0.1:9095) ──▶ OCI Notifications ject-alerts ──▶ 이메일
         Alloy blackbox: NAT → 공인 HTTPS /readyz·인증서(1분)       OCI Monitoring 알람(VM 응답 없음·메모리) ──┘
```

- 운영 VM에는 새 인바운드 포트가 없다(밀어 넣기). NSG는 운영 VM → 개발 VM 9090·3100만 추가했다.
- **Grafana 접속(팀):** [팀 Grafana](https://grafana.billit.kr)에서 공유 관리자 아이디 `admin`으로 로그인해 **JECT 개요·앱·로그**를 본다. 팀 도메인에는 Google 로그인이 없다. [배포·접근 범위](observability/team-grafana/README.md)
- **Grafana 접속(관리자):** `ssh -N -L 3000:127.0.0.1:3000 seongju@ject-dev`(Tailscale) → 브라우저 `http://localhost:3000`(창을 닫으면 터널 종료). Google 계정으로도 로그인할 수 있다([설정](observability/grafana/README-google-login.md)).
  Tailscale이 안 될 때만 `JECT_SSH_ARGS="-N -L 3000:127.0.0.1:3000" OCI_PROFILE=JECT bash access/ject-ssh.sh seongju dev`(Bastion).
  관리자 비밀번호: 개발 VM `sudo cat /srv/ject/secrets/grafana_admin_password`(사용자 `admin`). 팀원 계정은 사람마다 따로 만든다.
- 대시보드(상단 링크로 서로 이동, 추적 검색은 개발 Tempo):
  - 「JECT 개요」: 한눈에 보기(서버 수집·공인 주소·인증서·백업·복원 시험·울리는 경보), 서버 자원, 백업·복원, 공인 주소 시험, Redis, 관측 도구(접힘).
  - 「JECT 앱」: 앱 상태·버전, Nginx 접근 로그 기준 요청·4xx/5xx·p95·많이 들어온 경로, 개발 FE, 운영 스모크 앱, Spring Boot(HTTP·JVM·Hikari). 운영 Spring Boot 지표는 첫 운영 배포 전까지 비어 있다.
  - 「JECT 로그」: 서비스별 줄 수, 오류로 보이는 로그(관측 도구 제외), Nginx 상태 코드, 로그 수준(앱 JSON 로그), 로그 본문, systemd 작업.
  규칙·대시보드는 `observability/grafana/generate.py`로 생성하고, 해당 파일만 백업·교체한 뒤 Grafana를 재시작한다(대시보드만 바꿀 때는 `POST /api/admin/provisioning/dashboards/reload`로 충분). 기존 서버에 `install-role.sh`를 다시 실행하면 선택 수신처·대시보드·Alloy 설정이 지워질 수 있으므로 관측 변경에 사용하지 않는다.
- 알림 규칙 48개(기본 41개, 선택 7개: Redis 4·개발 FE 1·release 1·팀 Grafana 1). 기본 규칙의 예: 서버 지표 끊김·디스크 80/90%·메모리 15%·CPU 85%, 백업 실패·2시간 30분 성공 없음·복원 시험 실패, 접속 기록 업로드 26시간 성공 없음, 공인 주소 실패·인증서 14일,
  앱 지표 끊김·5xx 5%·p95 1초·DB 커넥션 대기·운영 오류 로그, 관측도구 누락·지표 전송 실패·로그 폐기·복원 시험 오래됨. OCI 알람: VM 응답 없음(5분)·메모리 90%(10분).
- 설치 순서(개발 VM): `setup-secrets.sh obs` → `PROBE_PROD_URL=… PROBE_DEV_URL=… setup-secrets.sh obs-env dev dev <개발 IP>` →
  `/etc/ject/alert-relay.env`에 `ALERT_TOPIC_ID=$(tofu output -raw alert_topic_id)` → `docker compose -p ject-obs -f obs.yaml --env-file /etc/ject/host.env up -d` →
  `systemctl enable --now ject-alert-relay` → `docker compose -p ject-agent -f agent.yaml --env-file /etc/ject/obs.env up -d`.
  운영 VM: 개발 VM의 `obs_push_password`를 표준입력으로 `setup-secrets.sh obs-push` → `obs-env <prod-app|prod-data> prod <개발 IP>` → `ject-agent` 기동.
- 알림 경로 시험: 개발 VM에서 `curl -X POST http://127.0.0.1:9095/test` → 시험 메일 1통.

## 로컬 검증

```sh
colima start --cpu 2 --memory 3
colima ssh -- sudo bash "$PWD/infra/tests/local-e2e.sh"
colima ssh -- sudo bash "$PWD/infra/tests/local-wal-e2e.sh"
```
OCI 대신 `tests/fake-oci.py`를 쓰므로, 실제 버킷·인스턴스 주체 권한은 서버에서 따로 검증한다.
모니터링: `colima ssh -- sudo bash "$PWD/infra/tests/local-obs-e2e.sh"`(중계기는 DRY_RUN — 실제 OCI 발행은 서버에서 확인).

## 선택 기능과 적용 경계

- [Redis 지표 수집](observability/redis-README.md): 앱 계정과 축출 정책을 유지하고 제한된 전용 관측 계정·Alloy overlay를 추가한다. 선택 경보 4개는 별도로 생성한다.
- [Discord 팀 알림](observability/grafana/README-alert-contact.md): 기존 이메일 수신처에 보호된 웹후크 receiver를 추가한다. 공개 저장소에는 실제 URL을 저장하지 않는다.
- [개발 추적 수집](observability/otel/README.md): 전용1GiB 저장공간·내부 격리·자원 제한을 갖춘 추적 저장소다. 저장소는 개발 VM에만 있다. 개발 BE는 OTel Java agent로 연결했고, 운영 BE는 첫 배포부터 obs-gateway를 거쳐 보낸다.
- 복원 시험은 체크섬·manifest를 검증하고 원 소유권·역할·권한을 복원한다. 테이블별 행 수 비교 성공은 실제 업무 시나리오 복구 검증을 대신하지 않는다.

```sh
python3 -B -m unittest discover -s infra/tests -p 'test_*.py'
```

위 명령은 저장소 루트 기준의 집중 회귀시험이다. Docker 통합시험과 실서버 수신·복원 검증은 각 기능 문서의 별도 절차를 따른다.

### FE 이미지 저장소를 별도로 허용하기

BE와 FE 이미지의 게시 조직이 다르면 `/etc/ject/deploy.conf`에 `ALLOWED_FE_IMAGE_REPOSITORY=ghcr.io/<조직>/<FE 이미지>`를 지정한다. 이 값은 FE 신규 배포에서 저장소 이름 전체가 일치해야 통과하며, 기존 `ALLOWED_IMAGE_PREFIX`와 BE 배포 범위는 유지한다. 태그가 붙어 있어도 digest 고정은 필수다. 설정하지 않으면 기존 prefix 검사를 사용한다.

서버에 이 설정을 적용하기 전에 새 이미지의 출처·digest·기동 검증과 레지스트리 pull 권한을 확인한다. 이미지 허용 설정만으로 FE 라우팅이나 실제 배포가 완료되지는 않는다.
