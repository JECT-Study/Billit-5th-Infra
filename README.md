# Billit-5th-Infra

해외여행 공동 비용 정산 서비스 **billit(빌릿)** 의 서버, 배포, 백업, 관측을 관리하는 저장소입니다.
OCI(Oracle Cloud Infrastructure) 무료 한도 안의 ARM64 서버 3대로 운영 환경과 개발 환경을 나눠 돌립니다.

![Billit 인프라 전체 구조](docs/images/architecture.svg)

> **2026-12-23 기준** 개발 환경은 자동 배포로 사용 중입니다. 운영 환경은 BE를 처음 배포했고 FE는 첫 배포 전입니다.

영역마다 요약을 적었습니다. **자세히 보기**를 누르면 내용이 펼쳐집니다.

## 서버와 네트워크

1 OCPU·6GB 서버 3대를 운영 앱, 운영 데이터, 개발·관측으로 나눴습니다. 인터넷에는 운영 앱 서버의 80, 443번만 엽니다.

<details>
<summary><b>자세히 보기</b></summary>

### 서버

| 서버 | 서브넷 | 돌아가는 것 | 다른 곳에 여는 포트 |
| --- | --- | --- | --- |
| `ject-prod-app` | 공개 `10.20.1.0/24`, 예약 공인 IP | Nginx, Certbot, 운영 BE·FE, WAL 수신과 업로드 | 80, 443(인터넷) |
| `ject-prod-data` | 사설 `10.20.2.0/24` | 운영 PostgreSQL, Redis, 백업 타이머 | 5432, 6379(운영 앱 서버만) |
| `ject-dev` | 사설 `10.20.3.0/24` | 개발 BE·FE·DB·Redis, 관측 도구, release 시험 환경 | 8080(운영 앱 서버만), 9090·3100(운영 서버 2대만) |

세 서버 모두 1 OCPU, 메모리 6GB, 부트 볼륨 50GB입니다. `ject-dev`는 접속할 때 쓰는 이름이고, OCI와 서버 안의 이름은 `ject-dev-obs`입니다. 서버마다 수집 agent(`ject-agent`: Alloy, Node Exporter)가 함께 돕니다.

### 네트워크

- VCN `10.20.0.0/16`을 공개, 운영 데이터, 개발 서브넷으로 나눴습니다. 사설 서브넷에는 공인 IP를 붙일 수 없습니다.
- 공개 서브넷은 Internet Gateway를 씁니다. 사설 서브넷은 밖으로 나갈 때만 NAT Gateway를 쓰고, Object Storage는 Service Gateway로 OCI 내부망에서 접근합니다.
- 방화벽은 역할별 NSG(Network Security Group)입니다. IP 대역 대신 **NSG를 출발지로 지정**해 서버 IP가 바뀌어도 규칙이 유지됩니다.
- SSH 22번은 OCI Bastion의 내부 IP 하나에만 열었습니다. 사람은 Tailscale로 들어오므로 추가로 여는 포트가 없습니다.

| 받는 서버 | 포트 | 허용한 출발지 |
| --- | --- | --- |
| 운영 앱 | 80, 443 | 인터넷 |
| 운영 데이터 | 5432, 6379 | 운영 앱 NSG |
| 개발 | 8080 | 운영 앱 NSG |
| 개발 | 9090(metrics 쓰기), 3100(logs·traces 쓰기) | 운영 앱·운영 데이터 NSG |
| 전체 | 22 | Bastion 내부 IP `/32` |

### Infrastructure as Code

[`infra/oci/`](infra/oci)의 OpenTofu 코드가 VCN, 서브넷, 게이트웨이, NSG, Bastion, 서버, 예약 공인 IP, 버킷, IAM 정책, 알람을 만듭니다.

- 서버와 공인 IP에는 `prevent_destroy`를 걸어 실수로 지우지 못하게 했습니다. 부트 볼륨도 서버를 지울 때 남깁니다.
- State 파일은 저장소에 올리지 않고, versioning을 켠 비공개 버킷에 사본을 둡니다.
- 서버 안의 설정은 두 단계입니다. cloud-init은 관리자 계정만 만들고, [`bootstrap-host.sh`](infra/scripts/bootstrap-host.sh)와 [`install-role.sh`](infra/scripts/install-role.sh)가 Docker, 로그 보관 기간, 보안 업데이트, 역할별 스크립트를 설치합니다. 두 스크립트는 여러 번 실행해도 결과가 같습니다(idempotent).
- Docker는 `live-restore`를 켜서 데몬을 재시작해도 컨테이너가 계속 돕니다. 앱, Nginx, DB, Redis와 Grafana의 로그 원본은 systemd journal에 저장하고 7일 안에 지웁니다. 개인정보가 없는 수집 도구와 WAL 수신기의 로그는 10MB 파일 3개까지 남깁니다.

### 버킷

모두 비공개이며, 서버는 저장된 키 대신 instance principal 권한으로 접근합니다. 앱의 업로드만 S3 호환 키를 씁니다.

| 버킷 | 내용 | 특징 |
| --- | --- | --- |
| `ject-db-backups` | 운영 DB 백업 | 운영 데이터 서버는 올리기와 읽기, 운영 앱 서버는 WAL 올리기만 가능, 7일 뒤 자동 삭제 |
| `ject-access-logs` | 운영 서버 접속 기록 | 서버는 새 파일 생성만 가능, 365일 뒤 자동 삭제 |
| `ject-prod-uploads`, `ject-dev-uploads` | 앱 업로드 파일 | 환경별 전용 계정 |
| `ject-tfstate` | OpenTofu state 사본 | versioning |

</details>

## 요청이 지나가는 길

모든 공개 주소는 운영 앱 서버의 Nginx로 들어와 주소와 경로에 따라 BE, FE, 개발 서버로 나뉩니다.

<details>
<summary><b>자세히 보기</b></summary>

모든 공개 주소는 운영 앱 서버의 Nginx로 들어옵니다. 개발 서버에는 공인 IP가 없어 운영 Nginx가 내부망으로 넘겨줍니다.

| 주소 | 가는 곳 |
| --- | --- |
| `billit.kr` | 운영 Nginx, 운영 BE·FE |
| `dev.billit.kr` | 운영 Nginx, 개발 게이트웨이(8080), 개발 BE·FE |
| `release.billit.kr` | 운영 Nginx, 개발 게이트웨이, release BE. 꺼져 있으면 503 |
| `grafana.billit.kr` | 운영 Nginx, 개발 게이트웨이, 팀 Grafana |

한 주소 안에서는 경로로 나눕니다. `/api/`와 `/readyz`는 BE(`be:8080`), 나머지는 FE(`fe:3000`)가 받습니다.

**Nginx가 하는 일** ([`render-nginx.sh`](infra/scripts/render-nginx.sh), [`nginx.conf`](infra/nginx/nginx.conf))

- **TLS termination:** TLS 1.2와 1.3만 받고 HSTS를 보냅니다. HTTP 요청은 HTTPS로 돌립니다.
- **관리 경로 차단:** `/actuator`, `/metrics`, `/prometheus`는 밖에서 404입니다. API 문서(Swagger)는 개발에서만 Basic 인증으로 열고 운영에서는 막습니다.
- **Request limit:** 본문은 15MB까지 받습니다. 영수증 인식 경로만 16MB이고 동시에 4건까지 처리합니다. 넘으면 앱과 같은 형식의 503 JSON을 돌려줍니다. 영수증 이미지는 디스크 임시 파일 없이 메모리로만 넘깁니다.
- **로그:** JSON 한 줄로 남기고 쿼리 문자열과 접속 IP는 넣지 않습니다. 팀 Grafana 로그인 시도만 예외로 IP를 남기며, Loki로 보낼 때는 masking합니다. 요청마다 correlation ID(`X-Request-Id`)를 만들어 BE로 넘기므로 Nginx 로그와 BE 로그를 이어 볼 수 있습니다.
- **안전한 설정 교체:** 새 설정을 만든 뒤 `nginx -t`가 실패하면 이전 파일로 되돌립니다.

**인증서** ([`ject-cert`](infra/scripts/ject-cert))는 Let's Encrypt에서 HTTP-01 challenge로 받습니다. 하루 두 번 확인해 만료 30일 이내면 갱신하고, 갱신됐을 때만 Nginx를 reload합니다. 만료가 14일 안으로 다가오면 경보가 옵니다. 주소를 바꿀 때는 [`ject-domain`](infra/scripts/ject-domain)이 발급 시험, 전환, 앱 설정 변경을 처리하고 옛 주소도 계속 받습니다.

</details>

## CI/CD

GitHub Actions가 ARM64 이미지를 만들어 개발에 자동 배포합니다. 운영에는 개발에서 검증한 이미지를 사람이 승격합니다.

<details>
<summary><b>자세히 보기</b></summary>

공통 빌드·배포 workflow는 이 저장소에 있고, 앱 저장소는 `workflow_call`로 불러 씁니다(reusable workflow). 앱 저장소는 workflow를 **커밋 SHA로 고정**하므로 이 저장소가 바뀌어도 앱 배포가 갑자기 달라지지 않습니다.

```mermaid
sequenceDiagram
    autonumber
    participant A as GitHub Actions
    participant R as GHCR
    participant B as OCI Bastion
    participant S as 배포 대상 서버
    participant N as Nginx와 앱

    Note over A: develop에 머지
    A->>A: lint, test
    A->>R: ARM64 이미지 빌드, 업로드
    R-->>A: 이미지 digest
    A->>A: 아직 최신 커밋인지 확인
    A->>B: 임시 키로 30분짜리 세션 생성
    A->>S: 세션을 통해 deploy 계정으로 SSH
    S->>S: 명령 검사(ject-deploy-gate), 배포 잠금
    S->>R: 이번 실행의 토큰으로 이미지 받기
    S->>N: Rolling update, health check
    N-->>S: 준비 완료
    S-->>A: 결과
    A->>A: 커밋에 ject/dev-verified와 digest 기록
    A->>B: 세션 삭제
```

그림은 BE의 개발 배포입니다. FE는 웹 관련 파일이 바뀔 때만 돌고, 최신 커밋 확인 단계가 없습니다.

### 빌드 ([`build-arm64.yml`](.github/workflows/build-arm64.yml))

- 서버가 ARM64라서 ARM64 runner에서 바로 빌드합니다. x86 runner를 쓰면 QEMU로 emulation합니다.
- 이미지는 `sha-<커밋>` 태그로 올리지만 배포에는 태그 대신 `@sha256:...` digest만 씁니다. 태그는 다른 이미지로 바뀔 수 있고 digest는 바뀌지 않습니다.
- BE 이미지는 multi-stage build로 JRE만 담고 non-root 사용자로 돌며, base image도 digest로 고정했습니다.
- 이미지를 만드는 외부 action은 tag 대신 commit SHA로 고정해, 누가 tag를 바꿔도 다른 코드가 실행되지 않습니다.

### 배포 ([`deploy-via-bastion.yml`](.github/workflows/deploy-via-bastion.yml))

- 서버 22번을 열지 않으려고 OCI Bastion의 port forwarding 세션을 씁니다. 세션 키는 실행할 때마다 새로 만들고 끝나면 세션을 지웁니다.
- 이미지의 `revision` 라벨이 배포할 커밋과 같은지 확인합니다.
- 서버의 `deploy` 계정은 셸을 쓸 수 없습니다. SSH forced command인 [`ject-deploy-gate`](infra/scripts/ject-deploy-gate)가 `deploy`, `rollback`, `status`만 통과시킵니다. 키는 환경마다 다르고 Bastion에서 온 접속만 받습니다.
- CI용 OCI 계정도 환경마다 다르며, IAM 정책상 자기 서버로 가는 세션만 만들 수 있습니다.
- 이미지를 받는 토큰은 그 실행에서만 유효하고 서버에 남기지 않습니다.

### 개발과 운영의 차이

| | 개발 | 운영 |
| --- | --- | --- |
| 시작 | `develop` 머지 때 자동 | 사람이 digest와 커밋을 넣고 실행 |
| 조건 | lint, test 통과 | 같은 digest에 `ject/dev-verified` 기록이 있어야 함 |
| 이미지 | 새로 빌드 | 개발에서 확인한 이미지를 그대로 사용 |

운영에서는 이미지를 다시 빌드하지 않습니다(build once, deploy many). 개발에서 검증한 것과 운영에 나가는 것이 바이트 단위로 같습니다.

연결 방법과 필요한 비밀값은 [앱 배포 연결](infra/github-workflows/README.md)에 있습니다.

</details>

## Zero-downtime 배포

예비 앱(standby)을 먼저 켜는 rolling update입니다. 실패하면 이전 버전으로 자동 복구합니다. 개발 서버에서 배포하는 동안 보낸 요청 3,676건이 모두 성공했고 가장 느린 응답은 0.56초였습니다.

<details>
<summary><b>자세히 보기</b></summary>

[`ject-deploy`](infra/scripts/ject-deploy)는 새 버전의 **standby(예비 앱)** 를 먼저 켜서 요청을 받게 한 뒤 본 앱을 바꾸고, 마지막에 standby를 지웁니다.
새 것을 먼저 늘리고 옛 것을 줄이는 **surge 방식 rolling update**이며, Kubernetes의 `maxSurge: 1`, `maxUnavailable: 0`과 같은 생각입니다.

![무중단 교체 순서](docs/images/zero-downtime.svg)

### 단계별로 하는 일

1. **사전 확인.** 환경별 잠금을 잡아 배포를 한 번에 하나만 실행합니다. 다른 배포가 있으면 최대 10분 기다립니다. digest 형식, 허용한 이미지 저장소, 디스크 여유 15%를 확인하고 이미지를 받습니다.
2. **standby를 켭니다.** `be-standby`는 본 앱과 같은 네트워크 이름 `be`를 함께 씁니다. 켜지는 즉시 Nginx의 upstream이 되므로, warm-up하는 동안 `iptables`로 컨테이너 밖에서 오는 8080 연결을 거절합니다.
3. **Warm-up합니다.** 서버 안에서만 `/readyz`와 인증이 필요한 경로를 불러 JVM을 데웁니다. 1초 안의 응답이 5번 이어지면 8080을 엽니다.
4. **함께 받습니다.** Nginx는 `be`의 주소를 10초 동안 기억합니다. 새 주소를 알 때까지 12초 기다립니다.
5. **본 앱을 바꿉니다.** 이전 본 앱은 최대 30초 동안 처리 중인 요청을 끝내고 내려갑니다(graceful shutdown). 새 본 앱도 2, 3번처럼 warm-up한 뒤 엽니다. 그동안은 standby가 모든 요청을 받습니다.
6. **확인하고 정리합니다.** 컨테이너 health check, gateway에서 앱으로 직접 요청, Nginx를 거친 요청을 모두 통과하면 30초 뒤 standby를 지웁니다.

FE도 같은 순서로 바꿉니다. 켜자마자 빠르게 응답하므로 warm-up과 포트 닫기는 하지 않습니다.

### 요청이 끊기지 않는 이유

| 문제 | 해결 |
| --- | --- |
| Nginx가 옛 컨테이너 주소를 기억함 | 요청 대상을 변수로 두고 Docker DNS를 10초마다 다시 조회 |
| 사라진 주소에 연결하느라 기다림 | `proxy_connect_timeout 500ms`, 실패하면 다른 주소로 다시 보냄 |
| 갓 켠 BE의 첫 응답이 6초 넘게 걸림(cold start) | warm-up 뒤에만 포트를 엶 |
| 서버의 CPU가 1개라 켜지는 앱이 요청 받는 앱을 느리게 함 | 켜지는 앱의 `cpu-shares`를 1024에서 256으로 낮췄다가 되돌림 |
| 두 앱이 함께 돌 때 예약 작업이 두 번 실행됨 | standby는 `APP_SCHEDULING_ENABLED=false`로 켬 |

### 실패했을 때

- **standby가 준비되지 않으면** standby만 지웁니다. 이전 버전은 한 번도 멈추지 않습니다.
- **본 앱을 바꾼 뒤 확인에 실패하면** 이전 이미지로 자동 복구합니다.
- **나중에 문제를 발견하면** `ject-deploy rollback`으로 직전에 성공한 이미지로 돌아갑니다. rollback으로 버린 이미지와 실패한 이미지는 후보에서 빼므로 rollback을 반복해도 문제 있는 버전으로 돌아가지 않습니다.
- 모든 배포는 시각, 이미지, 실행한 사람, 결과를 `deploy-history.jsonl`에 남깁니다. 최근 성공한 이미지 3개를 서버에 보관합니다.

### 다른 배포 방식과 비교

| 방식 | 내용 | 이 프로젝트 |
| --- | --- | --- |
| Rolling update | 새 버전을 늘리고 옛 버전을 줄이며 차례로 교체 | **사용합니다.** 배포할 때만 standby 한 개를 더 띄웁니다. 잠시 두 버전이 함께 요청을 받습니다. |
| Blue-green | 같은 환경 두 벌을 두고 트래픽을 한 번에 전환 | **쓰지 않습니다.** 서버당 메모리가 6GB라 두 벌을 계속 켜 둘 수 없습니다. 새 버전을 확인한 뒤에만 요청을 받게 하는 점은 가져왔습니다. |
| Canary | 일부 요청만 새 버전에 보내고 metrics를 비교하며 늘림 | **쓰지 않습니다.** 요청이 적어 5%만 나누면 오류율을 비교할 만큼 모이지 않습니다. 대신 개발에서 같은 이미지를 먼저 검증하고, health check에 실패하면 자동으로 되돌립니다. |

Canary는 요청이 충분히 늘고 앱 서버가 2대 이상일 때 다시 검토합니다.

### 앱이 지켜야 할 것

- 이미지에 `HEALTHCHECK`가 있고, BE는 8080 포트의 `/readyz`, FE는 3000 포트의 `/healthz`로 준비 상태를 알려야 합니다. 이 응답이 없으면 배포가 실패로 끝나고 이전 버전이 남습니다.
- BE는 `APP_SCHEDULING_ENABLED=false`를 받으면 예약 작업을 끕니다. standby가 같은 작업을 두 번 돌리지 않게 하는 설정입니다.
- 두 버전이 잠시 같은 DB를 씁니다. DB migration(Flyway)은 **이전 버전도 계속 동작하게** 만듭니다(expand and contract). 컬럼을 지우거나 이름을 바꿀 때는 그 컬럼을 쓰지 않는 버전을 먼저 배포합니다.
- 본 앱을 바꾸는 약 2분 동안 시작할 예약 작업은 건너뛰고 다음 시각에 돕니다. 하루 한 번 도는 정리 작업 시각인 03:00~03:55(KST)에는 배포를 피합니다. 자동으로 막지는 않습니다.

### 실측 결과(2026-12-22, 개발 서버)

자동 배포가 도는 동안 외부에서 요청을 계속 보냈습니다.

| 요청 | 실패 | 1초 초과 | 가장 느린 응답 |
| --- | --- | --- | --- |
| 3,676건 | 0건 | 0건 | 0.56초 |

CPU 우선순위를 낮추기 전에는 배포 중 가장 느린 응답이 3.5초였습니다. 개발 서버의 BE 배포는 약 5분 걸립니다. 운영 BE도 같은 스크립트로 배포합니다. 첫 배포는 확인용 앱을 바꾼 것이라, 실제 앱끼리 교체할 때의 무중단은 운영에서 아직 재지 않았습니다.

</details>

## 데이터베이스와 Redis

운영 DB와 Redis는 인터넷에서 닿지 않는 별도 서버에 있고, 운영 앱 서버만 접속합니다.

<details>
<summary><b>자세히 보기</b></summary>

### PostgreSQL

| | 운영 | 개발 |
| --- | --- | --- |
| 버전 | 17.11 | 17.12 + pg_cron |
| 메모리 상한 | 3GB(`shared_buffers` 768MB) | 512MB(`shared_buffers` 128MB) |
| 최대 연결 | 60 | 30 |
| 접근 | 사설 IP, 운영 앱 서버만 | 서버 안(`127.0.0.1`)과 개발 앱 네트워크 |

- 운영 DB는 data checksum을 켜서 디스크 손상을 찾을 수 있게 했습니다. 비밀번호는 `scram-sha-256`으로 저장합니다.
- 앱은 관리자 계정이 아닌 전용 계정으로 접속합니다. 사람은 `ject-db-person`으로 만든 개인별 읽기 계정을 씁니다.
- 운영 로그에는 1초 넘는 slow query, lock 대기, DDL, 접속 기록을 남깁니다. 쿼리 값과 제약 위반 상세에는 사용자 입력이 들어갈 수 있어 남기지 않습니다.
- 개발 DB의 pg_cron은 가입을 끝내지 않은 회원을 매일 03:35(KST)에 지웁니다. 운영에는 보관 기간이 정해진 뒤 넣습니다.

### Redis

캐시로만 씁니다. 운영은 최대 384MB이고 가득 차면 오래 쓰지 않은 키부터 지웁니다(`allkeys-lru`). 1초마다 디스크에 기록하는 AOF를 켜 재시작해도 값이 남습니다. 지워지면 안 되는 값을 넣게 되면 정책부터 바꿔야 합니다.

</details>

## 백업과 복구

매시 dump, 매일 전체 복사본, WAL streaming으로 원하는 시각까지 되돌립니다(PITR). 운영 데이터 서버를 잃었을 때의 목표는 RPO 1분, RTO 4시간입니다.

<details>
<summary><b>자세히 보기</b></summary>

### 목표

| 상황 | RPO(잃을 수 있는 시간) | RTO(되살리는 시간) |
| --- | --- | --- |
| 잘못된 배포나 SQL로 DB가 망가짐 | 사고 직전까지(초 단위) | 1시간 |
| 운영 데이터 서버를 잃음 | 1분 | 4시간 |
| 운영 데이터 서버와 앱 서버를 함께 잃음 | 10분 | 4시간 |
| 춘천 리전 전체 장애 | 보장하지 않음 | 리전이 복구될 때까지 |

### 흐름

```mermaid
flowchart TB
    DB[("운영 PostgreSQL")]
    W["운영 앱 서버<br/>pg_receivewal"]
    BK[("비공개 버킷<br/>7일 보관")]
    DB -- "WAL 실시간 전송" --> W
    W -- "1분마다 압축해 업로드" --> BK
    DB -- "매일 04:20 전체 복사본" --> BK
    DB -- "매시 5분 pg_dump" --> BK
    subgraph restore["사고가 났을 때"]
        T["ject-pg-pitr<br/>임시 DB를 원하는 시각까지 되돌림"] --> P["ject-pg-restore<br/>격리 복원으로 먼저 검증"] --> K["지금 DB의 이름을 바꿔 보존"] --> R["백업 복원, 행 수 비교"]
        R -- 실패 --> X["원래 DB로 되돌림"]
    end
    BK --> T
    BK -- "PITR이 안 되면 dump" --> P
    R -- 성공 --> DB
```

- **PITR:** 매일 받는 전체 복사본에 WAL을 이어 붙여 원하는 시각의 DB를 만듭니다. 실수로 지운 데이터는 지우기 직전 시각으로 되돌립니다.
- **서버를 늘리지 않은 이유:** 원래 있던 운영 앱 서버가 WAL을 받습니다. 비동기라 받는 쪽이 멈춰도 DB 저장은 기다리지 않고, 못 보낸 WAL은 10GB까지만 쌓아 DB 디스크를 지킵니다.
- **Consistency:** dump와 행 수를 같은 snapshot에서 뽑아, 백업 도중 데이터가 바뀌어도 비교가 어긋나지 않습니다.
- **반쯤 올라간 백업 구분:** 모든 파일의 크기를 확인한 뒤 `MANIFEST.json`을 마지막에 올립니다. 이 파일이 없는 백업은 쓰지 않습니다.
- **보관:** 7일이 지나면 버킷의 lifecycle policy가 지웁니다. 서버에는 백업을 지우거나 덮어쓸 권한이 없어, 서버가 침해돼도 지난 백업은 남습니다. PITR로 되돌릴 수 있는 범위는 가장 오래된 전체 복사본부터라 약 6일입니다.
- **Restore test:** 백업 파일이 있다는 것과 복원된다는 것은 다릅니다. 매주 dump를 실제로 복원해 역할, 권한, 데이터를 확인하고, 표식 두 개를 쓴 뒤 그 사이 시각으로 되돌려 PITR도 확인합니다.
- **복원 도구의 안전장치:** 지금 DB를 지우지 않고 이름만 바꿔 둡니다. 복원 중 PostgreSQL이 죽어도 원래 DB로 돌아갑니다.
- **탈퇴 회원:** 복원하면 백업 뒤에 탈퇴한 회원의 정보가 되살아납니다. 복원 도구가 출력한 회원 ID와 복원 시각을 BE 설정에 넣으면, BE가 켜질 때 그 회원들을 다시 탈퇴 처리합니다.

dump가 실패하거나 WAL 전송이 5분 넘게 끊기면 경보가 옵니다. dump가 2시간 30분 동안 성공하지 못하거나 WAL 백업이 완전히 끊기면 긴급 경보가 옵니다.

### Restore drill 결과(2026-12-22)

| 시험 | 결과 | 시간 |
| --- | --- | --- |
| 100만 행 백업, 복원(시험용 VM) | 성공 | 백업 4초, 복원과 검증 10초 |
| 복원 도중 PostgreSQL 강제 종료 | 원래 DB로 자동 복귀 | 20초 |
| 운영 서버의 버킷 백업, 격리 복원(앱 데이터 없음) | 성공 | 백업 26초, 복원 8초 |
| 개발 DB(테이블 25개, 4,953행) 복원 | 행 수, 인덱스, 제약, 함수 일치 | 각 1초 |
| 행을 모두 지운 뒤 지우기 직전 시각으로 PITR(시험용 VM) | 성공, 행 수 일치 | 12초 |
| DB 서버를 잃은 뒤 새 DB에 마지막 WAL까지 복구(시험용 VM) | 종료 직전 저장한 행까지 남음 | 8초 |
| 운영 서버의 PITR 시험(앱 데이터 없음) | 성공 | 116초(대부분 WAL 업로드 대기) |

명령과 전체 절차는 [백업과 복구](infra/BACKUP.md)에 있습니다.

</details>

## Observability

Metrics, logs, traces를 Prometheus, Loki, Tempo에 모아 Grafana에서 봅니다. Metrics는 14일, logs와 traces는 7일 보관합니다.

<details>
<summary><b>자세히 보기</b></summary>

Metrics는 **무엇이 이상한지**, logs는 **무슨 일이 있었는지**, traces는 **어디서 느렸는지**를 알려 줍니다. 세 가지를 개발 서버 한 곳에 모아 Grafana에서 함께 봅니다.

![관측 데이터 흐름](docs/images/observability.svg)

### 수집 방식: Push

Prometheus는 보통 대상 서버에 접속해 metrics를 가져옵니다(pull). 여기서는 각 서버의 Alloy가 같은 서버 안에서 가져온 뒤 개발 서버로 **보냅니다**(push, remote write). 운영 서버에 관측용 포트를 새로 열지 않기 위해서입니다.

받는 쪽인 [`obs-gateway`](infra/observability/gateway/obs-gateway.conf)는 비밀번호를 확인하고 쓰기 경로 세 개(`/api/v1/write`, `/loki/api/v1/push`, `/v1/traces`)만 통과시킵니다. 운영 서버가 침해돼도 이 통로로 저장된 지표나 로그를 읽을 수 없습니다.

### Metrics: Prometheus

| 출처 | 내용 | 주기 |
| --- | --- | --- |
| Node Exporter | CPU, 메모리, 디스크, 네트워크 | 30초 |
| Spring Boot Actuator, Micrometer | 요청 수, 응답 시간, JVM, DB 커넥션 풀 | 30초 |
| [`ject-host-metrics`](infra/scripts/ject-host-metrics) | 컨테이너 재시작·메모리 부족 종료·상태 검사, PostgreSQL 연결·잠금·오래된 트랜잭션·크기 | 1분 |
| 백업·복원 시험·접속 기록 업로드 결과 | 마지막 성공 시각, 걸린 시간 | 실행할 때 |
| Redis | 메모리, 연결, evicted keys | [선택 구성](infra/observability/redis-README.md) |
| 외부 주소 확인(blackbox probe) | 공인 주소의 HTTPS 응답, 인증서 만료일 | 1분 |
| 관측 도구 자신 | Prometheus, Loki, Grafana, Tempo, 수집기 | 1분 |

14일 또는 8GB까지 보관합니다. BE의 관리 포트(8081)는 서버 안의 `127.0.0.1:18081`에만 열어 같은 서버의 Alloy만 읽습니다. Blackbox probe는 개발 서버에서 인터넷을 거쳐 들어오므로 DNS, 인증서, Nginx, 앱까지 사용자와 같은 길을 확인합니다.

### Logs: Loki

Alloy가 모든 컨테이너의 출력과 systemd 로그(백업, 배포, 커널의 메모리 부족 기록 등)를 모읍니다. Loki의 보관 기간은 서버의 로그 원본과 같은 7일이고, 개발 서버의 앱 활동 기록과 AI 오류 분석 기록만 90일입니다.

- **민감 정보를 두 번 막습니다.** 먼저 앱이 남기지 않고, 그래도 새어 나온 값은 Alloy가 masking합니다. 대상은 토큰, 비밀번호, 쿠키, JWT, 이메일, 전화번호, 카드 번호, Nginx 로그의 접속 IP, 초대 코드입니다. 영수증 원문이 들어간 줄은 통째로 버립니다.
- **Label은 값의 종류가 적은(low cardinality) 것만 씁니다**(`host`, `env`, `service`, `container`, `level`, `unit`). 회원 ID나 요청 ID를 label로 쓰면 Loki의 index가 급격히 커집니다.
- 개발 서버에서는 [`ject-demo-watch`](infra/scripts/ject-demo-watch)가 만들기, 수정, 삭제, 로그인 같은 앱 동작을 회원 번호, 기기, 결과, 걸린 시간과 함께 활동 기록으로 저장합니다. 서버 오류는 항상 Discord로 알립니다. 유저 테스트 때는 설명이 필요한 상황도 함께 알리고, 관련 로그와 정책 문서를 외부 AI(Claude API)에 보내 원인을 정리합니다.
- 1분마다 도는 작업의 정상 기록과 상태 검사 기록은 버려 필요한 로그가 묻히지 않게 합니다.

### Traces: OpenTelemetry와 Tempo

BE 컨테이너에 **OpenTelemetry Java agent**를 붙였습니다. 앱 코드와 이미지는 바꾸지 않고, 서버의 환경 파일과 agent 파일만 추가합니다. 파일을 지우고 다시 배포하면 꺼집니다.

1. Agent가 HTTP 요청, SQL(JDBC), Redis(Lettuce), 외부 API 호출, 예약 작업마다 span을 만듭니다. Metrics와 logs는 이미 다른 경로로 모으므로 traces만 켰습니다.
2. Span을 OTLP(HTTP)로 collector에 보냅니다. Collector는 로그용과 따로 띄운 Alloy입니다.
3. Collector가 health check trace를 버리고 **허용한 정보만 남깁니다.** 경로 패턴(`GET /api/v1/trips/{tripId}`), 상태 코드, SQL 종류와 테이블 이름, 예외 클래스 이름, 외부 호스트 이름은 남기고 URL 원문, 쿼리, SQL 문, 예외 메시지는 지웁니다.
4. Tempo가 7일 보관합니다. 로그 보관 기간과 같아서 남아 있는 로그에서는 trace도 열 수 있습니다. 전용 1GiB 파일시스템만 써서 디스크를 다 채우지 못합니다.

Agent는 로그에도 `trace_id`를 넣습니다. Grafana에서 로그 한 줄을 열면 그 요청의 trace로, trace에서는 같은 요청의 로그로 바로 넘어갑니다.

계측을 모두 켜면 0.5 CPU에서 BE가 켜지는 시간이 67초에서 105초로 늘었습니다. 필요한 계측만 켜서 88초로 줄였습니다. 운영 BE도 2026-12-23 첫 배포부터 trace를 보냅니다.

자세한 설정은 [Trace 수집](infra/observability/otel/README.md)에 있습니다.

### Dashboards: Grafana

| 대시보드 | 볼 수 있는 것 |
| --- | --- |
| JECT 개요 | 서버 자원, 백업, 외부 주소, 인증서, 울리는 경보 |
| JECT 앱 | 요청 수, 오류율, 응답 시간, JVM, DB 커넥션 |
| JECT 로그 | 서비스별 로그, 오류 로그, Nginx 상태 코드 |
| JECT 서버 이상 | 오류 이벤트, 거절한 요청의 이유, 외부 호출 실패, 예약 작업 |
| JECT 앱 활동·문제 | 앱에서 일어난 동작과 문제 분석 |

Grafana를 둘로 나눴습니다.

- **관리자 Grafana**는 SSH 터널로만 열리고, 경보를 보냅니다.
- **팀 Grafana**(`grafana.billit.kr`)는 로그인하면 볼 수 있습니다. 개발 앱과 DB가 있는 네트워크에 붙이지 않았고, 데이터는 읽기 전용 프록시로만 조회합니다. 로그인은 IP마다 1분에 10번으로 제한합니다.

대시보드와 기본 경보 규칙은 [`generate.py`](infra/observability/grafana/generate.py)로 만들어 화면에서 고친 내용이 코드와 달라지지 않게 합니다.

</details>

## Alerting

경보 규칙 48개를 이메일과 Discord로 보냅니다. 경보 시스템이 멈춘 것도 따로 감시합니다.

<details>
<summary><b>자세히 보기</b></summary>

### Alert rule 48개

기본 규칙이 41개이고, 표에 (선택)으로 적은 규칙은 해당 기능을 쓰는 서버에만 추가한 7개입니다.

| 묶음 | 예시 |
| --- | --- |
| 서버 | 지표 끊김, 디스크 80%·90%, 남은 메모리 15% 미만, CPU 85%, 메모리 부족 종료 |
| 컨테이너 | 저절로 재시작, 메모리 상한의 90%, 상태 검사 실패 |
| DB·Redis | 연결 80%, 10분 넘은 트랜잭션, 커넥션 대기, Redis 메모리 80%(선택) |
| 앱 | 5xx 비율 5%, 응답 p95 1초, 오류 로그, 예약 작업 실패, 앱 지표 끊김 |
| 외부 | 공인 주소 접속 실패, 인증서 14일 이내 만료, Nginx 5xx, 개발 FE·release 접속 실패(선택), 팀 Grafana의 비로그인 차단 실패(선택) |
| 백업·기록 | 백업 실패, 2시간 30분 동안 성공 없음, WAL 전송·업로드 멈춤, 전체 복사본 26시간 넘게 없음, 복원·PITR 시험 실패·8일 넘게 없음, 접속 기록 업로드 멈춤 |
| 관측 도구 | 수집 실패, metrics·logs 유실, traces 유실·끊김 |

### 전달 경로

1. **Grafana 경보**는 두 곳으로 갑니다. 이메일은 `ject-alert-relay`와 OCI Notifications를 거치고, Discord는 Grafana가 직접 보냅니다. 해소되면 해소 알림도 보내고, 계속되면 4시간마다 다시 알립니다.
2. **OCI Monitoring 알람**은 서버 밖에서 VM 응답 없음과 메모리 90%를 봅니다. 이메일로 가고, `ject-oci-alarm-watch`가 Discord로도 전달합니다.
3. **경보 시스템이 멈춘 경우**(dead man's switch)는 `ject-obs-watch`가 맡습니다. 개발 서버는 Grafana를, 운영 앱 서버는 개발 서버를 2분마다 확인하고 3번 연속 실패하면 Discord로 직접 알립니다.

경보마다 처음 확인할 것과 해서는 안 되는 조치는 [경보 대응 절차](infra/observability/ALERT-RUNBOOK.md)에 있습니다.

</details>

## 보안과 접근 관리

사람은 Tailscale과 개인 SSH 키로만 접속합니다. 운영 서버의 접속 기록은 1년 보관합니다.

<details>
<summary><b>자세히 보기</b></summary>

- **사람의 접속:** Tailscale 네트워크에 들어온 기기에서 개인 SSH 키로만 접속합니다. 비밀번호 로그인은 껐습니다. Bastion은 CI와 비상용입니다.
- **최소 인원:** 개인정보가 있는 운영 서버 2대는 BE만, 개발 서버는 BE와 FE가 접속합니다. 계정은 [`ject-user`](infra/scripts/ject-user)로 만들고 잠급니다.
- **접속 기록:** 운영 서버의 SSH 로그인, `sudo` 명령, 사람이 실행한 SQL을 매일 비공개 버킷에 올려 1년 보관합니다. 서버에는 새 파일을 만드는 권한만 있어 지난 기록을 고치거나 지울 수 없습니다.
- **비밀값:** 서버 안의 `/srv/ject/secrets`에 두고 저장소, 이미지, 로그에 넣지 않습니다. DB와 Redis 비밀번호는 [`setup-secrets.sh`](infra/scripts/setup-secrets.sh)가 서버에서 만들고 화면에 출력하지 않습니다. 개발과 운영은 값이 다릅니다.
- **권한 분리:** 서버와 CI 계정은 필요한 버킷과 서버에만 접근합니다. 예를 들어 DB 백업은 어느 서버도 지우거나 덮어쓸 수 없고, 읽는 것은 운영 데이터 서버만 합니다.
- **업데이트:** 보안 업데이트는 자동으로 설치하고 재부팅은 사람이 시각을 정해 합니다.
- **사고 대응:** 증거 보존, 계정 차단, 세션 종료, 키 교체 순서를 [개인정보 유출 사고 대응](infra/INCIDENT-RUNBOOK.md)에 정리했습니다.

</details>

## 시험 환경과 검증

개발 데이터와 섞지 않는 release 환경이 있고, 배포·백업·복원을 실제로 돌려 보는 통합 시험이 있습니다.

<details>
<summary><b>자세히 보기</b></summary>

### release 시험 환경

개발 데이터와 섞지 않고 시험할 때 쓰는 BE·DB·Redis 한 벌입니다. 개발 서버 안에 있고 평소에는 꺼 둡니다.

```sh
sudo ject-release up       # 지금 개발 BE 이미지로 켜기(약 1분 30초)
sudo ject-release status
sudo ject-release down     # 끄기. 데이터는 남음
sudo ject-release reset    # 끄고 데이터 삭제
```

CPU와 메모리 상한을 두고 CPU 우선순위를 개발 앱의 4분의 1로 낮춰, 부하 시험을 해도 개발 서버가 먼저 돌게 했습니다. 켜져 있을 때만 접속 실패 경보가 울립니다. 자세한 사용법은 [release 서버](infra/RELEASE.md)에 있습니다.

### 자동 시험

| 시험 | 확인하는 것 |
| --- | --- |
| [`local-e2e.sh`](infra/tests/local-e2e.sh) | 배포, zero-downtime 교체, 자동 복구, rollback, 동시 배포 차단, 백업, 복원. OCI는 mock(`fake-oci.py`)을 씁니다. |
| [`local-wal-e2e.sh`](infra/tests/local-wal-e2e.sh) | WAL 전송과 업로드, PITR. 실수로 지움, DB 서버 유실, 받는 쪽 멈춤, WAL 유실을 재현합니다. |
| [`local-obs-e2e.sh`](infra/tests/local-obs-e2e.sh) | 지표·로그 전송, 민감 정보 가림, 경보 중계, Swagger 접근 제한 |
| `test_*.py` | 이미지 허용 범위, 경보 규칙, 복원 비교, 인증서 갱신, Grafana 접근 제한 등 |
| [`infra-checks`](.github/workflows/infra-checks.yml) | PR과 `main`에서 `test_*.py`, 셸 문법, 워크플로 사본 일치 확인 |

```sh
# 빠른 시험
python3 -B -m unittest discover -s infra/tests -p 'test_*.py'

# 통합 시험(ARM64 Linux VM. macOS에서는 colima)
# 시험 VM의 /srv/ject, /etc/ject, /opt/ject를 지우므로 실제 서버에서 실행하지 않습니다.
colima start --cpu 2 --memory 3
colima ssh -- sudo bash "$PWD/infra/tests/local-e2e.sh"
colima ssh -- sudo bash "$PWD/infra/tests/local-wal-e2e.sh"
colima ssh -- sudo bash "$PWD/infra/tests/local-obs-e2e.sh"
```

2026-12-22 배포·백업 통합 시험 62개, WAL·PITR 통합 시험 53개 항목을 모두 통과했습니다.

</details>

## 설계 기준과 한계

무료 한도 안에서 운영하고, 운영 데이터는 앱과 다른 서버에 둡니다. 서버가 한 대씩이라 자동 failover는 없습니다.

<details>
<summary><b>자세히 보기</b></summary>

### 설계 기준

- **무료 한도 안에서 운영합니다.** A1 4 OCPU·24GB와 블록 볼륨 200GB가 상한이고, OCI Quota로 그보다 큰 자원 생성을 막습니다. 서버를 늘려 해결하는 방법은 쓰지 않습니다.
- **운영 데이터는 앱과 다른 서버에 둡니다.** 앱 서버가 공격받거나 멈춰도 DB 서버는 인터넷에서 닿지 않습니다.
- **사람이 서버에서 직접 하는 일을 줄입니다.** 배포, 백업, 인증서 갱신, restore test는 스크립트와 systemd timer가 맡고, 실패하면 경보가 옵니다.
- **되돌릴 수 있는 변경만 합니다.** 배포, Nginx 설정, DB 복원은 실패하면 이전 상태로 돌아갑니다.

### 일반적인 방식과 비교

서버 3대, 적은 트래픽, 비용 0원이 조건이라 업계에서 흔히 쓰는 방식을 그대로 쓴 곳과 작게 줄인 곳이 있습니다.

| 영역 | 흔히 쓰는 방식 | 여기서 쓰는 방식 | 이유 |
| --- | --- | --- | --- |
| 실행 환경 | Kubernetes, 관리형 컨테이너 서비스 | Docker Compose | 앱 서버가 한 대라 여러 서버에 나눠 띄우는 이점이 없고, control plane과 agent가 쓸 메모리를 앱에 남깁니다. |
| 배포 | Rolling update 또는 blue-green | Surge 방식 rolling update | 같은 방식을 스크립트로 구현했습니다. |
| 이미지 승격 | Build once, digest 고정 | 같음 | |
| IaC | Terraform·OpenTofu, remote state | OpenTofu, 로컬 state와 버킷 사본 | 적용하는 사람이 한 명이라 state lock이 필요하지 않습니다. 두 명이 되면 remote backend로 옮깁니다. |
| Observability | Prometheus, Loki, Tempo, Grafana, OpenTelemetry | 같음 | 운영 서버에 포트를 열지 않으려고 pull 대신 push를 씁니다. |
| DB 백업 | 관리형 DB의 PITR, 또는 pgBackRest·WAL-G | PostgreSQL 기본 도구로 만든 PITR, 매시 `pg_dump` | 데이터가 작아 기본 도구로 충분하고, 서버에 버킷의 덮어쓰기·삭제 권한을 주지 않아도 됩니다. |
| 서버 접속 | VPN 또는 bastion, 개인 키 | 같음 | |

### 아직 모자란 점

- **SPOF가 있습니다.** 앱 배포는 끊기지 않지만 서버 자체가 멈추면 서비스도 멈춥니다. 자동 failover는 없고, 다시 만드는 목표 시간은 4시간입니다.
- **관측 도구가 개발 서버에 있습니다.** 개발 서버가 멈추면 그동안의 운영 metrics와 logs가 비고, `ject-obs-watch`와 OCI 알람만 남습니다.
- **백업이 한 리전에만 있습니다.** 리전 전체 장애에 대비한 사본은 없습니다.
- **CI가 오래 쓰는 OCI API key로 인증합니다.** 권한은 자기 서버의 Bastion 세션으로 제한했습니다. 요즘은 실행할 때마다 짧은 토큰을 받는 OIDC를 많이 씁니다.
- **복원 뒤 재탈퇴 설정은 BE 버전을 확인하고 넣어야 합니다.** 복원 시각이 붙은 값을 읽지 못하는 BE는 켜지지 않습니다. 확인할 버전은 [백업과 복구](infra/BACKUP.md)에 있습니다.
- **이미지의 취약점을 자동으로 검사하지 않습니다.**
- **운영 FE 첫 배포가 남았습니다.** 운영 BE는 2026-12-23에 배포했습니다. 다음 BE 배포 때 운영에서 zero-downtime 교체를 확인하고, 회원 데이터가 쌓이면 복구 시간을 다시 잽니다.

</details>

## 기술 스택

- **서버:** OCI Ampere A1(ARM64), Ubuntu 24.04, Docker Compose, Nginx, Let's Encrypt
- **IaC:** OpenTofu, cloud-init, Bash
- **CI/CD:** GitHub Actions, GHCR, OCI Bastion
- **데이터:** PostgreSQL, Redis, OCI Object Storage
- **관측:** Alloy, Prometheus, Loki, Tempo, Grafana, OpenTelemetry

<details>
<summary><b>버전과 방식 보기</b></summary>

| 영역 | 사용한 것 | 방식 |
| --- | --- | --- |
| 클라우드 | OCI 춘천 리전, Ampere A1(ARM64), Ubuntu 24.04 | 1 OCPU, 6GB, 50GB 서버 3대 |
| IaC | OpenTofu(OCI provider 7.x), cloud-init, Bash | 네트워크, 서버, 버킷, 권한, 알람을 코드로 관리 |
| 실행 | Docker Engine, Docker Compose | 역할별 Compose 프로젝트 |
| Reverse proxy | Nginx 1.30.6, Let's Encrypt(Certbot 5.1.0) | TLS termination, 경로별 routing, 요청 제한 |
| 앱 | Spring Boot 4.1(Java 21), Next.js 16 | GHCR의 ARM64 이미지를 digest로 고정 |
| CI/CD | GitHub Actions reusable workflow, GHCR, OCI Bastion | 개발 자동 배포, 운영 수동 승격 |
| 배포 | `ject-deploy`(Bash) | standby를 이용한 rolling update, 자동 복구, rollback |
| 데이터 | PostgreSQL 17, Redis 7.4 | 운영은 별도 서버의 사설 서브넷 |
| 백업 | WAL streaming, `pg_basebackup`, `pg_dump`, OCI Object Storage | PITR, 매주 restore test |
| Metrics | Node Exporter 1.12.1, Micrometer, Alloy 1.20.1, Prometheus 3.13.4 | 각 서버가 보내는 push 방식(remote write) |
| Logs | Alloy, Loki 3.7.8 | 수집할 때 민감 정보를 masking |
| Traces | OpenTelemetry Java agent 2.33.1, Alloy, Tempo 3.1.1 | 앱 코드 수정 없는 auto-instrumentation |
| Dashboard, Alert | Grafana 13.2.4, OCI Notifications, OCI Monitoring, Discord | 경보 규칙 48개, 이메일과 Discord |
| 접속 | Tailscale, 개인 SSH 키 | 22번 포트를 인터넷에 열지 않음 |

</details>

## 하려는 일로 찾기

| 하려는 일 | 문서 |
| --- | --- |
| 서버를 새로 만들거나 설정을 바꾼다 | [인프라 운영](infra/README.md) |
| 서버나 DB에 접속한다 | [서버 접속](infra/access/README.md) |
| 앱 저장소를 배포에 연결한다 | [앱 배포 연결](infra/github-workflows/README.md) |
| DB를 되살린다 | [백업과 복구 절차](infra/BACKUP.md) |
| 경보를 받았다 | [경보 대응 절차](infra/observability/ALERT-RUNBOOK.md) |
| 개인정보 유출이 의심된다 | [개인정보 유출 사고 대응](infra/INCIDENT-RUNBOOK.md) |
| 개발 데이터와 섞지 않고 시험한다 | [release 서버](infra/RELEASE.md) |

## 저장소 구조

<details>
<summary><b>폴더 보기</b></summary>

| 경로 | 내용 |
| --- | --- |
| `infra/oci/` | OpenTofu: 네트워크, 서버, 버킷, 권한, 알람 |
| `infra/cloud-init/` | 서버 첫 부팅 설정 |
| `infra/access/` | 서버와 DB 접속 안내, 접속 도구 |
| `infra/scripts/` | 서버 설치, 배포, 백업·복원, 인증서, 계정, 감시 |
| `infra/compose/` | 역할별 Docker Compose |
| `infra/nginx/` | Nginx 공통 설정 |
| `infra/systemd/` | 타이머와 서비스 |
| `infra/observability/` | Alloy, Prometheus, Loki, Tempo, Grafana, 경보 |
| `infra/smoke-app/` | 배포 경로 확인용 앱 |
| `infra/tests/` | 단위 시험과 통합 시험 |
| `.github/workflows/` | 재사용 빌드·배포 워크플로, 이 저장소의 검사 |
| `infra/github-workflows/` | 워크플로 사본과 앱 저장소 호출 예시 |
| `docs/images/` | README의 그림 |

</details>

앱 코드는 [백엔드](https://github.com/JECT-Study/Billit-5th-Server)와 [프론트엔드](https://github.com/JECT-Study/Billit-5th-Client), 정책과 설계는 [문서](https://github.com/JECT-Study/Billit-5th-Docs) 저장소에 있습니다.
비밀값과 OpenTofu state 파일은 이 저장소에 올리지 않습니다.
