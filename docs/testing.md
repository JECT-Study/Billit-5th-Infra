# 시험 환경과 검증

## release 시험 환경

개발 데이터와 섞지 않고 시험할 때 쓰는 BE·DB·Redis 한 벌입니다. 개발 서버 안에 있고 평소에는 꺼 둡니다.

```sh
sudo ject-release up       # 지금 개발 BE 이미지로 켜기(약 1분 30초)
sudo ject-release status
sudo ject-release down     # 끄기. 데이터는 남음
sudo ject-release reset    # 끄고 데이터 삭제
```

CPU와 메모리 상한을 두고 CPU 우선순위를 개발 앱의 4분의 1로 낮춰, 부하 시험을 해도 개발 서버가 먼저 돌게 했습니다. 켜져 있을 때만 접속 실패 경보가 울립니다. 자세한 사용법은 [release 서버](../infra/RELEASE.md)에 있습니다.

## 검증

| 시험 | 확인하는 것 |
| --- | --- |
| [`local-e2e.sh`](../infra/tests/local-e2e.sh) | 배포, zero-downtime 교체, 자동 복구, rollback, 동시 배포 차단, 백업, 복원. OCI는 mock(`fake-oci.py`)을 씁니다. |
| [`local-wal-e2e.sh`](../infra/tests/local-wal-e2e.sh) | WAL 전송과 업로드, PITR. 실수로 지움, DB 서버 유실, 받는 쪽 멈춤, WAL 유실을 재현합니다. |
| [`local-obs-e2e.sh`](../infra/tests/local-obs-e2e.sh) | 지표·로그 전송, 민감 정보 가림, 경보 중계, Swagger 접근 제한 |
| `test_*.py` | 이미지 허용 범위, 경보 규칙, 복원 비교, 인증서 갱신, Grafana 접근 제한 등 |
| [`infra-checks`](../.github/workflows/infra-checks.yml) | PR과 `main`에서 `test_*.py`, 셸 문법, 워크플로 사본 일치 확인 |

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

---

[README로 돌아가기](../README.md)
