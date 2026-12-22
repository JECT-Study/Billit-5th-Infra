# Billit-5th-Infra

해외여행 공동 비용 정산 서비스 **billit(빌릿)** 의 서버, 배포, 백업, 관측을 관리하는 저장소입니다.
OCI(Oracle Cloud Infrastructure) 무료 한도 안의 ARM64 서버 3대로 운영 환경과 개발 환경을 나눠 돌립니다.

![Billit 인프라 전체 구조](docs/images/architecture.svg)

> **2026-12-22 기준** 개발 환경은 자동 배포로 사용 중입니다. 운영 환경은 서버, DB, 백업, 관측까지 켜져 있고 앱은 첫 배포 전입니다.

## 한눈에 보기

| 영역 | 요약 | 자세히 |
| --- | --- | --- |
| 서버, 네트워크 | 1 OCPU·6GB 서버 3대. 운영 앱, 운영 데이터, 개발·관측으로 나누고 인터넷에는 운영 앱 서버의 80, 443번만 엽니다. | [서버, 네트워크, 요청 경로](docs/network.md) |
| CI/CD | GitHub Actions가 ARM64 이미지를 만들어 개발에 자동 배포합니다. 운영에는 개발에서 검증한 이미지를 사람이 승격합니다. | [CI/CD와 배포](docs/deployment.md) |
| Zero-downtime 배포 | 예비 앱(standby)을 먼저 켜는 rolling update입니다. 실패하면 이전 버전으로 자동 복구합니다. | [배포 순서와 실측 결과](docs/deployment.md#zero-downtime-배포) |
| DB, 백업 | PostgreSQL 17, Redis 7.4. 매시 dump와 WAL streaming으로 원하는 시각까지 되돌립니다(PITR). | [데이터베이스, 백업과 복구](docs/database.md) |
| Observability | Metrics, logs, traces를 Prometheus, Loki, Tempo에 모아 Grafana에서 봅니다. | [Observability](docs/observability.md) |
| Alerting | 경보 규칙 48개를 이메일과 Discord로 보냅니다. 경보 시스템이 멈춘 것도 따로 감시합니다. | [Alerting](docs/observability.md#alerting) |
| 보안 | 개인 SSH 키와 Tailscale로만 접속하고, 운영 서버의 접속 기록을 1년 보관합니다. | [보안과 접근 관리](docs/security.md) |
| 검증 | 배포, 백업, 복원을 실제로 돌려 보는 통합 시험이 있습니다. | [시험 환경과 검증](docs/testing.md) |
| 설계 기준 | 무료 한도, 다른 방식을 쓰지 않은 이유, 아직 모자란 점입니다. | [설계 기준과 한계](docs/decisions.md) |

## 핵심 수치

| 항목 | 값 |
| --- | --- |
| 배포 중 외부 요청 | 3,676건 중 실패 0건, 가장 느린 응답 0.56초(개발 서버 실측) |
| 운영 데이터 서버를 잃었을 때의 목표 | RPO 1분, RTO 4시간 |
| 잘못된 배포나 SQL로 DB가 망가졌을 때의 목표 | RPO 사고 직전, RTO 1시간 |
| 보관 기간 | 백업 7일, logs·traces 7일, metrics 14일 |

## 기술 스택

- **서버:** OCI Ampere A1(ARM64), Ubuntu 24.04, Docker Compose, Nginx, Let's Encrypt
- **IaC:** OpenTofu, cloud-init, Bash
- **CI/CD:** GitHub Actions, GHCR, OCI Bastion
- **데이터:** PostgreSQL, Redis, OCI Object Storage
- **관측:** Alloy, Prometheus, Loki, Tempo, Grafana, OpenTelemetry

버전은 [기술 스택과 버전](docs/decisions.md#기술-스택과-버전)에 있습니다.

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

```text
docs/                영역별 설명과 그림
infra/oci/           OpenTofu: 네트워크, 서버, 버킷, 권한, 알람
infra/scripts/       서버 설치, 배포, 백업·복원, 인증서, 계정, 감시
infra/compose/       역할별 Docker Compose
infra/observability/ 수집, 저장, 대시보드, 경보
infra/tests/         단위 시험과 통합 시험
.github/workflows/   재사용 빌드·배포 workflow, 이 저장소의 검사
```

앱 코드는 [백엔드](https://github.com/JECT-Study/Billit-5th-Server)와 [프론트엔드](https://github.com/JECT-Study/Billit-5th-Client), 정책과 설계는 [문서](https://github.com/JECT-Study/Billit-5th-Docs) 저장소에 있습니다.
비밀값과 OpenTofu state 파일은 이 저장소에 올리지 않습니다.
