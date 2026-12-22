# 설계 기준과 한계

## 설계 기준

- **무료 한도 안에서 운영합니다.** A1 4 OCPU·24GB와 블록 볼륨 200GB가 상한이고, OCI Quota로 그보다 큰 자원 생성을 막습니다. 서버를 늘려 해결하는 방법은 쓰지 않습니다.
- **운영 데이터는 앱과 다른 서버에 둡니다.** 앱 서버가 공격받거나 멈춰도 DB 서버는 인터넷에서 닿지 않습니다.
- **사람이 서버에서 직접 하는 일을 줄입니다.** 배포, 백업, 인증서 갱신, restore test는 스크립트와 systemd timer가 맡고, 실패하면 경보가 옵니다.
- **되돌릴 수 있는 변경만 합니다.** 배포, Nginx 설정, DB 복원은 실패하면 이전 상태로 돌아갑니다.

## 기술 스택과 버전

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

## 일반적인 방식과 비교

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

## 아직 모자란 점

- **SPOF가 있습니다.** 앱 배포는 끊기지 않지만 서버 자체가 멈추면 서비스도 멈춥니다. 자동 failover는 없고, 다시 만드는 목표 시간은 4시간입니다.
- **관측 도구가 개발 서버에 있습니다.** 개발 서버가 멈추면 그동안의 운영 metrics와 logs가 비고, `ject-obs-watch`와 OCI 알람만 남습니다.
- **백업이 한 리전에만 있습니다.** 리전 전체 장애에 대비한 사본은 없습니다.
- **CI가 오래 쓰는 OCI API key로 인증합니다.** 권한은 자기 서버의 Bastion 세션으로 제한했습니다. 요즘은 실행할 때마다 짧은 토큰을 받는 OIDC를 많이 씁니다.
- **복원 뒤 재탈퇴 설정은 BE 버전을 확인하고 넣어야 합니다.** 복원 시각이 붙은 값을 읽지 못하는 BE는 켜지지 않습니다. 확인할 버전은 [백업과 복구](../infra/BACKUP.md)에 있습니다.
- **이미지의 취약점을 자동으로 검사하지 않습니다.**
- **운영 첫 배포가 남았습니다.** 지금 운영 BE 자리에는 배포 경로 확인용 앱(`infra/smoke-app`)이 떠 있습니다. 배포한 뒤 운영에서 zero-downtime 교체를 확인하고, 실제 데이터로 복구 시간을 다시 잽니다.

---

[README로 돌아가기](../README.md)
