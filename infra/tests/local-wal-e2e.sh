#!/usr/bin/env bash
# WAL 백업과 시점 복구 통합 시험 (Ubuntu 24.04 ARM64 + Docker 시험 VM, root). 실제 OCI 대신 fake-oci.py를 쓴다.
# 운영 데이터 역할과 운영 앱 역할을 한 호스트에 설치하고 실수로 지움, DB 서버 유실, 받는 쪽 멈춤, WAL 유실을 재현한다.
# 이 호스트의 /srv/ject, /etc/ject, /opt/ject를 지우므로 실제 서버에서 실행하지 않는다.
#   sudo bash infra/tests/local-wal-e2e.sh
set -euo pipefail
INFRA="$(cd "$(dirname "$0")/.." && pwd)"
PASS=0; FAIL=0
ok()   { echo "PASS: $*"; PASS=$((PASS+1)); }
bad()  { echo "FAIL: $*"; FAIL=$((FAIL+1)); }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else bad "$d"; fi; }
fails() { local d="$1"; shift; if "$@" >/tmp/wal-e2e.out 2>&1; then bad "$d"; else ok "$d"; fi; }
HOST_IP="$(hostname -I | awk '{print $1}')"
PG=ject-prod-data-postgres-1
B=/opt/ject/bin
export FAKE_OCI_ROOT=/tmp/fake-oci
BK="$FAKE_OCI_ROOT/ject-db-backups"
Q() { docker exec "$PG" psql -U ject_admin -d "$1" -AtqX -v ON_ERROR_STOP=1 -c "$2"; }
data() { docker compose -p ject-prod-data -f /opt/ject/compose/prod-data.yaml --env-file /srv/ject/data.env "$@"; }
wal() { docker compose -p ject-prod-wal -f /opt/ject/compose/prod-wal.yaml --env-file /srv/ject/app/wal.env "$@"; }
until_() { local n="$1"; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
attached() { [ "$(Q postgres "SELECT active FROM pg_replication_slots WHERE slot_name='ject_wal'")" = t ]; }
caught_up() { [ "$(Q postgres "SELECT flush_lsn >= '$1'::pg_lsn FROM pg_stat_replication WHERE application_name='ject-wal'")" = t ]; }

echo "== 준비 =="
for pr in ject-prod ject-edge ject-prod-wal ject-prod-data; do docker compose -p "$pr" down -v --remove-orphans >/dev/null 2>&1 || true; done
rm -rf /srv/ject /etc/ject /opt/ject /run/lock/ject-*.lock "$FAKE_OCI_ROOT"
mkdir -p /opt/ject/oci-cli/bin /etc/ject /srv/ject/secrets /srv/ject/data/postgres /srv/ject/data/redis /srv/ject/backup-tmp /srv/ject/app/nginx
install -m 0755 "$INFRA/tests/fake-oci.py" /opt/ject/oci-cli/bin/oci
getent group ject-admins >/dev/null || groupadd ject-admins
echo prod-data > /etc/ject/role
bash "$INFRA/scripts/install-role.sh" prod-data e2e >/dev/null
bash "$INFRA/scripts/install-role.sh" prod-app e2e >/dev/null
systemctl disable --now ject-{pg-backup,pg-restore-test,pg-basebackup,pg-pitr-test,wal-ship,certbot-renew,access-log-ship,obs-watch,oci-alarm-watch}.timer >/dev/null 2>&1 || true
bash $B/setup-secrets.sh prod-data >/dev/null
echo "DATA_BIND_IP=$HOST_IP" > /srv/ject/data.env
data up -d --wait >/dev/null 2>&1
APP_PW="$(cat /srv/ject/secrets/pg_app_password)"
Q ject "SET ROLE ject_app; CREATE TABLE trip(id serial primary key, name text); INSERT INTO trip(name) SELECT 'trip'||g FROM generate_series(1,100) g;
  CREATE TABLE member(id bigint primary key, withdrawn_at timestamptz); INSERT INTO member VALUES (1, null), (2, null), (3, null)"

echo "== 연결 =="
echo x | bash $B/setup-secrets.sh wal-receiver "$HOST_IP" >/dev/null
wal create >/dev/null 2>&1
rm /srv/ject/secrets/wal_password   # 위의 x는 compose를 만들기 위한 임시 값
# 시험은 한 호스트라 DB가 보는 상대 주소가 컨테이너 IP다.
RIP="$(docker run --rm --network ject-prod-wal_default -e PGPASSWORD="$APP_PW" postgres:17.11-bookworm psql -h "$HOST_IP" -U ject_app -d ject -Atqc 'select host(inet_client_addr())')"
BOOT="$(Q postgres 'SELECT pg_postmaster_start_time()')"
# 이 호스트에서는 모든 접속이 같은 주소로 보인다. 먼저 다른 주소를 허용해 거부되는지 보고, 그다음 맞는 주소로 바꾼다.
$B/ject-wal-setup 10.9.9.9 >/dev/null; WAL_PW="$(cat /srv/ject/secrets/wal_password)"
wal_login() { docker run --rm -e PGPASSWORD="$1" postgres:17.11-bookworm psql "host=$HOST_IP user=ject_wal replication=true" -c IDENTIFY_SYSTEM; }
fails "허용하지 않은 주소의 WAL 접속 거부" wal_login "$WAL_PW"
check "거부 이유가 주소" grep -q 'no pg_hba.conf entry' /tmp/wal-e2e.out
$B/ject-wal-setup "$RIP"; $B/ject-wal-setup "$RIP" >/dev/null && ok "설정을 두 번 실행해도 같음"
check "접속 허용 줄은 하나" bash -c "[ \$(docker exec $PG grep -c '^host replication ject_wal' /var/lib/postgresql/data/pg_hba.conf) = 1 ]"
check "DB 재시작 없음" [ "$BOOT" = "$(Q postgres 'SELECT pg_postmaster_start_time()')" ]
check "비밀번호가 DB 로그에 없음" bash -c "! docker logs $PG 2>&1 | grep -qF \"\$(cat /srv/ject/secrets/wal_password)\""
fails "틀린 IP는 거부" $B/ject-wal-setup 999.1.1.1
check "틀린 IP 뒤 pg_hba.conf가 원래대로" bash -c "! docker exec $PG grep -q 999.1.1.1 /var/lib/postgresql/data/pg_hba.conf"
fails "틀린 비밀번호 거부" wal_login wrong
printf '%s\n' "$WAL_PW" | bash $B/setup-secrets.sh wal-receiver "$HOST_IP" >/dev/null
wal up -d >/dev/null 2>&1
until_ 30 attached && ok "받는 컨테이너 연결" || { bad "받는 컨테이너 연결"; docker logs ject-prod-wal-receiver-1 2>&1 | tail; exit 1; }
SYS="$(Q postgres 'SELECT system_identifier FROM pg_control_system()')"
LIVE="/srv/ject/wal/live/$SYS"

echo "== 전송과 업로드 =="
LSN="$(Q ject "INSERT INTO trip(name) VALUES ('lag'); SELECT pg_current_wal_lsn()")"; T0=$(date +%s%N)
until caught_up "$LSN"; do [ $(( ($(date +%s%N)-T0)/1000000 )) -lt 10000 ] || break; done
LAG=$(( ($(date +%s%N)-T0)/1000000 )); [ "$LAG" -lt 3000 ] && ok "commit이 앱 서버에 저장되기까지 ${LAG}ms 이하" || bad "전송 지연 ${LAG}ms"
Q postgres "ALTER SYSTEM SET archive_timeout='5s'" ; Q postgres "SELECT pg_reload_conf()" >/dev/null
Q ject "INSERT INTO trip(name) VALUES ('timeout')"
done_seg() { find "$LIVE" -type f ! -name '*.partial' | grep -q .; }
until_ 20 done_seg && ok "archive_mode 없이도 주기적으로 segment를 넘김" || bad "archive_timeout이 적용되지 않음"
$B/ject-wal-setup "$RIP" >/dev/null
SEG="$(basename "$(find "$LIVE" -type f ! -name '*.partial' | sort | head -1)")"; cp "$LIVE/$SEG" /tmp/seg
fails "업로드 실패는 실패로 보고" env FAKE_OCI_FAIL=put $B/ject-wal-ship
check "실패하면 받은 WAL이 남음" test -f "$LIVE/$SEG"
rm -f /var/lib/ject/textfile/ject_wal_ship.prom
$B/ject-wal-ship >/dev/null && ok "다시 실행하면 업로드" || bad "업로드"
check "버킷에 있고 내용이 같음" bash -c "gzip -dc $BK/wal/prod/$SYS/$SEG.gz | cmp - /tmp/seg"
check "올린 파일은 받는 폴더에서 빠짐" test ! -e "$LIVE/$SEG"
check "업로드 지표" grep -q '^ject_wal_ship_last_success_timestamp_seconds [0-9]' /var/lib/ject/textfile/ject_wal_ship.prom
cp /tmp/seg "$LIVE/$SEG"; check "올린 직후 멈췄다가 다시 실행해도 성공" $B/ject-wal-ship
printf x | dd of=/tmp/seg conv=notrunc 2>/dev/null; cp /tmp/seg "$LIVE/$SEG"; fails "이름이 같고 내용이 다르면 실패" $B/ject-wal-ship; rm "$LIVE/$SEG"
( while [ ! -e /tmp/wal-e2e-stop ]; do $B/ject-wal-ship >/dev/null 2>&1 || true; sleep 1; done ) & SHIP=$!
trap 'touch /tmp/wal-e2e-stop; wait $SHIP 2>/dev/null; rm -f /tmp/wal-e2e-stop /tmp/seg /tmp/wal-e2e.out' EXIT

Q ject "CREATE ROLE ject_person NOLOGIN; GRANT CONNECT ON DATABASE ject TO ject_person"   # 운영의 사람 계정 묶음

echo "== 전체 복사본과 시험 =="
fails "복사본이 없으면 시점 복구 거부" $B/ject-pg-pitr --test
$B/ject-pg-basebackup >/dev/null && ok "전체 복사본" || bad "전체 복사본"
check "MANIFEST와 파일 4개" bash -c "[ \$(ls $BK/base/prod/$SYS/*/ | wc -l) = 4 ]"
$B/ject-pg-pitr --test > /tmp/pitr.log 2>&1 && ok "시점 복구 시험: $(tail -1 /tmp/pitr.log | grep -o '"duration_s":[0-9]*')초" || { bad "시점 복구 시험"; tail -20 /tmp/pitr.log; }
$B/ject-backup-metrics >/dev/null
check "시험·복사본 지표" bash -c "grep -q '^ject_pitr_test_last_run_success 1' /var/lib/ject/textfile/ject_backup.prom && grep -q '^ject_basebackup_last_success_timestamp_seconds' /var/lib/ject/textfile/ject_backup.prom"
$B/ject-host-metrics; check "slot 지표" grep -q 'ject_pg_slot_active{container="ject-prod-data-postgres-1",slot="ject_wal"} 1' /var/lib/ject/textfile/ject_host.prom

echo "== 실수로 지움 =="
N="$(Q ject 'SELECT count(*) FROM trip')"
sleep 2; AT="$(TZ=Asia/Seoul date '+%F %T+09')"; sleep 2
Q ject "DELETE FROM trip; UPDATE member SET withdrawn_at = now() WHERE id = 2"
fails "시간대 없는 시각 거부" $B/ject-pg-pitr "${AT%+09}"
fails "복사본보다 앞선 시각 거부" $B/ject-pg-pitr "2026-01-01 00:00:00+09"
check "앞선 시각의 이유를 알려 줌" grep -q '앞선 전체 복사본' /tmp/wal-e2e.out
T0=$(date +%s); $B/ject-pg-pitr "$AT" > /tmp/pitr.log 2>&1 && ok "지우기 직전 시각의 DB 만들기" || { bad "시점 복구"; tail -20 /tmp/pitr.log; }
check "매시 백업의 결과 기록과 섞이지 않음" bash -c "! grep -qs pitr /srv/ject/backup-status/last.json && [ -f /srv/ject/backup-status/pitr/last.json ]"
CMD="$(grep -o 'JECT_BACKUP_CONF=.*' /tmp/pitr.log || echo false)"
OUT="$(env ${CMD/ject-pg-restore/$B/ject-pg-restore} 2>&1)" && ok "운영 DB에 넣기(전체 $(( $(date +%s)-T0 ))초)" || { bad "운영 DB에 넣기"; echo "$OUT" | tail; }
check "지운 행 $N개가 돌아옴" [ "$(Q ject 'SELECT count(*) FROM trip')" = "$N" ]
check "되돌린 뒤 탈퇴한 회원 ID 출력" grep -qE '^REWITHDRAW_MEMBER_IDS=2@[0-9T:-]+Z$' <<<"$OUT"

echo "== 받는 쪽 멈춤 =="
sleep 1; AT="$(TZ=Asia/Seoul date '+%F %T+09')"; sleep 2; Q ject "INSERT INTO trip(name) VALUES ('after-at')"; Q postgres 'SELECT pg_switch_wal()' >/dev/null; until_ 20 bash -c "! find $LIVE -type f ! -name '*.partial' | grep -q ."
wal stop >/dev/null 2>&1
( sed 's/seq 1 60); do   # 5초/seq 60 60); do   # 5초/' $B/ject-pg-pitr > $B/pitr-nowait; chmod +x $B/pitr-nowait )
$B/pitr-nowait "$AT" > /tmp/pitr.log 2>&1 && grep -q '있는 WAL만으로' /tmp/pitr.log && ok "전송이 멈춰도 버킷에 있는 시각으로는 되돌림" || { bad "전송 멈춤 중 시점 복구"; tail /tmp/pitr.log; }
fails "전송이 멈추면 latest는 거부" $B/pitr-nowait latest
Q ject "INSERT INTO trip(name) VALUES ('while-down')"; Q postgres 'SELECT pg_switch_wal()' >/dev/null
check "받는 쪽이 멈춰도 DB 저장은 됨" true
$B/ject-host-metrics; check "끊김 지표" grep -q 'ject_pg_slot_active{.*} 0' /var/lib/ject/textfile/ject_host.prom
wal start >/dev/null 2>&1; LSN="$(Q postgres 'SELECT pg_current_wal_lsn()')"
until_ 30 caught_up "$LSN" && ok "다시 켜면 밀린 WAL을 이어 받음" || bad "이어 받기"

echo "== DB 서버 유실 =="
# 마지막 행은 segment를 넘기기 전이라 버킷에는 없고 앱 서버의 .partial에만 있다.
Q ject "INSERT INTO trip(name) VALUES ('last-second')"; LSN="$(Q postgres 'SELECT pg_current_wal_lsn()')"; until_ 10 caught_up "$LSN" || bad "마지막 전송"
N="$(Q ject 'SELECT count(*) FROM trip')"
wal stop >/dev/null 2>&1; docker kill "$PG" >/dev/null; data down >/dev/null 2>&1
rm -rf /srv/ject/data/postgres; mkdir -p /srv/ject/data/postgres; data up -d --wait >/dev/null 2>&1
NEW="$(Q postgres 'SELECT system_identifier FROM pg_control_system()')"; check "새 DB는 다른 DB" [ "$NEW" != "$SYS" ]
T0=$(date +%s); $B/ject-pg-pitr latest --system "$SYS" --wal-dir "$LIVE" > /tmp/pitr.log 2>&1 && ok "옛 DB를 마지막까지 되살림" || { bad "마지막까지 복구"; tail -20 /tmp/pitr.log; }
CMD="$(grep -o 'JECT_BACKUP_CONF=.*' /tmp/pitr.log || echo false)"
env ${CMD/ject-pg-restore/$B/ject-pg-restore} >/tmp/wal-e2e.out 2>&1 && ok "새 DB에 넣기(전체 $(( $(date +%s)-T0 ))초)" || { bad "새 DB에 넣기"; tail /tmp/wal-e2e.out; }
check "유실 직전 저장한 행까지 $N개" bash -c "[ \$(docker exec $PG psql -U ject_admin -d ject -Atqc 'SELECT count(*) FROM trip') = $N ] && docker exec $PG psql -U ject_admin -d ject -Atqc \"SELECT name FROM trip\" | grep -qx last-second"
check "앱 계정 권한 유지" docker run --rm --network host -e PGPASSWORD="$APP_PW" postgres:17.11-bookworm psql -h "$HOST_IP" -U ject_app -d ject -c "INSERT INTO trip(name) VALUES ('app')"
$B/ject-wal-setup "$RIP" >/dev/null; wal up -d >/dev/null 2>&1; until_ 30 attached && ok "새 DB의 WAL을 새 폴더에 받음" || bad "새 DB 연결"
check "폴더 분리" test -d "/srv/ject/wal/live/$NEW"
$B/ject-pg-basebackup >/dev/null

echo "== 보관 상한 초과 =="
Q postgres "ALTER SYSTEM SET max_slot_wal_keep_size='32MB'"; Q postgres 'SELECT pg_reload_conf()' >/dev/null
wal stop >/dev/null 2>&1
for _ in $(seq 1 8); do Q ject "INSERT INTO trip(name) VALUES ('fill')"; Q postgres 'SELECT pg_switch_wal()' >/dev/null; done; Q postgres CHECKPOINT
check "상한을 넘으면 slot만 끊김" [ "$(Q postgres "SELECT wal_status FROM pg_replication_slots")" = lost ]
check "DB 저장은 계속됨" Q ject "INSERT INTO trip(name) VALUES ('after-lost')"
$B/ject-host-metrics; check "끊김(lost) 지표" grep -q 'ject_pg_slot_lost{.*} 1' /var/lib/ject/textfile/ject_host.prom
# BACKUP.md 「WAL이 끊겼을 때」 절차
$B/ject-wal-setup "$RIP" >/dev/null; rm -f /srv/ject/wal/live/"$NEW"/*.partial; wal start >/dev/null 2>&1
until_ 40 attached && ok "slot을 다시 만들면 이어짐" || { bad "slot 재생성"; docker logs --tail 5 ject-prod-wal-receiver-1; }
fails "끊긴 구간이 있으면 옛 복사본으로 끝까지 복구하지 않음" $B/ject-pg-pitr latest
$B/ject-pg-basebackup >/dev/null; $B/ject-pg-pitr --test > /tmp/pitr.log 2>&1 && ok "새 복사본 뒤 시점 복구 정상" || { bad "새 복사본 뒤 시점 복구"; tail /tmp/pitr.log; }
check "임시 컨테이너와 파일 정리" bash -c "! docker ps -a --format '{{.Names}}' | grep -q ject-pitr && [ -z \"\$(ls -A /srv/ject/backup-tmp)\" ]"

touch /tmp/wal-e2e-stop
echo; echo "결과: PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]
