# 개발 VM 선택 설치: trace 저장소

기존 로그/메트릭 Alloy와 별도 프로세스다. 합성 시험용 `infra-validation`과 개발 BE `billit-be`의
trace만 받는다. 개발 BE는 OTel Java agent로 연결했다(아래 「개발 BE 연결」). 서비스 허용목록을 더 넓히기 전에
개인정보·샘플링 계약, SDK 재시도, 개발 VM 메모리를 다시 검토한다.
기본 설치 스크립트에서 자동 활성화하지 않는다. 운영 VM에는 설치하지 않는다.

## 경계

- 호스트에는 `127.0.0.1:4318`(OTLP HTTP), `:3200`(Tempo), `:12346`(collector 진단)만 연다.
  Tempo와 collector는 Docker 내부 전용 네트워크에만 연결하며 공개 OTLP·gRPC는 없다.
  개발 BE가 보낼 수 있게 proxy만 앱 네트워크 `ject-dev-net`에 `ject-otel` 이름으로 붙인다.
  이 네트워크의 다른 컨테이너도 proxy의 세 포트에 닿지만, proxy가 전달하는 것은 아래 허용 경로뿐이다.
  Docker internal-only 컨테이너에는 기본 gateway가 없어 host publish가 작동하지 않으므로
  전용 Nginx proxy만 내부 traces + 별도 ingress bridge에 연결하여 루프백 포트를 게시한다.
  **외부 경로를 갖는 것은 proxy뿐**이다. 고정된 Tempo/collector DNS upstream만 전달하며
  임의 목적지를 받는 forward proxy가 아니다. proxy 자체가 침해될 때의 egress 차단까지
  보장하지는 않는다. 기존 앱/호스트 Nginx는 변경하지 않는다.
- collector 256MiB/0.15CPU, Tempo 512MiB/0.35CPU, proxy 64MiB/0.05CPU. 기존 Alloy 256MiB는 유지한다.
  시작 시 MemAvailable 1536MiB 이상·호스트 디스크 여유 3GiB 이상을 요구한다.
- 요청 1MiB, 무압축 HTTP만 허용한다. 메모리 limiter 128MiB, 배치 최대32 span,
  메모리 전송 큐2MiB/1 consumer, 재시도 최대30초다. 초과·장애·재시작 시 trace 유실을 허용한다.
- 원문 이름·URL·쿼리·본문·SQL·식별자·이벤트·scope/resource metadata를 제거한다.
  links가 있는 span과 허용되지 않은 서비스는 버린다. 허용 HTTP method, 정수 상태코드,
  DB 종류만 유지한다. trace/span ID·시간·부모 관계는 보존하므로 실제 사용자 ID를 넣으면 안 된다.
  `billit-be`만 span 이름(`GET /api/v1/trips/{tripId}` 같은 라우트 패턴, `SELECT ject_dev.trip` 같은 SQL 동작),
  `http.route`, DB 동작·테이블 이름을 더 남긴다. 형식이 맞지 않는 이름은 `operation`으로 바꾼다.
- Tempo 입력4KiB/s·burst1MiB, 동시 trace100·trace당256KiB.
  로컬 전용 파일시스템 최대1GiB가 WAL/블록의 물리적 경계다.
  retention72h는 비동기 정리 기준이며 72시간 즉시 삭제 보증이 아니다.
  용량 부족 시 수집 실패를 허용하며 자동으로 다른 디스크에 쓰거나 데이터를 지우지 않는다.
  컨테이너 로그는 각5MiB×2, 임시공간도 별도 제한한다.
- proxy는 UID101, read-only, capabilities 없음, pids32, tmpfs8MiB다.
  1MiB 요청 상한·헤더/본문5초·upstream연결3초·읽기30초 제한을 둔다.
  Tempo `/ready`, `/api/*`는 GET/HEAD만, OTLP는 `/v1/traces` POST만,
  collector 진단은 `/-/ready`, `/-/healthy`, `/metrics` GET/HEAD만 허용한다.
  Docker DNS를10초마다 재조회해 upstream 컨테이너 IP 변화에 대응한다.
  access log는 기록하지 않는다.

## 설치 전 준비

관리자가 개발 VM에서만 수행한다. `preflight.py`는 검사만 하며 디스크 생성·포맷을 하지 않는다.
`/srv/ject/observability/tempo`는 **전용 512MiB~1GiB 파일시스템**이어야 한다.
루트 디스크의 보통 디렉터리나 bind mount는 거절한다.

새 클라우드 볼륨 없이 기존 디스크의 새 1GiB 파일을 loop mount할 경우 아래 원칙을 지킨다.

1. 호스트 여유 4GiB 이상과 기존 mount/파일 부재를 확인한다. 기존
   `/srv/ject/observability/tempo.ext4` 또는 내용 있는 mountpoint가 있으면 중단한다.
2. `O_CREAT|O_EXCL`로 **새 일반 파일만** 만들고 1GiB를 실제 할당한다.
   실패한 기존 파일을 truncate하거나 재사용하지 않는다. symlink를 거절한다.
3. 만든 파일의 inode·일반파일 여부·정확한 경로를 다시 확인한 뒤 그 파일에만
   `mkfs.ext4`를 실행한다. `/dev/*`, 기존 파일시스템, 타 볼륨에는 실행하지 않는다.
   자동 설치 스크립트에서 이 작업을 실행하지 않는다.
4. 제공된 `srv-ject-observability-tempo.mount`를 설치하고 먼저 시작한다.
   마운트한 루트 소유자를 `10001:10001`, 권한을 `0700`으로 설정한다.
   `findmnt -T /srv/ject/observability/tempo`, `df -B1`로 장치·용량을 확인한다.

설정 파일 배치는 다음과 같다. 기존 파일이 있으면 diff를 먼저 확인하고 백업한다.

| 원본 | 개발 VM 대상 |
| --- | --- |
| `collector.alloy`, `tempo.dev.yaml`, `proxy.conf`, `preflight.py` | `/opt/ject/otel/` |
| `../../compose/otel.yaml` | `/opt/ject/compose/otel.yaml` |
| `ject-otel.service`, `srv-ject-observability-tempo.mount` | `/etc/systemd/system/` |
| `tempo-datasource.yaml` | 기존 Grafana provisioning의 `datasources/tempo.yaml` (선택) |

`/etc/ject/obs.env`의 `JECT_HOST=dev`를 확인한다. Tempo/Alloy 이미지 digest는 `versions.json`과
Compose에 고정돼 있다. proxy는 Nginx1.30.6-alpine ARM64 manifest
`sha256:564a09935b00f058ca1b28c742169ba817499baa0479807bf7f373fe2804fbf7`로 고정한다. 설정 파일은 root 소유·0644로 두고 아래 순서로 실행한다.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now srv-ject-observability-tempo.mount
sudo python3 /opt/ject/otel/preflight.py
sudo systemctl enable --now ject-otel.service
curl --fail http://127.0.0.1:12346/-/ready
curl --fail http://127.0.0.1:3200/ready
```

서비스는 Docker 직접 재시작 대신 매번 mount/preflight 뒤 Compose를 시작한다.
기동 실패 반복은 systemd의 60초/3회 제한으로 멈춘다. `journalctl -u ject-otel`
및 `docker compose -p ject-otel -f /opt/ject/compose/otel.yaml logs --tail 50`로 확인한다.
Grafana datasource 파일 설치 후 기존 Grafana만 재시작하고 datasource health와
Explore의 합성 trace ID 조회를 확인한다. Grafana는 기존 SSH 터널로 접속한다.
실제 앱 endpoint 설정은 이 절차에 포함되지 않는다.

## 개발 BE 연결

개발 BE 컨테이너에 OTel Java agent를 붙여 `http://ject-otel:4318`로 보낸다. 앱 코드와 이미지는 바꾸지 않는다.

1. agent 파일을 `versions.json`의 체크섬으로 확인하고 `/opt/ject/otel/agent/opentelemetry-javaagent.jar`(root, 0644)에 둔다.
2. `dev-be-otel.env.example`의 값을 `/etc/ject/dev-be-otel.env`(root, 0644)로 둔다.
3. `sudo ject-deploy deploy dev be <지금 이미지>`로 다시 띄운다. `compose/dev-app.yaml`이 위 파일과 agent 폴더를 읽는다.

끄기: `/etc/ject/dev-be-otel.env`를 지우고 3번을 다시 실행한다. 파일이 없으면 agent 없이 뜬다.

기동 시간(2026-11-26 개발 VM, 같은 이미지의 임시 컨테이너로 실측, 준비 응답까지):

| CPU 한도 | agent 없음 | agent 전체 계측 | agent 필요한 계측만 |
| --- | --- | --- | --- |
| 0.30 | 115초 | 177초 | 149초 |
| 0.50 | 67초 | 105초 | 88초 |

0.30에서는 agent를 붙이면 컨테이너 상태 검사(시작 120초 + 재시도 30초)와 배포 대기(180초)를 넘겨 배포가 실패한다.
그래서 개발 BE의 CPU 한도를 0.50으로 올리고 계측은 Tomcat·Spring MVC·JDBC·Lettuce·HTTP 클라이언트만 켰다.
메모리는 agent 없이 약 410MiB, 붙이면 약 470MiB다(상한 1024MiB).
상태 확인(`/healthz`, `/readyz`)과 지표 수집(`/actuator/prometheus`) 요청이 낀 trace는 collector가 통째로 버린다(5초 모아서 trace 단위로 판단).
Grafana Explore에서는 `{resource.service.name="billit-be"}`로 본다.

로그와 추적은 서로 넘어갈 수 있다. agent가 로그 JSON에 `trace_id`를 넣는다(`OTEL_INSTRUMENTATION_LOGBACK_MDC_ENABLED=true`).
- 로그 → 추적: Loki 데이터 소스의 derived field(`provisioning/datasources/ject.yaml`). 로그 줄을 펼치면 「추적 보기」가 나온다.
- 추적 → 로그: Tempo 데이터 소스의 `tracesToLogsV2`(`tempo-datasource.yaml`). span에서 같은 `trace_id`가 찍힌 개발 BE 로그를 연다.
추적 보관은 72시간이라 그보다 오래된 로그의 링크는 열리지 않는다.

## 운영 BE 연결

운영 앱 VM의 BE는 `obs-gateway`의 `http://<개발 VM 사설 IP>:3100/v1/traces`(로그와 같은 포트, Basic 인증)로 보낸다. 새 방화벽 규칙은 없다.

1. agent 파일을 운영 앱 VM의 `/opt/ject/otel/agent/opentelemetry-javaagent.jar`에 둔다(체크섬 확인).
2. `dev-be-otel.env.example`에서 아래 값을 바꿔 `/srv/ject/secrets/prod-be-otel.env`(root, 0600)로 둔다.
   - `OTEL_EXPORTER_OTLP_ENDPOINT=http://<개발 VM 사설 IP>:3100`
   - `OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20<ject-agent:쓰기 비밀번호의 base64>`
   - `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=prod`
3. 다음 BE 배포부터 붙는다. 끄기: 파일을 지우고 다시 배포한다.

Grafana에서는 `{resource.deployment.environment.name="prod"}`로 본다.

## 검증과 롤백

```sh
python3 -B -m unittest discover -s infra/tests -p test_otel_dev.py -v
python3 -B infra/tests/test_otel_dev_e2e.py
```

E2E는 `colima-billit-verify` 전용 VM, 내부 네트워크·새 이름의 임시 볼륨을 사용한다.
다른 시험이 끝난 뒤 실행한다. 고정 이미지가 이미 있어야 하며 실제 서버에 접속하지 않는다.
호스트 네트워크의 합성 클라이언트가 실제 VM 루프백 publish를 경유한다.
세 포트 바인딩·워크로드 내부격리·허용 경로·민감 metadata 제거·관계/시간 보존·서비스 거절·요청 상한·재시작 보존·일시 장애 복구와
생성한 자원만 정리하는 것을 검사한다. 실제 loop mount, 장시간 retention,
디스크 가득 참, Grafana UI와 실앱 부하는 별도 운영 확인이며 이 시험의 증거가 아니다.

롤백은 `systemctl disable --now ject-otel.service` 후 해당 Compose `down`을 실행한다.
Tempo datasource 파일만 제거하고 Grafana를 재시작한다. 이후 mount를 중지·비활성화할 수 있다.
저장 파일/데이터는 삭제하지 않고 보존한다. 기존 obs/agent/app Compose는 내리지 않는다.
다시 켤 때는 디스크·메모리 검사부터 반복한다.

## 공식 근거

- [Alloy OTLP HTTP receiver](https://grafana.com/docs/alloy/v1.20/reference/components/otelcol/otelcol.receiver.otlp/)
- [Alloy OTLP HTTP exporter의 큐·재시도](https://grafana.com/docs/alloy/v1.20/reference/components/otelcol/otelcol.exporter.otlphttp/)
- [Tempo 설정 및 로컬 저장소 한계](https://grafana.com/docs/tempo/latest/configuration/)
- [Tempo 3.1.1 retention scheduler](https://github.com/grafana/tempo/blob/v3.1.1/modules/backendscheduler/provider/retention.go)

- [Moby internal-only 네트워크의 publish 동작과 별도 proxy 방식](https://github.com/moby/moby/discussions/53256)
- [Nginx upstream resolve/zone](https://nginx.org/en/docs/http/ngx_http_upstream_module.html)
- [Nginx proxy timeout/임시파일 설정](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)
