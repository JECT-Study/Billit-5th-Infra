#!/usr/bin/env bash
# infra/ 묶음을 VM에 설치한다(멱등). 관리자 PC에서 infra/를 /tmp/ject-infra로 복사한 뒤:
#   sudo bash /tmp/ject-infra/scripts/install-role.sh <prod-app|prod-data|dev>
# 이 스크립트는 서비스를 시작하지 않는다. 시작 절차는 infra/README.md의 순서를 따른다.
set -euo pipefail
ROLE="${1:?prod-app|prod-data|dev}"
GHCR_OWNER="${2:?GHCR 소유자(소문자) — 배포 허용 이미지를 ghcr.io/<owner>/ject- 로 제한}"
[[ "$GHCR_OWNER" =~ ^[a-z0-9-]+$ ]] || { echo "GHCR 소유자 형식 오류" >&2; exit 2; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
install -d -m 0755 /opt/ject/bin /opt/ject/compose /opt/ject/compose/initdb /etc/ject

install -m 0755 "$SRC/scripts/setup-secrets.sh" /opt/ject/bin/setup-secrets.sh
install -m 0755 "$SRC/scripts/ject-user" /opt/ject/bin/ject-user

# Nginx가 있는 서버(운영 앱, 개발)만. render-nginx.sh는 SRC_DIR/nginx/nginx.conf를 읽으므로 /opt/ject 아래에 같은 구조를 둔다.
install_nginx_tools() {
  install -d -m 0755 /opt/ject/nginx
  install -m 0755 "$SRC/scripts/render-nginx.sh" /opt/ject/bin/render-nginx.sh
  install -m 0644 "$SRC/nginx/nginx.conf" /opt/ject/nginx/nginx.conf
}

# 운영 2대: 취급자 접속 기록(SSH·sudo, 운영 DB 사람 계정)을 매일 ject-access-logs 버킷에 올린다(팀 개인정보 내부 관리계획, 1년 보관).
install_access_log_ship() {
  install -m 0755 "$SRC/scripts/ject-access-log-ship" /opt/ject/bin/
  install -m 0644 "$SRC/systemd/ject-access-log-ship."{service,timer} /etc/systemd/system/
  if [ ! -x /opt/ject/oci-cli/bin/oci ]; then
    python3 -m venv /opt/ject/oci-cli
    /opt/ject/oci-cli/bin/pip install -q --upgrade pip oci-cli
  fi
  systemctl daemon-reload
  systemctl enable --now ject-access-log-ship.timer >/dev/null
}

# Grafana가 못 알리는 장애(Grafana·개발 VM 자체가 죽은 경우)를 Discord로 알리는 확인 타이머.
# /etc/ject/obs-watch.env와 웹후크 파일이 있어야 돈다(observability/ALERT-RUNBOOK.md 「알림 경로와 사각지대」).
install_obs_watch() {
  install -m 0755 "$SRC/scripts/ject-obs-watch" "$SRC/scripts/ject-demo-watch" /opt/ject/bin/
  install -m 0644 "$SRC/systemd/ject-obs-watch."{service,timer} /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now ject-obs-watch.timer >/dev/null
}

# 운영 앱 VM: OCI 알람 상태를 읽어 Discord로 전달한다(인스턴스 권한 read alarms, oci/storage_iam.tf).
install_oci_alarm_watch() {
  install -m 0755 "$SRC/scripts/ject-oci-alarm-watch" /opt/ject/bin/
  install -m 0644 "$SRC/systemd/ject-oci-alarm-watch."{service,timer} /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now ject-oci-alarm-watch.timer >/dev/null
}

case "$ROLE" in
prod-app)
  install_access_log_ship
  install_obs_watch
  install_oci_alarm_watch
  install_nginx_tools
  install -m 0755 "$SRC/scripts/ject-deploy" "$SRC/scripts/ject-deploy-gate" "$SRC/scripts/ject-deploy-key" /opt/ject/bin/
  install -m 0755 "$SRC/scripts/ject-cert" "$SRC/scripts/ject-domain" /opt/ject/bin/
  install -m 0644 "$SRC/compose/prod-edge.yaml" "$SRC/compose/prod-app.yaml" "$SRC/compose/prod-wal.yaml" /opt/ject/compose/
  install -m 0755 "$SRC/scripts/ject-wal-ship" /opt/ject/bin/
  install -d -m 0700 /srv/ject/wal /srv/ject/wal/sent; install -d -m 0700 -o 999 -g 999 /srv/ject/wal/live
  install -m 0644 "$SRC/systemd/ject-wal-ship."{service,timer} /etc/systemd/system/
  install -m 0644 "$SRC/systemd/ject-certbot-renew.service" "$SRC/systemd/ject-certbot-renew.timer" /etc/systemd/system/
  docker network inspect ject-prod-net >/dev/null 2>&1 || docker network create ject-prod-net >/dev/null
  install -d /srv/ject/app/nginx/conf.d
  [ -f /srv/ject/app/edge.env ] || printf 'PROD_DOMAIN=\nDEV_DOMAIN=\nDEV_UPSTREAM=\nCERT_NAME=ject\nACME_EMAIL=\n' > /srv/ject/app/edge.env
  systemctl daemon-reload
  systemctl enable --now ject-certbot-renew.timer ject-wal-ship.timer >/dev/null ;;
prod-data)
  install_access_log_ship
  install -m 0755 "$SRC/scripts/ject-db-person" /opt/ject/bin/
  install -m 0755 "$SRC/scripts/ject-pg-backup" "$SRC/scripts/ject-pg-restore-test" "$SRC/scripts/ject-pg-restore" \
    "$SRC/scripts/ject-wal-setup" "$SRC/scripts/ject-pg-basebackup" "$SRC/scripts/ject-pg-pitr" /opt/ject/bin/
  install -m 0644 "$SRC/compose/prod-data.yaml" /opt/ject/compose/
  install -m 0755 "$SRC/compose/initdb/10-app-role.sh" /opt/ject/compose/initdb/
  install -m 0755 "$SRC/scripts/ject-backup-metrics" /opt/ject/bin/
  install -m 0644 "$SRC/systemd/ject-pg-backup."{service,timer} "$SRC/systemd/ject-pg-restore-test."{service,timer} "$SRC/systemd/ject-backup-metrics.service" \
    "$SRC/systemd/ject-pg-basebackup."{service,timer} "$SRC/systemd/ject-pg-pitr-test."{service,timer} /etc/systemd/system/
  if [ ! -x /opt/ject/oci-cli/bin/oci ]; then
    python3 -m venv /opt/ject/oci-cli
    /opt/ject/oci-cli/bin/pip install -q --upgrade pip oci-cli
  fi
  [ -f /etc/ject/backup.conf ] || printf 'BUCKET=ject-db-backups\nPREFIX=postgres/prod\n' > /etc/ject/backup.conf
  # 시점 복구가 만든 백업은 폴더와 결과 기록을 따로 써서 매시 백업의 latest와 경보에 섞이지 않게 한다.
  printf 'BUCKET=ject-db-backups\nPREFIX=postgres/pitr\nSTATUS_DIR=/srv/ject/backup-status/pitr\n' > /etc/ject/backup-pitr.conf
  systemctl daemon-reload
  systemctl enable --now ject-pg-backup.timer ject-pg-restore-test.timer ject-pg-basebackup.timer ject-pg-pitr-test.timer >/dev/null
  systemctl enable ject-backup-metrics.service >/dev/null
  systemctl start ject-backup-metrics.service ;;
dev)
  install_nginx_tools
  install_obs_watch
  install -m 0755 "$SRC/scripts/ject-deploy" "$SRC/scripts/ject-deploy-gate" "$SRC/scripts/ject-deploy-key" /opt/ject/bin/
  install -m 0755 "$SRC/scripts/ject-domain" /opt/ject/bin/
  install -m 0644 "$SRC/compose/dev-data.yaml" "$SRC/compose/dev-app.yaml" "$SRC/compose/dev-gateway.yaml" "$SRC/compose/release.yaml" /opt/ject/compose/
  install -m 0755 "$SRC/scripts/ject-release" /opt/ject/bin/
  install -m 0755 "$SRC/compose/initdb/10-app-role.sh" /opt/ject/compose/initdb/
  install -d /opt/ject/compose/postgres-cron
  install -m 0644 "$SRC/compose/postgres-cron/Dockerfile" /opt/ject/compose/postgres-cron/
  docker network inspect ject-dev-net >/dev/null 2>&1 || docker network create ject-dev-net >/dev/null
  # 팀 Grafana와 개발 게이트웨이만 쓰는 망. 외부로 나가는 경로가 없다.
  docker network inspect ject-team-grafana-edge >/dev/null 2>&1 || docker network create --internal ject-team-grafana-edge >/dev/null
  install -d /srv/ject/dev/nginx/conf.d
  # 개발 게이트웨이는 VM 사설 IP에만 바인딩한다(ject-deploy와 compose가 같은 값을 읽음).
  [ -f /etc/ject/host.env ] || echo "DEV_BIND_IP=$(hostname -I | awk '{print $1}')" > /etc/ject/host.env
  # 관측 스택(ject-obs): Prometheus·Loki·Grafana·obs-gateway 설정과 데이터 디렉터리
  O="$SRC/observability"
  install -m 0644 "$SRC/compose/obs.yaml" /opt/ject/compose/
  install -d -m 0755 /etc/ject/prometheus /etc/ject/loki /etc/ject/obs-gateway/conf.d /etc/ject/grafana
  install -m 0644 "$O/prometheus/prometheus.yml" /etc/ject/prometheus/prometheus.yml
  install -m 0644 "$O/loki/loki.yaml" /etc/ject/loki/loki.yaml
  install -m 0644 "$SRC/nginx/nginx.conf" /etc/ject/obs-gateway/nginx.conf
  install -m 0644 "$O/gateway/obs-gateway.conf" /etc/ject/obs-gateway/conf.d/obs-gateway.conf
  rm -rf /etc/ject/grafana/provisioning /etc/ject/grafana/dashboards
  cp -R "$O/grafana/provisioning" "$O/grafana/dashboards" /etc/ject/grafana/
  chmod -R a+rX /etc/ject/grafana
  install -d -m 0750 -o 65534 -g 65534 /srv/ject/observability/prometheus
  install -d -m 0750 -o 10001 -g 10001 /srv/ject/observability/loki
  install -d -m 0750 -o 472 -g 472 /srv/ject/observability/grafana
  # 알림 중계(호스트 systemd, 127.0.0.1:9095): oci SDK가 든 가상환경을 쓴다
  if [ ! -x /opt/ject/oci-cli/bin/oci ]; then
    python3 -m venv /opt/ject/oci-cli
    /opt/ject/oci-cli/bin/pip install -q --upgrade pip oci-cli
  fi
  install -m 0755 "$O/relay/ject-alert-relay" /opt/ject/bin/ject-alert-relay
  install -m 0644 "$SRC/systemd/ject-alert-relay.service" "$SRC/systemd/ject-demo-watch.service" /etc/systemd/system/
  [ -f /etc/ject/alert-relay.env ] || printf 'ALERT_TOPIC_ID=\nRELAY_LISTEN=127.0.0.1:9095\n' > /etc/ject/alert-relay.env
  systemctl daemon-reload
  systemctl enable --now ject-demo-watch.service >/dev/null ;;
*) echo "unknown role" >&2; exit 2 ;;
esac

# ---- 공통: 수집기(ject-agent = Node Exporter + Alloy) ------------------------------
# 역할별 Alloy 설정: 공통 + 앱 지표(prod-app, dev) + 관측 도구·공인 주소 시험(dev)
install -m 0644 "$SRC/compose/agent.yaml" /opt/ject/compose/
install -d -m 0755 /etc/ject/alloy /var/lib/ject/textfile
# 컨테이너·DB 지표(3대 공통): 1분마다 textfile로 쓴다.
install -m 0755 "$SRC/scripts/ject-host-metrics" /opt/ject/bin/
install -m 0644 "$SRC/systemd/ject-host-metrics."{service,timer} /etc/systemd/system/
systemctl daemon-reload; systemctl enable --now ject-host-metrics.timer >/dev/null
install -d -m 0700 /srv/ject/observability/alloy
rm -f /etc/ject/alloy/*.alloy
install -m 0644 "$SRC/observability/alloy/common.alloy" /etc/ject/alloy/
case "$ROLE" in prod-app|dev) install -m 0644 "$SRC/observability/alloy/app.alloy" /etc/ject/alloy/ ;; esac
[ "$ROLE" = dev ] && install -m 0644 "$SRC/observability/alloy/obs.alloy" /etc/ject/alloy/
# /etc/ject/obs.env: 수집기 환경(호스트 이름·환경·보낼 주소). 이미 있으면 유지한다(setup-secrets.sh obs-env가 만든다).
true

# 배포 허용 이미지: ghcr.io/<owner>/ject- 로 시작하는 것만
[ -f /etc/ject/deploy.conf ] || printf 'ALLOWED_IMAGE_PREFIX=ghcr.io/%s/ject-\nMIN_FREE_PCT=15\nWAIT_TIMEOUT=180\nKEEP_IMAGES=3\n' "$GHCR_OWNER" > /etc/ject/deploy.conf

# sudo의 secure_path에 /opt/ject/bin이 없어서, `sudo ject-deploy`처럼 이름만 쳐도 되게 링크를 둔다
for f in /opt/ject/bin/*; do ln -sfn "$f" "/usr/local/sbin/${f##*/}"; done
echo "installed role=$ROLE"
