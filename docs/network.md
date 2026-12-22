# 서버, 네트워크, 요청 경로

## 서버와 네트워크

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

[`infra/oci/`](../infra/oci)의 OpenTofu 코드가 VCN, 서브넷, 게이트웨이, NSG, Bastion, 서버, 예약 공인 IP, 버킷, IAM 정책, 알람을 만듭니다.

- 서버와 공인 IP에는 `prevent_destroy`를 걸어 실수로 지우지 못하게 했습니다. 부트 볼륨도 서버를 지울 때 남깁니다.
- State 파일은 저장소에 올리지 않고, versioning을 켠 비공개 버킷에 사본을 둡니다.
- 서버 안의 설정은 두 단계입니다. cloud-init은 관리자 계정만 만들고, [`bootstrap-host.sh`](../infra/scripts/bootstrap-host.sh)와 [`install-role.sh`](../infra/scripts/install-role.sh)가 Docker, 로그 보관 기간, 보안 업데이트, 역할별 스크립트를 설치합니다. 두 스크립트는 여러 번 실행해도 결과가 같습니다(idempotent).
- Docker는 `live-restore`를 켜서 데몬을 재시작해도 컨테이너가 계속 돕니다. 앱, Nginx, DB, Redis와 Grafana의 로그 원본은 systemd journal에 저장하고 7일 안에 지웁니다. 개인정보가 없는 수집 도구와 WAL 수신기의 로그는 10MB 파일 3개까지 남깁니다.

### 버킷

모두 비공개이며, 서버는 저장된 키 대신 instance principal 권한으로 접근합니다. 앱의 업로드만 S3 호환 키를 씁니다.

| 버킷 | 내용 | 특징 |
| --- | --- | --- |
| `ject-db-backups` | 운영 DB 백업 | 운영 데이터 서버는 올리기와 읽기, 운영 앱 서버는 WAL 올리기만 가능, 7일 뒤 자동 삭제 |
| `ject-access-logs` | 운영 서버 접속 기록 | 서버는 새 파일 생성만 가능, 365일 뒤 자동 삭제 |
| `ject-prod-uploads`, `ject-dev-uploads` | 앱 업로드 파일 | 환경별 전용 계정 |
| `ject-tfstate` | OpenTofu state 사본 | versioning |

## 요청이 지나가는 길

모든 공개 주소는 운영 앱 서버의 Nginx로 들어옵니다. 개발 서버에는 공인 IP가 없어 운영 Nginx가 내부망으로 넘겨줍니다.

| 주소 | 가는 곳 |
| --- | --- |
| `billit.kr` | 운영 Nginx, 운영 BE·FE |
| `dev.billit.kr` | 운영 Nginx, 개발 게이트웨이(8080), 개발 BE·FE |
| `release.billit.kr` | 운영 Nginx, 개발 게이트웨이, release BE. 꺼져 있으면 503 |
| `grafana.billit.kr` | 운영 Nginx, 개발 게이트웨이, 팀 Grafana |

한 주소 안에서는 경로로 나눕니다. `/api/`와 `/readyz`는 BE(`be:8080`), 나머지는 FE(`fe:3000`)가 받습니다.

**Nginx가 하는 일** ([`render-nginx.sh`](../infra/scripts/render-nginx.sh), [`nginx.conf`](../infra/nginx/nginx.conf))

- **TLS termination:** TLS 1.2와 1.3만 받고 HSTS를 보냅니다. HTTP 요청은 HTTPS로 돌립니다.
- **관리 경로 차단:** `/actuator`, `/metrics`, `/prometheus`는 밖에서 404입니다. API 문서(Swagger)는 개발에서만 Basic 인증으로 열고 운영에서는 막습니다.
- **Request limit:** 본문은 15MB까지 받습니다. 영수증 인식 경로만 16MB이고 동시에 4건까지 처리합니다. 넘으면 앱과 같은 형식의 503 JSON을 돌려줍니다. 영수증 이미지는 디스크 임시 파일 없이 메모리로만 넘깁니다.
- **로그:** JSON 한 줄로 남기고 쿼리 문자열과 접속 IP는 넣지 않습니다. 팀 Grafana 로그인 시도만 예외로 IP를 남기며, Loki로 보낼 때는 masking합니다. 요청마다 correlation ID(`X-Request-Id`)를 만들어 BE로 넘기므로 Nginx 로그와 BE 로그를 이어 볼 수 있습니다.
- **안전한 설정 교체:** 새 설정을 만든 뒤 `nginx -t`가 실패하면 이전 파일로 되돌립니다.

**인증서** ([`ject-cert`](../infra/scripts/ject-cert))는 Let's Encrypt에서 HTTP-01 challenge로 받습니다. 하루 두 번 확인해 만료 30일 이내면 갱신하고, 갱신됐을 때만 Nginx를 reload합니다. 만료가 14일 안으로 다가오면 경보가 옵니다. 주소를 바꿀 때는 [`ject-domain`](../infra/scripts/ject-domain)이 발급 시험, 전환, 앱 설정 변경을 처리하고 옛 주소도 계속 받습니다.

---

[README로 돌아가기](../README.md)
