# 서버 알림 대응 절차

2026-11-07 기준. 담당은 인프라 담당, 앱 오류·배포 계약은 BE/FE 담당과 협의한다. 24시간 당직·응답시간 보장은 합의되지 않았다.

## 알림을 받으면

1. 발생/복구, 대상 환경·호스트, 시작 시각, 지속시간을 확인한다. 미수집을 정상이나 사용량 0으로 해석하지 않는다.
2. 팀은 `https://grafana.billit.kr`(`admin`)로, 관리자 Grafana는 SSH 터널로 접속한다. 접근 절차는 `infra/README.md`를 따른다. 공유 알림에 비밀번호·토큰·사용자 자료·원본 로그를 붙이지 않는다.
3. 아래 읽기 전용 확인부터 한다. 변경은 대상·영향·복구 경로를 정한 뒤 진행한다. 앱 코드 변경·운영 배포·삭제를 알림 수신만으로 승인된 것으로 해석하지 않는다.
4. 복구는 동일 지표 회복, 해당 기능의 실제 동작, 복구 알림 수신을 각각 확인한다. VM Running이나 컨테이너 healthy만으로 업무 복구라고 쓰지 않는다.

## 규칙별 첫 확인

| 알림 | 첫 확인 | 조치 경계 |
|---|---|---|
| 서버 지표 끊김 | 해당 JECT VM 상태, `docker compose -p ject-agent ps`, Alloy/Node Exporter 상태와 수집 경로 | VM 재시작 전에 원인·접속·복구 계획 확인 |
| 디스크 80%/90% | `df -h`, `docker system df`, 승인된 JECT 데이터 경로의 사용량 | 자동 prune·DB/백업 삭제 금지. 실행·롤백 이미지 보존 |
| 가용 메모리/CPU | `free -m`, `docker stats --no-stream`, 최근 배포·백업 시각 | 회수 방지 목적의 부하를 만들지 않음 |
| 앱 지표 끊김 | 앱 컨테이너·metrics endpoint·수집 인증과 경로 | 현재 스모크 앱 지표와 실제 Billit 업무 지표 구분 |
| HTTP 5xx/Nginx 5xx/응답 지연 | 요청량과 오류량, 성공/실패 응답시간, 최근 배포·의존성 | 소량 트래픽 비율만으로 전체 장애 단정 금지 |
| 컨테이너 재시작/메모리/상태 검사 실패 | 해당 VM의 `sudo docker ps`, `sudo docker logs --tail 100 <이름>`, `sudo docker stats --no-stream`, 커널의 메모리 부족 기록 | 재시작 전에 로그를 남긴다. 메모리 상한 변경은 서버 전체 여유를 보고 정함 |
| 컨테이너·DB 지표 멈춤, DB 지표 조회 실패 | `systemctl status ject-host-metrics.timer`, `journalctl -u ject-host-metrics`, DB 컨테이너 상태 | 지표만 멈췄는지 DB가 멈췄는지 먼저 구분 |
| DB 연결 80%/긴 트랜잭션 | `pg_stat_activity`에서 상태·시작 시각·대기 이유 | 연결 강제 종료·DB 재시작은 별도 승인 |
| 추적 유실/끊김 | 개발 VM의 `docker compose -p ject-otel ps`, `journalctl -u ject-otel` | 추적이 없어도 앱은 동작한다. 앱을 재시작하지 않음 |
| 개발 DB 가입 중 회원 정리 오래됨 | `infra/README.md`의 개발 DB pg_cron 설명과 `cron.job_run_details` | 운영 DB와 무관 |
| DB 커넥션 대기 | 앱 pool 지표·DB 연결 수·긴 트랜잭션 | 연결 강제 종료·DB 재시작은 별도 승인 |
| 오류 로그 급증 | 시간대·서비스·오류 유형을 제한해 조회 | 원본 로그를 Discord로 복사하지 않음 |
| 백업 실패/오래됨 | 운영 데이터 VM의 `/srv/ject/backup-status/last.json`, 백업 unit 로그, 객체 manifest | 성공 파일 존재와 복원 가능성은 별도. 복구 절차는 [BACKUP.md](../BACKUP.md). 오래된 백업 임의 삭제 금지 |
| WAL 전송 끊김/못 보낸 WAL/업로드 멈춤 | 운영 앱 VM의 `ject-prod-wal-receiver-1` 로그, `journalctl -u ject-wal-ship`, `/srv/ject/wal` 크기 | DB와 앱은 계속 동작한다. 「WAL 백업 끊김」이면 [BACKUP.md](../BACKUP.md) 「WAL이 끊겼을 때」대로 다시 연결하고 전체 복사본을 받는다 |
| 전체 복사본 오래됨/시점 복구 시험 실패 | 운영 데이터 VM의 `/srv/ject/backup-status/base-last.json`, `pitr-last.json`과 unit 로그 | 고쳐질 때까지 매시 `pg_dump`로만 되돌릴 수 있다(최대 1시간 손실) |
| 접속 기록 업로드 오래됨 | 해당 운영 서버의 `journalctl -u ject-access-log-ship`, timer, textfile 지표, 버킷의 최신 날짜 | 빠진 날짜는 `ject-access-log-ship <날짜>`로 다시 올림. 올라간 파일은 덮어쓰거나 지우지 않음 |
| 복원 실행 오래됨/지표 누락 | prod-data의 timer·restore-last.json·textfile 수집 확인. 8일 초과·누락·미래 시각·180초 이상 오래된 표본 감시 | 최근 실행만으로 성공 판정 금지, 운영 DB 복원 금지 |
| Grafana·개발 서버 응답 없음(`ject-obs-watch`) | 개발 VM 접속, `docker ps`의 `ject-obs-*`, OCI 콘솔 인스턴스 상태 | 이 알림은 Grafana 밖에서 온다. 그동안 다른 Grafana 경보는 오지 않았을 수 있으니 복구 뒤 대시보드로 빈 구간을 확인 |
| OCI 알람(`ject-oci-alarm-watch`) | OCI 콘솔의 알람·인스턴스 상태, 해당 서버 접속 | 같은 알람이 메일로도 온다. 서버 응답 없음이면 재시작 전에 원인과 복구 계획 확인 |
| 관측 구성요소 중단 | 개발 VM의 Grafana·Loki·Prometheus 상태와 수집 시각 확인 | Grafana 전체 중단은 자기 경보로 발송 불가. OCI 독립 알람 확인 |
| 지표 전송 실패/로그 폐기 | Alloy 전송 오류·수신측 용량·연결·큐를 제한된 시간대로 조회 | 원본 민감 로그 공유 금지. 손실한 로그가 자동 복구된다고 가정하지 않음 |
| 복원 시험 실패 | 격리 복원 결과·실패 단계·globals 복원·행 수 검증 | 운영 DB에 복원 금지. 실패 결과를 성공으로 덮어쓰지 않음 |
| 공인 주소 접속 실패 | DNS·TLS·gateway·내부 ready를 순서대로 확인 | 내부 ready만으로 외부 사용자 경로 정상 단정 금지 |
| 인증서 만료 | 실제 인증서 만료일·갱신 unit 결과 | 도메인 변경·포트 개방은 별도 대상 검토 |
| Redis 관측(선택 구성) | redis_up·수집 freshness·maxmemory·사용량 확인 | 앱 키 읽기·삭제 금지. 축출 정책 변경은 BE 합의 후 |

## 알림 경로와 사각지대

- 실제 적용 확인: Grafana 13.2.4, 기본 41개와 선택 7개(Redis 4·개발 FE 1·release 1·팀 Grafana 1)로 규칙 48개(2026-12-22 확인), 이메일 relay·Discord receiver2개. 각 운영 규칙 자체의 실장애 발동 시험까지 완료한 것은 아니다.
- 기존 경로는 Grafana → 개발 VM relay → OCI Notifications → 이메일이다.
- Discord 공식 integration을 병행한다. 11/07 별도 합성규칙의 발생·복구 메시지를 팀 서버상태 채널에서 모두 확인하고 임시규칙은 제거했다. 메시지의 localhost Grafana 링크는 관리자 SSH 터널을 연 상태에서 사용한다.
- 개발 VM/Grafana가 멈추면 위 경로가 멈춘다. OCI 직접 VM 알람 → ACTIVE 이메일 구독이 별도 경로다.
- 이 경우를 Discord로도 알리려고 `ject-obs-watch.timer`(2분마다)를 둔다. 개발 VM에서는 Grafana(`127.0.0.1:3000/api/health`)를, 운영 앱 VM에서는 개발 VM의 관측 입구(사설 IP 9090)를 확인한다.
  연속 3번(약 6분) 실패하면 「… 응답 없음」을 보내고, 계속되면 4시간마다 다시, 돌아오면 해소를 보낸다. Grafana를 거치지 않고 웹후크로 직접 보낸다.
  설정은 각 서버의 `/etc/ject/obs-watch.env`(`WATCH_NAME`, `WATCH_URL`, `WATCH_OK`), 웹후크는 `/srv/ject/secrets/discord_webhook`(root, 0600). 확인: `journalctl -u ject-obs-watch -n 5`.
- OCI Notifications는 Discord로 직접 보내지 못한다(2026-11-26 확인: Slack 구독은 `hooks.slack.com` 주소만 받고, 알람 하나에 주제를 하나만 붙일 수 있다).
  그래서 운영 앱 VM의 `ject-oci-alarm-watch.timer`(2분마다)가 인스턴스 권한(`read alarms`)으로 알람 상태를 읽어, 울리기 시작한 알람과 해소된 알람을 Discord로 한 번씩 보낸다. Grafana가 죽어 있어도 동작한다.
  개발 VM이 죽으면 `ject-obs-watch`와 이 알림이 둘 다 온다. 운영 앱 VM 자신이 죽은 경우는 개발 VM의 Grafana 경보 「서버 지표 끊김」이 맡는다. 확인: `journalctl -u ject-oci-alarm-watch -n 5`, 상태 `/var/lib/ject/oci-alarm-watch.json`.
- 이메일 구독 생성, ACTIVE, 시험 발송 API 성공, 실제 수신은 각각 다른 검증 단계다.

## 안전한 검증 순서

테스트 표시 메시지 → 합성 규칙 발동 → 대상별 수신 → 합성 규칙 해제 → 복구 수신 → 합성 설정 제거 및 기존 설정 대조. 운영 VM/DB를 고장 내거나 사용자 자료로 시험하지 않는다. 실패 시 원래 설정 사본으로 되돌리고 기존 메일 경로부터 재확인한다.

## 사건 기록 양식

사건/기간 · 영향(미확인 포함) · 탐지/대응/복구 시간선과 근거 · 직접 원인/기여 조건 · 개선 조치/담당 역할/기한/검증 조건 · 남은 위험. 개인 책임 추궁이나 관측되지 않은 성과를 적지 않는다.

## 참고

- [Google SRE monitoring](https://sre.google/sre-book/monitoring-distributed-systems/)
- [Prometheus alerting](https://prometheus.io/docs/practices/alerting/)
- [Grafana Discord](https://grafana.com/docs/grafana/latest/alerting/configure-notifications/manage-contact-points/integrations/configure-discord/)
- [Google SRE postmortem](https://sre.google/workbook/postmortem-culture/)

이 문서는 위 원칙을 현재 구성에 맞춰 재구성했다. 모든 대응 절차의 실전 검증 완료를 뜻하지 않는다.

## 개발 FE HTTPS 감시 (배포 후 선택 적용)

BE `/readyz`가 성공해도 FE가 정상이라는 뜻은 아니다. 개발 FE를 배포한 뒤에만 다음 구성을 함께 설치한다.

- `alloy/fe.alloy.example` → 개발 VM의 `/etc/ject/alloy/fe.alloy`.
- `/etc/ject/obs.env`의 `PROBE_DEV_FE_URL` → 실제 개발 HTTPS `/healthz` 주소. `compose/agent.yaml`의 동일 환경변수 전달도 필요하다.
- `grafana/fe-alerts.py`가 출력하는 JSON → `/etc/ject/grafana/provisioning/alerting/fe-rules.yaml`.

기존 Alloy 설정과 함께 validate한 뒤 수집기만 갱신한다. FE·BE 컨테이너는 재시작하지 않는다. 새 지표의 `job=integrations/blackbox/dev-fe`, `host=dev`, `target=dev-fe`와 `probe_success=1`을 확인하고 Grafana alerting provisioning을 reload한다.

검사는 매분 HTTPS 200, 리디렉션 없음, `ok` 본문을 요구한다. 실패·지표 누락·180초 이상 오래된 표본이 3분 지속되면 기존 팀 장애 경로로 알린다. FE 컨테이너 상태와 웹 라우팅을 먼저 확인한다. 이 검사는 로그인·업로드·정산 업무 E2E가 아니다.

FE를 아직 배포하지 않은 환경에는 이 파일과 경보를 설치하지 않는다. 제거할 때는 해당 경보 UID `ject-fe-probe-fail`도 명시적으로 제거하고, 다른 관측 규칙은 보존한다. [응답 본문 검사 공식 설정](https://github.com/prometheus/blackbox_exporter/blob/master/CONFIGURATION.md).

### 운영 FE 첫 배포 때

운영 FE 배포 전에는 아래 파일을 설치하지 않는다. 첫 배포 후 `https://billit.kr/healthz`가 리디렉션 없이 200과 본문 `ok`를 반환하는지 확인한다. 개발 VM에만 `alloy/prod-fe.alloy.example`을 `/etc/ject/alloy/prod-fe.alloy`로 추가하고 기존 설정과 함께 검증한 뒤 Alloy를 다시 읽힌다. 개발 FE 설정은 유지한다.

`grafana/generate.py`의 `ject-nginx-5xx` 식에서 `(vhost =~ "dev[.].*" or path =~ "/api/.*")` 조건을 지우고 규칙을 다시 생성해, 운영 웹 경로의 5xx도 세게 한다.

`probe_success{host="dev",target="prod-fe",job="integrations/blackbox/prod-fe"} == 1`을 확인한 뒤 `python3 grafana/fe-alerts.py --environment prod`의 출력을 관리자 Grafana 경보 디렉터리의 `prod-fe-rules.yaml`로 설치하고 경보 설정을 다시 읽힌다. 운영 FE 경보 UID는 `ject-prod-fe-probe-fail`이다. 되돌릴 때는 이 UID와 운영 FE 전용 파일만 제거한다.

## release 환경 감시

release 시험 환경([README](../README.md#release-환경))은 평소 꺼 두므로, 켜져 있을 때만 접속 실패를 알린다.

- `alloy/release.alloy.example` → 개발 VM의 `/etc/ject/alloy/release.alloy`.
- `/etc/ject/obs.env`의 `PROBE_RELEASE_URL` → release HTTPS `/readyz` 주소. `compose/agent.yaml`이 같은 환경변수를 Alloy에 넘긴다.
- `grafana/release-alerts.py`가 출력하는 JSON → `/etc/ject/grafana/provisioning/alerting/release-rules.yaml`.

`ject-release`가 켤 때 `ject_release_enabled 1`, 끌 때 `0`을 `/var/lib/ject/textfile/ject_release.prom`에 쓴다. 경보 값은 「검사 성공(180초 이내 표본) + 꺼짐」이라 켜져 있고 검사가 실패하거나 표본이 없을 때만 0이 된다. 0이 3분 이어지면 `ject-release-probe-fail`(warning)을 보낸다.

2026-12-02 개발 VM에서 켜짐·정상 1, `release-be` 중지 뒤 0, 끈 뒤 1을 확인했고, 3분 전에 되돌려 실제 경보는 보내지 않았다. 제거할 때는 Alloy 파일, `PROBE_RELEASE_URL`, 경보 UID `ject-release-probe-fail`을 함께 지운다.

### 팀 Grafana 비로그인 차단·인증서

개발 VM의 기존 Alloy가 60초마다 팀 Grafana의 `/api/user`에 인증 정보 없이 GET을 보낸다. 정상은 인증서 검증 성공과 리다이렉트 없는 401이다. 200이면 비로그인 접근 허용 여부부터 확인한다. 3xx·5xx·TLS 실패도 비정상이다. 지표가 180초 이상 갱신되지 않으면 실패로 계산하고, 실패가 3분 지속되면 관리자 Grafana에서 경보를 보낸다. 인증서의 남은 기간은 기존 `ject-cert-expiry`(14일 미만)로 감시한다. 이 검사는 Google 로그인이나 팀원의 대시보드 권한을 확인하지 않는다.

- 개발 VM에만 `alloy/team-grafana.alloy.example`을 `/etc/ject/alloy/team-grafana.alloy`로 설치하고 Alloy를 다시 읽힌다. 관리자 Prometheus에서 `probe_success{target="team-grafana"} == 1` 및 `probe_ssl_earliest_cert_expiry{target="team-grafana"} > time()`가 모두 나온 뒤 경보를 설치한다.
- `python3 grafana/team-grafana-alerts.py`의 출력을 관리자 Grafana의 `/etc/ject/grafana/provisioning/alerting/team-grafana-rules.yaml`로 설치하고 경보 프로비저닝을 다시 읽힌다. 팀 열람용 Grafana에는 설치하지 않는다.
- 되돌릴 때는 해당 경보 파일을 `{"apiVersion":1,"deleteRules":[{"orgId":1,"uid":"ject-team-grafana-probe-fail"}]}`로 바꿔 다시 읽히고 경보가 사라진 뒤 파일을 제거한다. 이어서 추가한 Alloy 파일만 제거하고 다시 읽힌다.

## 서버 이상 화면과 경보

Grafana 「JECT 서버 이상」(`/d/ject-health`, 관리자·BE)은 요청 오류만 봐서는 드러나지 않는 실패를 모은다. 경고·오류 이벤트, 요청을 거절한 이유, 외부 서비스 호출, 예약 작업, 대기열 순서로 읽는다.

| 경보 UID | 울리는 조건 | 먼저 볼 것 |
| --- | --- | --- |
| `ject-be-error-event` | 개발·운영 BE의 error 로그가 이벤트별로 10분에 1건 이상 | 같은 화면의 원본 로그 |
| `ject-scheduled-task-failed` | 예약 작업이 오류로 끝남 | 같은 시각의 오류 로그 |
| `ject-oom-kill` | 서버가 메모리 부족으로 프로그램을 강제 종료 | `sudo journalctl -k --since -1h` |

warn 로그(환율 조회 실패, 영수증 인식 실패 등)는 화면에만 나오고 경보를 보내지 않는다. `release` 환경의 오류도 보내지 않는다.

## 앱 활동 기록과 테스트 감시

개발 VM의 `ject-demo-watch.service`가 항상 돌면서 앱에서 일어난 동작을 저장하고 오류(🔴)를 Discord로 알린다.
사람들이 앱을 써 보는 동안에는 끝나는 시각을 정해 테스트 감시를 켠다. 설명이 필요한 상황(🟡)과 AI 분석이 더해지고, 끝나면 요약을 보낸 뒤 평소 상태로 돌아간다.

```sh
systemctl status ject-demo-watch                                 # 상시 감시 상태
sudo /opt/ject/bin/ject-demo-watch --until <YYYY-MM-DDTHH:MM>      # 테스트 감시 켜기
sudo /opt/ject/bin/ject-demo-watch --until now                   # 바로 끝내기
sudo /opt/ject/bin/ject-demo-watch --replay 24 --save            # 서비스가 50분 넘게 꺼져 있었을 때 지난 24시간 채우기. AI 분석까지 하려면 --ai
```

- 알림은 전용 Discord 웹후크(`/srv/ject/secrets/demo_watch_discord_webhook`)로 보낸다. 서버 경보 채널과 다르다.
- 테스트 감시 중에는 문제마다 Claude가 로그로 원인과 할 일을 쓴다(키 `/srv/ject/secrets/demo_watch_anthropic_key`). 판단 기준은 켤 때 `/srv/ject/billit-docs`에 받는 팀 문서 저장소의 정책서·용어집·해당 API 스펙이다. 추정이 섞일 수 있다. 실패하면 정해 둔 설명만 보낸다.
- Grafana 「JECT 앱 활동·문제」(`/d/ject-issues`)에서 AI 설명과 앱 활동 기록을 본다. 두 기록은 Loki에 90일, 원본 로그는 7일 남는다.
- 개발 서버 전용이다. 운영에 쓰려면 개인정보 정책서의 로그 보관 기간과 국외 전송부터 정한다.
- 앱이 서버에 요청하지 않고 죽거나 화면이 깨진 문제는 여기에 안 잡힌다. 앱의 Sentry에서 본다(오류 분석에 동의한 사용자만).
