# CI/CD와 배포

## CI/CD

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

### 빌드 ([`build-arm64.yml`](../.github/workflows/build-arm64.yml))

- 서버가 ARM64라서 ARM64 runner에서 바로 빌드합니다. x86 runner를 쓰면 QEMU로 emulation합니다.
- 이미지는 `sha-<커밋>` 태그로 올리지만 배포에는 태그 대신 `@sha256:...` digest만 씁니다. 태그는 다른 이미지로 바뀔 수 있고 digest는 바뀌지 않습니다.
- BE 이미지는 multi-stage build로 JRE만 담고 non-root 사용자로 돌며, base image도 digest로 고정했습니다.
- 이미지를 만드는 외부 action은 tag 대신 commit SHA로 고정해, 누가 tag를 바꿔도 다른 코드가 실행되지 않습니다.

### 배포 ([`deploy-via-bastion.yml`](../.github/workflows/deploy-via-bastion.yml))

- 서버 22번을 열지 않으려고 OCI Bastion의 port forwarding 세션을 씁니다. 세션 키는 실행할 때마다 새로 만들고 끝나면 세션을 지웁니다.
- 이미지의 `revision` 라벨이 배포할 커밋과 같은지 확인합니다.
- 서버의 `deploy` 계정은 셸을 쓸 수 없습니다. SSH forced command인 [`ject-deploy-gate`](../infra/scripts/ject-deploy-gate)가 `deploy`, `rollback`, `status`만 통과시킵니다. 키는 환경마다 다르고 Bastion에서 온 접속만 받습니다.
- CI용 OCI 계정도 환경마다 다르며, IAM 정책상 자기 서버로 가는 세션만 만들 수 있습니다.
- 이미지를 받는 토큰은 그 실행에서만 유효하고 서버에 남기지 않습니다.

### 개발과 운영의 차이

| | 개발 | 운영 |
| --- | --- | --- |
| 시작 | `develop` 머지 때 자동 | 사람이 digest와 커밋을 넣고 실행 |
| 조건 | lint, test 통과 | 같은 digest에 `ject/dev-verified` 기록이 있어야 함 |
| 이미지 | 새로 빌드 | 개발에서 확인한 이미지를 그대로 사용 |

운영에서는 이미지를 다시 빌드하지 않습니다(build once, deploy many). 개발에서 검증한 것과 운영에 나가는 것이 바이트 단위로 같습니다.

연결 방법과 필요한 비밀값은 [앱 배포 연결](../infra/github-workflows/README.md)에 있습니다.

## Zero-downtime 배포

[`ject-deploy`](../infra/scripts/ject-deploy)는 새 버전의 **standby(예비 앱)** 를 먼저 켜서 요청을 받게 한 뒤 본 앱을 바꾸고, 마지막에 standby를 지웁니다.
새 것을 먼저 늘리고 옛 것을 줄이는 **surge 방식 rolling update**이며, Kubernetes의 `maxSurge: 1`, `maxUnavailable: 0`과 같은 생각입니다.

![무중단 교체 순서](images/zero-downtime.svg)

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

CPU 우선순위를 낮추기 전에는 배포 중 가장 느린 응답이 3.5초였습니다. 개발 서버의 BE 배포는 약 5분 걸립니다. 운영 서버에는 같은 스크립트를 설치했고 실제 앱으로는 아직 배포하지 않았습니다.

---

[README로 돌아가기](../README.md)
