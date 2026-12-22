# Observability와 Alerting

## Observability: Metrics, Logs, Traces

Metrics는 **무엇이 이상한지**, logs는 **무슨 일이 있었는지**, traces는 **어디서 느렸는지**를 알려 줍니다. 세 가지를 개발 서버 한 곳에 모아 Grafana에서 함께 봅니다.

![관측 데이터 흐름](images/observability.svg)

### 수집 방식: Push

Prometheus는 보통 대상 서버에 접속해 metrics를 가져옵니다(pull). 여기서는 각 서버의 Alloy가 같은 서버 안에서 가져온 뒤 개발 서버로 **보냅니다**(push, remote write). 운영 서버에 관측용 포트를 새로 열지 않기 위해서입니다.

받는 쪽인 [`obs-gateway`](../infra/observability/gateway/obs-gateway.conf)는 비밀번호를 확인하고 쓰기 경로 세 개(`/api/v1/write`, `/loki/api/v1/push`, `/v1/traces`)만 통과시킵니다. 운영 서버가 침해돼도 이 통로로 저장된 지표나 로그를 읽을 수 없습니다.

### Metrics: Prometheus

| 출처 | 내용 | 주기 |
| --- | --- | --- |
| Node Exporter | CPU, 메모리, 디스크, 네트워크 | 30초 |
| Spring Boot Actuator, Micrometer | 요청 수, 응답 시간, JVM, DB 커넥션 풀 | 30초 |
| [`ject-host-metrics`](../infra/scripts/ject-host-metrics) | 컨테이너 재시작·메모리 부족 종료·상태 검사, PostgreSQL 연결·잠금·오래된 트랜잭션·크기 | 1분 |
| 백업·복원 시험·접속 기록 업로드 결과 | 마지막 성공 시각, 걸린 시간 | 실행할 때 |
| Redis | 메모리, 연결, evicted keys | [선택 구성](../infra/observability/redis-README.md) |
| 외부 주소 확인(blackbox probe) | 공인 주소의 HTTPS 응답, 인증서 만료일 | 1분 |
| 관측 도구 자신 | Prometheus, Loki, Grafana, Tempo, 수집기 | 1분 |

14일 또는 8GB까지 보관합니다. BE의 관리 포트(8081)는 서버 안의 `127.0.0.1:18081`에만 열어 같은 서버의 Alloy만 읽습니다. Blackbox probe는 개발 서버에서 인터넷을 거쳐 들어오므로 DNS, 인증서, Nginx, 앱까지 사용자와 같은 길을 확인합니다.

### Logs: Loki

Alloy가 모든 컨테이너의 출력과 systemd 로그(백업, 배포, 커널의 메모리 부족 기록 등)를 모읍니다. Loki의 보관 기간은 서버의 로그 원본과 같은 7일이고, 개발 서버의 앱 활동 기록과 AI 오류 분석 기록만 90일입니다.

- **민감 정보를 두 번 막습니다.** 먼저 앱이 남기지 않고, 그래도 새어 나온 값은 Alloy가 masking합니다. 대상은 토큰, 비밀번호, 쿠키, JWT, 이메일, 전화번호, 카드 번호, Nginx 로그의 접속 IP, 초대 코드입니다. 영수증 원문이 들어간 줄은 통째로 버립니다.
- **Label은 값의 종류가 적은(low cardinality) 것만 씁니다**(`host`, `env`, `service`, `container`, `level`, `unit`). 회원 ID나 요청 ID를 label로 쓰면 Loki의 index가 급격히 커집니다.
- 개발 서버에서는 [`ject-demo-watch`](../infra/scripts/ject-demo-watch)가 만들기, 수정, 삭제, 로그인 같은 앱 동작을 회원 번호, 기기, 결과, 걸린 시간과 함께 활동 기록으로 저장합니다. 서버 오류는 항상 Discord로 알립니다. 유저 테스트 때는 설명이 필요한 상황도 함께 알리고, 관련 로그와 정책 문서를 외부 AI(Claude API)에 보내 원인을 정리합니다.
- 1분마다 도는 작업의 정상 기록과 상태 검사 기록은 버려 필요한 로그가 묻히지 않게 합니다.

### Traces: OpenTelemetry와 Tempo

BE 컨테이너에 **OpenTelemetry Java agent**를 붙였습니다. 앱 코드와 이미지는 바꾸지 않고, 서버의 환경 파일과 agent 파일만 추가합니다. 파일을 지우고 다시 배포하면 꺼집니다.

1. Agent가 HTTP 요청, SQL(JDBC), Redis(Lettuce), 외부 API 호출, 예약 작업마다 span을 만듭니다. Metrics와 logs는 이미 다른 경로로 모으므로 traces만 켰습니다.
2. Span을 OTLP(HTTP)로 collector에 보냅니다. Collector는 로그용과 따로 띄운 Alloy입니다.
3. Collector가 health check trace를 버리고 **허용한 정보만 남깁니다.** 경로 패턴(`GET /api/v1/trips/{tripId}`), 상태 코드, SQL 종류와 테이블 이름, 예외 클래스 이름, 외부 호스트 이름은 남기고 URL 원문, 쿼리, SQL 문, 예외 메시지는 지웁니다.
4. Tempo가 7일 보관합니다. 로그 보관 기간과 같아서 남아 있는 로그에서는 trace도 열 수 있습니다. 전용 1GiB 파일시스템만 써서 디스크를 다 채우지 못합니다.

Agent는 로그에도 `trace_id`를 넣습니다. Grafana에서 로그 한 줄을 열면 그 요청의 trace로, trace에서는 같은 요청의 로그로 바로 넘어갑니다.

계측을 모두 켜면 0.5 CPU에서 BE가 켜지는 시간이 67초에서 105초로 늘었습니다. 필요한 계측만 켜서 88초로 줄였습니다. 운영 BE는 설정까지 마쳤고 첫 배포부터 trace를 보냅니다.

자세한 설정은 [Trace 수집](../infra/observability/otel/README.md)에 있습니다.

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

대시보드와 기본 경보 규칙은 [`generate.py`](../infra/observability/grafana/generate.py)로 만들어 화면에서 고친 내용이 코드와 달라지지 않게 합니다.

## Alerting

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

경보마다 처음 확인할 것과 해서는 안 되는 조치는 [경보 대응 절차](../infra/observability/ALERT-RUNBOOK.md)에 있습니다.

---

[README로 돌아가기](../README.md)
