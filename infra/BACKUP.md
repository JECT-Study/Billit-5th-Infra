# 백업과 복구

운영 DB(PostgreSQL)를 잃었을 때 얼마나 잃고 얼마 만에 되돌리는지와 그 절차를 정한다.
Redis에는 서비스 데이터가 없어 백업하지 않는다.

## 목표

| 상황 | RPO(잃어도 되는 시간) | RTO(다시 켜는 시간) | 근거 |
| --- | --- | --- | --- |
| 잘못된 배포나 SQL로 DB가 망가짐 | 사고 직전까지(초 단위) | 1시간 | WAL로 원하는 시각까지 되돌린다. `ject-pg-pitr`, `ject-pg-restore` |
| 운영 데이터 VM을 잃음 | 1분 | 4시간 | 운영 앱 VM이 WAL을 실시간으로 받아 둔다. VM은 OpenTofu로 다시 만든다 |
| 운영 데이터 VM과 앱 VM을 함께 잃음 | 10분 | 4시간 | 앱 VM이 WAL을 약 5분 안에 버킷으로 올린다 |
| 춘천 리전 전체 장애 | 보장하지 않음 | 리전 복구까지 | 다른 리전 사본은 무료 한도와 국내 보관 조건 때문에 두지 않는다 |

시점 복구가 되지 않을 때는 매시 `pg_dump`로 되돌린다. 이때는 최대 1시간을 잃는다.

## 구조

```text
운영 DB ──WAL 실시간 전송──▶ 운영 앱 VM /srv/ject/wal ──1분마다──▶ 버킷 wal/prod/<system id>/
   ├──────── 매일 04:20 전체 복사본(ject-pg-basebackup) ────────▶ 버킷 base/prod/<system id>/
   └──────── 매시 5분 pg_dump(ject-pg-backup) ─────────────────▶ 버킷 postgres/prod/
```

- 시점 복구는 전체 복사본에 그 뒤의 WAL을 이어 붙인다. 하나라도 빠지면 그 뒤로는 되돌릴 수 없다.
- 쓰기가 있으면 4분마다 WAL 파일(segment, 16MB)을 넘긴다. 압축하면 보통 수십 KB다. 쓰기가 없으면 올리지 않는다.
- 전송은 비동기다. 받는 쪽이 멈춰도 DB 저장은 기다리지 않는다. 못 보낸 WAL은 DB 서버에 10GB까지만 쌓이고, 넘으면 WAL 백업만 끊긴다.
- `system id`는 DB를 새로 만들 때마다 바뀌는 PostgreSQL의 고유 번호다. 옛 DB와 새 DB의 WAL이 섞이지 않게 폴더를 나눈다.
- 서버에는 버킷의 삭제와 덮어쓰기 권한이 없다. 앱 VM은 `wal/` 아래에 올리기만 하고 백업을 읽지 못한다.

## 주기와 보관

| 일 | 주기 | 실패를 아는 방법 |
| --- | --- | --- |
| 전체 백업(`ject-pg-backup`) | 매시 5분 | 실패하면 경고, 2시간 30분 넘게 성공이 없으면 긴급 |
| WAL 전송(`ject-prod-wal-receiver-1`) | 실시간 | 5분 넘게 끊기거나 못 보낸 WAL이 2GB를 넘으면 경고, 10GB를 넘어 끊기면 긴급 |
| WAL 업로드(`ject-wal-ship`) | 1분 | 15분 넘게 성공이 없으면 경고 |
| 전체 복사본(`ject-pg-basebackup`) | 매일 04:20 KST | 26시간 넘게 성공이 없으면 경고 |
| 시점 복구 시험(`ject-pg-pitr --test`) | 매주 일요일 05:50 KST | 실패하면 긴급, 8일 넘게 실행이 없으면 경고 |
| 격리 복원 시험(`ject-pg-restore-test`) | 매주 일요일 05:20 KST | 실패하면 긴급, 8일 넘게 실행이 없으면 경고 |
| 전체 복구 훈련(아래 절차를 사람이 실행) | 분기 1회, 운영 DB 구조가 크게 바뀐 뒤 | 아래 기록 표 |

- 백업은 7일 보관하고 버킷의 수명 주기 규칙이 지운다. 백업이 7일 동안 계속 실패하면 남는 백업이 없으므로 실패 경보를 넘기지 않는다.
- 시점 복구로 되돌릴 수 있는 범위는 가장 오래된 전체 복사본부터 지금까지로, 약 6일이다.
- 백업마다 체크섬과 테이블별 행 수를 함께 올리고, 올린 뒤 크기를 다시 확인한다.
- 격리 복원 시험은 네트워크를 끊은 임시 DB에 역할, 권한, 데이터를 복원하고 모든 테이블의 행 수를 비교한다. 걸린 시간은 `ject_restore_test_last_duration_seconds`에 남는다.
- 시점 복구 시험은 운영 DB의 `postgres` 데이터베이스에 표식 두 개를 쓰고 그 사이 시각으로 되돌려, 앞의 표식만 있는지 본다. 앱 데이터는 바꾸지 않는다.
- DB 구조를 바꾸는 운영 배포 직전에는 `sudo systemctl start ject-pg-backup`으로 한 번 더 백업한다.

## DB가 망가졌을 때

1. 운영 앱 VM에서 앱을 내린다. 더 쓰이는 데이터를 막는다.

   ```bash
   sudo docker stop ject-prod-be-1
   ```

2. 운영 데이터 VM에서 사고 직전 시각의 DB를 임시로 만든다. 운영 DB는 바꾸지 않는다. 시간대(`+09`)를 꼭 적는다. `--look`을 붙이면 결과를 `psql`로 먼저 살펴볼 수 있다.

   ```bash
   sudo ject-pg-pitr "2027-01-05 14:03:00+09" --look
   ```

   끝나면 3번에서 쓸 명령을 출력한다. 시각이 틀렸으면 다른 시각으로 다시 실행한다.

   시점 복구가 되지 않으면 매시 백업을 쓴다. 사고 시각보다 앞선 마지막 성공 백업의 `run_id`(UTC)를 고른다.

   ```bash
   sudo grep '"result":"success"' /srv/ject/backup-status/history.jsonl | tail -n 30
   ```

3. 복원한다. 격리 검증을 먼저 통과해야 운영 DB를 바꾸고, 실패하면 원래 DB로 되돌린다.

   ```bash
   sudo JECT_BACKUP_CONF=/etc/ject/backup-pitr.conf ject-pg-restore <run_id> --confirm   # 시점 복구
   sudo ject-pg-restore <run_id> --confirm                                               # 매시 백업
   ```

4. 백업 뒤 탈퇴한 회원이 있으면 출력된 줄을 고치지 말고 운영 앱 VM의 `/srv/ject/secrets/prod-be-auth.env`에 넣는다. 복원으로 되살아난 개인정보다. 앱은 켜질 때 이 회원들을 다시 탈퇴 처리하고, 실패하면 켜지지 않는다. 「없음」이면 건너뛴다.

   ```properties
   REWITHDRAW_MEMBER_IDS=12,34@2026-12-22T05:28:16Z
   ```

   `@` 뒤는 복원을 마친 시각(UTC)이다. 복원한 DB는 회원 ID를 다시 발급하므로, 백업 뒤에 가입하고 탈퇴한 회원의 ID를 새 회원이 받을 수 있다. 앱은 이 시각 뒤에 가입한 회원을 건너뛴다. 시각이 없거나 미래이면 켜지지 않는다. 다시 복원하면 이번에 출력된 줄로 통째로 바꾼다. 서버 이슈 #332를 반영하기 전 버전은 `@`가 있는 값을 읽지 못해 켜지지 않고, 서버 PR #324보다 오래된 버전은 이 설정을 몰라 아무 일도 하지 않는다.

   앱 로그에 회원마다 `event=member_withdrawn`이 남았는지 확인한다. `event=restored_member_withdrawal_skipped`가 남은 회원은 복원한 DB에서 상태를 본다. 행이 없거나 `WITHDRAWN`이면 끝이다. `PENDING`(가입 중)이면 소셜 계정 식별값이 남아 있으므로, 앱 DB에서 `SELECT delete_expired_pending_members(INTERVAL '1 hour');`로 지운다. 이 함수는 마지막 가입 시도가 1시간 넘게 지난 가입 중 회원을 모두 지운다.
5. 앱을 켜고 `https://billit.kr/readyz`와 로그인, 여행 목록, 지출 조회를 확인한다. `docker start`는 바뀐 환경 파일을 읽지 않으므로 같은 이미지를 다시 배포한다. 확인이 끝나면 4번에서 넣은 줄을 지운다.

   ```bash
   sudo ject-deploy status prod          # 지금 이미지 확인
   sudo ject-deploy deploy prod be <JECT_BE_IMAGE 값>
   ```

6. 이전 DB(`ject_before_<시각>`)는 원인 확인이 끝나면 지운다. 7일을 넘기지 않는다.

앱을 이전 버전으로 되돌려야 하면 `sudo ject-deploy rollback prod be <이름>`을 5번 전에 실행한다. 복원한 DB보다 새 앱은 켜질 때 마이그레이션을 다시 적용한다.

## 운영 데이터 VM을 잃었을 때

1. 앱 VM에서 WAL을 받는 컨테이너를 끈다. 새 DB의 WAL이 섞이지 않고, 아직 버킷에 없는 마지막 WAL이 그대로 남는다.

   ```bash
   sudo docker stop ject-prod-wal-receiver-1
   ```

   `infra/oci`에서 VM을 다시 만든다. 무료 한도를 다 쓰고 있어 옛 VM과 부트 볼륨을 먼저 지워야 한다.
2. `infra/README.md`의 새 서버 설치 순서로 `prod-data` 역할을 설치한다. 앱 DB 비밀번호가 새로 만들어지므로 운영 앱의 환경 파일도 맞춘다.
3. 앱 VM의 `/srv/ject/wal/live/<옛 system id>/`를 새 데이터 VM으로 옮긴다. 아직 버킷에 없는 마지막 WAL(`.partial`)이 여기에만 있다. 옮기기 전에 이 폴더를 지우지 않는다. 앱 VM도 잃었으면 `--wal-dir` 없이 진행한다.
4. 옛 DB를 마지막까지 되살린다. 끝나면 새 DB에 넣는 명령을 출력한다.

   ```bash
   sudo ject-pg-pitr latest --system <옛 system id> --wal-dir <옮긴 폴더>
   ```

5. 위 절차의 3번부터 진행한다. VM이 없어 이전 DB가 없으면 탈퇴한 회원 ID는 Loki에서 `event=member_withdrawn`으로 찾는다(7일 보관).

6. 사람별 DB 계정을 `ject-db-person`으로 다시 만들고, 새 DB의 WAL 백업을 다시 연결한다(아래 「처음 연결할 때」). 확인이 끝나면 옛 `system id` 폴더를 앱 VM과 데이터 VM에서 지운다.

## 처음 연결할 때

운영 데이터 VM에서 계정과 slot을 만들고, 비밀번호를 앱 VM에 넣은 뒤 받는 컨테이너를 켠다. DB를 재시작하지 않는다.

```bash
sudo ject-wal-setup <앱 VM 사설 IP>                                          # 데이터 VM
sudo cat /srv/ject/secrets/wal_password                                      # 데이터 VM. 화면에 찍지 말고 아래 명령의 표준입력으로 잇는다
sudo setup-secrets.sh wal-receiver <데이터 VM 사설 IP>                       # 앱 VM
sudo docker compose -p ject-prod-wal -f /opt/ject/compose/prod-wal.yaml --env-file /srv/ject/app/wal.env up -d   # 앱 VM
sudo systemctl start ject-pg-basebackup && sudo systemctl start ject-pg-pitr-test   # 데이터 VM
```

## WAL이 끊겼을 때

- **전송 끊김:** 앱 VM에서 `sudo docker logs --tail 20 ject-prod-wal-receiver-1`을 본다. 다시 켜지면 밀린 WAL을 이어 받는다.
- **「운영 DB WAL 백업 끊김」 경보:** 못 보낸 WAL이 10GB를 넘어 slot이 끊긴 상태다. 끊긴 구간은 되돌릴 수 없다. 새로 연결하고 전체 복사본을 받아야 시점 복구가 다시 된다.

  ```bash
  sudo ject-wal-setup <앱 VM 사설 IP>                                        # 데이터 VM. 끊긴 slot을 새로 만든다
  sudo sh -c 'rm -f /srv/ject/wal/live/*/*.partial' && sudo docker restart ject-prod-wal-receiver-1   # 앱 VM
  sudo systemctl start ject-pg-basebackup && sudo systemctl start ject-pg-pitr-test   # 데이터 VM
  ```

## DB 백업에 없는 것

- 서버 비밀값(`/srv/ject/secrets`): 운영 앱 VM을 잃으면 `AUTH_TOKEN_ENCRYPTION_KEY`를 되찾을 수 없어 저장된 Apple 토큰을 풀지 못한다. 인프라 관리자가 서버 밖에 본인만 읽을 수 있는 `prod-be-auth.env` 사본을 두고, 값을 바꿀 때마다 함께 고친다. `JWT_SECRET`은 새로 만들어도 되고, 그러면 모든 회원이 다시 로그인한다.
- 업로드 파일(`ject-prod-uploads`): 사본을 두지 않는다. 버킷 자체가 여러 장치에 복제된다. 실수로 지운 프로필 이미지는 되돌리지 못한다.

## 훈련 기록

| 날짜 | 범위 | 결과 | 걸린 시간 |
| --- | --- | --- | --- |
| 2026-12-22 | 맥의 시험 VM, 100만 행. 백업, 운영 DB 되돌리기 | 성공 | 백업 4초, 복원과 검증 10초 |
| 2026-12-22 | 맥의 시험 VM. 복원 도중 PostgreSQL 강제 종료 | 원래 DB로 자동 복귀, 행 수 유지 | 20초 |
| 2026-12-22 | 운영 데이터 VM. 버킷 백업과 격리 복원 시험(앱 배포 전이라 데이터 없음) | 성공 | 백업 26초, 복원 8초 |
| 2026-12-22 | 개발 VM. 개발 DB(테이블 25개, 4,953행)를 네트워크를 끊은 임시 DB에 복원 | 행 수, 인덱스, 제약, 함수, enum 개수 일치 | 백업 1초, 복원 1초 |
| 2026-12-22 | 맥의 시험 VM. 행을 모두 지운 뒤 지우기 직전 시각으로 되돌려 운영 DB에 넣기 | 성공, 행 수 일치 | 12초 |
| 2026-12-22 | 맥의 시험 VM. DB를 강제 종료하고 데이터를 지운 뒤 새 DB에 마지막 WAL까지 되살리기 | 성공, 종료 직전 저장한 행까지 남음 | 8초 |
| 2026-12-22 | 운영 데이터 VM. 실제 버킷으로 시점 복구 시험(앱 배포 전이라 데이터 없음) | 성공 | 116초(대부분 WAL 업로드 대기) |
| 2026-12-22 | 운영 데이터 VM에서 앱 VM까지 WAL 전송 지연 | 5번 측정 | 약 0.04초 |
| 2026-12-23 | 운영 데이터 VM. BE 첫 배포 뒤 버킷 백업과 격리 복원 시험(테이블과 기준 환율만 있고 회원 데이터 없음) | 성공 | 백업 14초, 복원 11초 |
| 2026-12-23 | 운영 데이터 VM. BE 첫 배포 뒤 실제 버킷으로 시점 복구 시험(회원 데이터 없음) | 성공 | 66초 |

첫 운영 배포 뒤 실제 데이터로 전체 복구 훈련을 한 번 더 하고 걸린 시간을 적는다.
