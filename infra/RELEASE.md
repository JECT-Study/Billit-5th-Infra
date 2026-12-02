# release 서버

개발 서버와 데이터를 나눠 시험할 때 쓰는 BE·DB·Redis 한 벌이다.
개발 서버(`ject-dev`) 안에 따로 떠 있고, 평소에는 꺼 둔다.

## 쓰는 법

개발 서버에 접속한 뒤 실행한다(접속 방법은 [서버 접속](access/README.md)).

```sh
ssh <아이디>@ject-dev
sudo ject-release up        # 켠다. 지금 개발 서버의 BE 이미지로 약 1분 30초 뒤 뜬다
sudo ject-release status    # 이미지와 컨테이너 상태
sudo ject-release down      # 끈다. DB·Redis 데이터는 남는다
sudo ject-release reset     # 끄고 DB·Redis 데이터를 지운다. 다음 up에서 빈 DB로 시작한다
```

- 주소: `https://release.jectbillit.duckdns.org` (`https://release.129-154-53-38.sslip.io`도 같다)
- Swagger: `https://release.jectbillit.duckdns.org/swagger-ui.html`, 아이디·비밀번호는 개발 서버 Swagger와 같다.
- 꺼져 있으면 모든 요청에 503 `release 서버가 꺼져 있습니다.`가 온다.
- 시험이 끝나면 꺼 둔다. 켜 둔 동안 개발 서버 메모리를 약 500MB 더 쓴다.

### 다른 이미지로 켜기

기본은 지금 개발 서버에 배포된 BE 이미지다.
다른 버전으로 시험하려면 digest가 붙은 이미지 주소를 넘긴다.

```sh
sudo ject-deploy status dev     # recent deploys의 "to"에 최근 개발 배포 이미지가 나온다
sudo ject-release up ghcr.io/ject-study/ject-be@sha256:<digest>
```

`ghcr.io/ject-study/ject-` 로 시작하고 `@sha256:`으로 고정한 이미지만 받는다.
이미지 저장소가 비공개라 서버가 새로 내려받지 못한다. 개발 서버에 최근 배포된 BE 이미지 3개만 쓸 수 있다(`sudo docker image ls --digests ghcr.io/ject-study/ject-be`).
옛 이미지로 켜면 DB에는 이미 더 새 마이그레이션이 있을 수 있다. 그때는 `reset` 뒤에 켠다.

### 데이터

- DB `ject_release`와 Redis는 개발 DB·Redis와 따로다. 개발 데이터가 보이지 않는다.
- 소셜 로그인 설정은 개발과 같아서 같은 앱 계정으로 로그인할 수 있다. 가입 정보는 release DB에 새로 생긴다.
- 초대 링크와 약관 링크는 release 주소로 만들어진다.

## 부하 시험할 때

개발 서버는 CPU 1개를 개발 앱·DB·모니터링과 release가 함께 쓴다.
release가 개발 서버를 같이 멈추지 않게 아래처럼 묶어 두었다.

| 컨테이너 | CPU 상한 | 메모리 상한 |
| --- | --- | --- |
| release BE | 0.5 | 1GB |
| release DB | 0.25 | 384MB |
| release Redis | 0.1 | 96MB |

- release 전체가 CPU를 0.85까지만 쓴다. CPU가 모자랄 때는 개발 쪽이 먼저 받는다(release 우선순위가 4분의 1).
- 2026-12-02 시험: release `/readyz`에 동시 30명, 60초(초당 144건, 실패 0, p95 0.37초)를 보내는 동안 개발 서버 `/readyz`는 평균 0.06초, 최대 0.09초로 느려지지 않았다. 로그인이 필요한 API나 더 큰 부하는 시험하지 않았다.
- 부하 도구(k6, JMeter 등)는 각자 PC에서 돌린다. 서버 안에서 돌리면 위 제한 밖에서 CPU를 쓴다.
- 요청은 운영 앱 서버 Nginx를 거쳐 들어온다. 운영 첫 배포(12/11) 뒤에 큰 부하를 줄 때는 BE 방에 먼저 알린다.

## 문제가 생기면

| 증상 | 조치 |
| --- | --- |
| 503 `release 서버가 꺼져 있습니다.` | `sudo ject-release up` |
| `up`이 `release-be가 준비되지 않았다`로 끝남 | `sudo docker logs --tail 200 ject-release-release-be-1`로 원인을 본다. 마이그레이션 오류(`Flyway`, `Migration`)면 `sudo ject-release reset` 뒤 다시 `up` |
| `up`이 이미지 pull 실패로 끝남 | 개발 서버에 없는 이미지다. 위 `docker image ls` 목록의 digest로 켠다 |
| release가 느리거나 500이 남 | 위 로그 명령으로 오류를 보고, 그래도 모르면 `sudo ject-release down` 뒤 `up` |
| 개발 서버가 느려지거나 응답이 없음 | **먼저 `sudo ject-release down`**. 그다음 `curl -s https://dev.jectbillit.duckdns.org/readyz`가 `{"status":"UP"}`인지 본다 |
| release를 끈 뒤에도 개발 서버가 안 돌아옴 | `sudo ject-deploy status dev`로 상태를 보고, 개발 BE를 같은 이미지로 다시 띄운다: `sudo ject-deploy deploy dev be <status의 JECT_BE_IMAGE 값>`. 그래도 안 되면 BE 방과 인프라 담당에게 알린다 |
| 팀 메일·Discord 서버상태에 「release 접속 실패 또는 지표 누락」 | 켜 둔 release가 3분 넘게 응답하지 않는 것이다. 위 로그를 보고, 쓰지 않는 중이면 `sudo ject-release down` |
| 개발 서버 디스크 부족 경보 | `sudo du -sh /srv/ject/release`로 크기를 보고, 데이터가 필요 없으면 `sudo ject-release reset` |

개발 서버 상태는 Grafana 「JECT 개요」에서도 볼 수 있다. release 컨테이너 로그는 「JECT 로그」에서 `service_name`이 `release-be`, `release-db`, `release-redis`인 줄이다.

## 구성 (인프라 담당용)

- Compose: `compose/release.yaml`(프로젝트 `ject-release`, 네트워크 `ject-dev-net`), 스크립트: `scripts/ject-release`
- 주소: 운영 앱 서버 `edge.env`의 `RELEASE_DOMAIN`을 인증서와 운영 Nginx에 넣고, 개발 게이트웨이가 `release.`로 시작하는 이름을 `release-be`로 보낸다. 이름을 바꾸면 `edge.env`를 고치고 `ject-cert issue`.
- 비밀값: 처음 켤 때 `/srv/ject/secrets/release_*`를 만든다. 소셜 로그인 값은 켤 때마다 `dev-be-auth.env`에서 복사한다.
- 감시: [경보 런북](observability/ALERT-RUNBOOK.md#release-환경-감시). 켜져 있을 때만 경보를 보낸다.
- 자동 배포는 하지 않는다.
