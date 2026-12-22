# 백업과 복구

운영 DB(PostgreSQL)를 잃었을 때 얼마나 잃고 얼마 만에 되돌리는지와 그 절차를 정한다.
Redis에는 서비스 데이터가 없어 백업하지 않는다.

## 목표

| 상황 | RPO(잃어도 되는 시간) | RTO(다시 켜는 시간) | 근거 |
| --- | --- | --- | --- |
| 잘못된 배포나 SQL로 DB가 망가짐 | 1시간 | 1시간 | 매시 5분 백업, `ject-pg-restore` |
| 운영 데이터 VM을 잃음 | 1시간 | 4시간 | 백업은 VM 밖 버킷에 있다. VM은 OpenTofu로 다시 만든다 |
| 춘천 리전 전체 장애 | 보장하지 않음 | 리전 복구까지 | 다른 리전 사본은 무료 한도와 국내 보관 조건 때문에 두지 않는다 |

시점 복구(WAL 보관)는 쓰지 않는다. DB가 5GB를 넘거나 한 번의 백업이 10분을 넘거나 1시간 손실도 받아들일 수 없게 되면 도입한다.

## 주기와 보관

| 일 | 주기 | 실패를 아는 방법 |
| --- | --- | --- |
| 전체 백업(`ject-pg-backup`) | 매시 5분 | 실패하면 경고, 2시간 30분 넘게 성공이 없으면 긴급 |
| 격리 복원 시험(`ject-pg-restore-test`) | 매주 일요일 05:20 KST | 실패하면 긴급, 8일 넘게 실행이 없으면 경고 |
| 전체 복구 훈련(아래 절차를 사람이 실행) | 분기 1회, 운영 DB 구조가 크게 바뀐 뒤 | 아래 기록 표 |

- 백업은 7일 보관한다. 7일 안에 성공한 백업이 없어도 최근 성공한 7개는 남긴다.
- 백업마다 체크섬과 테이블별 행 수를 함께 올리고, 올린 뒤 크기를 다시 확인한다.
- 격리 복원 시험은 네트워크를 끊은 임시 DB에 역할, 권한, 데이터를 복원하고 모든 테이블의 행 수를 비교한다. 걸린 시간은 `ject_restore_test_last_duration_seconds`에 남는다.
- DB 구조를 바꾸는 운영 배포 직전에는 `sudo systemctl start ject-pg-backup`으로 한 번 더 백업한다.

## DB가 망가졌을 때

1. 운영 앱 VM에서 앱을 내린다. 더 쓰이는 데이터를 막는다.

   ```bash
   sudo docker stop ject-prod-be-1
   ```

2. 운영 데이터 VM에서 되돌릴 시점을 고른다. 사고 시각보다 앞선 마지막 성공 백업의 `run_id`(UTC)를 쓴다.

   ```bash
   sudo grep '"result":"success"' /srv/ject/backup-status/history.jsonl | tail -n 30
   ```

3. 복원한다. 격리 검증을 먼저 통과해야 운영 DB를 바꾸고, 실패하면 원래 DB로 되돌린다.

   ```bash
   sudo /opt/ject/bin/ject-pg-restore <run_id> --confirm
   ```

4. 출력된 「백업 뒤 탈퇴한 회원 ID」가 있으면 운영 앱 VM의 `/srv/ject/secrets/prod-be-auth.env`에 쉼표로 이어 적는다. 복원으로 되살아난 개인정보다. 앱은 켜질 때 이 회원들을 다시 탈퇴 처리하고, 실패하면 켜지지 않는다. 「없음」이면 건너뛴다.

   ```properties
   REWITHDRAW_MEMBER_IDS=12,34
   ```

   이 값을 모르는 옛 앱 버전은 아무 일도 하지 않는다. 앱 로그에 회원마다 `event=member_withdrawn`이 남았는지 확인한다. `event=restored_member_withdrawal_skipped`가 남은 회원은 복원한 DB에서 상태를 본다. 행이 없거나 `WITHDRAWN`이면 끝이다. `PENDING`(가입 중)이면 소셜 계정 식별값이 남아 있으므로, 앱 DB에서 `SELECT delete_expired_pending_members(INTERVAL '1 hour');`로 지운다. 이 함수는 마지막 가입 시도가 1시간 넘게 지난 가입 중 회원을 모두 지운다.
5. 앱을 켜고 `https://billit.kr/readyz`와 로그인, 여행 목록, 지출 조회를 확인한다. `docker start`는 바뀐 환경 파일을 읽지 않으므로 같은 이미지를 다시 배포한다. 확인이 끝나면 4번에서 적은 줄을 지운다.

   ```bash
   sudo ject-deploy status prod          # 지금 이미지 확인
   sudo ject-deploy deploy prod be <JECT_BE_IMAGE 값>
   ```

6. 이전 DB(`ject_before_<시각>`)는 원인 확인이 끝나면 지운다. 7일을 넘기지 않는다.

앱을 이전 버전으로 되돌려야 하면 `sudo ject-deploy rollback prod be <이름>`을 5번 전에 실행한다. 복원한 DB보다 새 앱은 켜질 때 마이그레이션을 다시 적용한다.

## 운영 데이터 VM을 잃었을 때

1. `infra/oci`에서 VM을 다시 만든다. 무료 한도를 다 쓰고 있어 옛 VM과 부트 볼륨을 먼저 지워야 한다.
2. `infra/README.md`의 새 서버 설치 순서로 `prod-data` 역할을 설치한다. 앱 DB 비밀번호가 새로 만들어지므로 운영 앱의 환경 파일도 맞춘다.
3. 위 절차의 3번부터 진행한다. VM이 없어 이전 DB가 없으면 탈퇴한 회원 ID는 Loki에서 `event=member_withdrawn`으로 찾는다(7일 보관).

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

첫 운영 배포 뒤 실제 데이터로 전체 복구 훈련을 한 번 더 하고 걸린 시간을 적는다.
