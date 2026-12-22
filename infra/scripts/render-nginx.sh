#!/usr/bin/env bash
# Nginx 설정 생성 (멱등). 인증서가 있으면 HTTPS 서버 블록을, 없으면 HTTP만 만든다.
#   운영 앱 VM: render-nginx.sh edge   (환경: /srv/ject/app/edge.env)
#   개발 VM:   render-nginx.sh dev-gateway   (DEV_FE_UPSTREAM이 비면 /etc/ject/deploy.conf 값)
# edge.env 변수: PROD_DOMAIN(선택), DEV_DOMAIN(선택), DEV_UPSTREAM(개발 VM 사설IP:8080), RELEASE_DOMAIN(선택, 개발 게이트웨이로 보냄)
#   PROD_DOMAIN·DEV_DOMAIN에는 이름을 공백으로 여러 개 쓸 수 있다(첫 이름이 대표, 뒤는 옛 이름 유지용).
set -euo pipefail
MODE="${1:?edge|dev-gateway}"
# /usr/local/sbin의 링크로 실행해도 실제 설치 위치(/opt/ject)를 기준으로 원본을 찾는다.
SRC_DIR="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"

proxy_common='
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Request-Id $request_id;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        # 배포로 사라진 컨테이너 주소에 걸리면 0.5초 안에 포기하고 다른 주소로 다시 보낸다(기본 60초).
        proxy_connect_timeout 500ms;
        proxy_read_timeout 60s;'

# 개발 게이트웨이는 운영 nginx 뒤에 있으니 앞단의 X-Forwarded-Proto를 덮어쓰면 안 된다
# (덮어쓰면 앱이 http 링크를 만들어서 Swagger가 깨짐).
PC="$proxy_common"

# 관리·관측 엔드포인트는 공개 경로로 연결하지 않는다. API 문서(Swagger)는 운영에서 항상 막는다.
deny_internal='
    if ($request_uri ~ ";") { return 400; }
    location ~* ^/(actuator|metrics|prometheus|swagger-ui|v3/api-docs|api-docs|scalar) { return 404; }'

# 개발 게이트웨이: API 문서만 Basic 인증으로 연다(팀 명세 "Swagger 임시 사용").
# 앱(ApiDocsConfig)은 /swagger-ui.html, /api-docs/**, /scalar/**에서, springdoc을 쓰면 /swagger-ui, /v3/api-docs에서 연다.
# 해시 파일이 없으면 운영과 같이 막는다. 비밀번호: setup-secrets.sh dev-swagger (사용자 ject)
dev_internal() {   # $1 = be upstream
  echo '
    if ($request_uri ~ ";") { return 400; }
    location ~* ^/(actuator|metrics|prometheus) { return 404; }'
  if [ -s /srv/ject/dev/nginx/conf.d/swagger.htpasswd ]; then
    cat <<EOF
    location ~* ^/(swagger-ui|v3/api-docs|api-docs|scalar) {
        auth_basic "JECT dev API docs";
        auth_basic_user_file /etc/nginx/conf.d/swagger.htpasswd;
        set \$be_up $1;
        proxy_pass http://\$be_up;$PC
        proxy_set_header Authorization "";
    }
EOF
  else
    echo '    location ~* ^/(swagger-ui|v3/api-docs|api-docs|scalar) { return 404; }'
  fi
}

# 영수증 인식: 원본 이미지를 디스크 임시 파일 없이 메모리에서만 받는다(Docs 지출 설계서 「영수증 이미지 처리」).
# 동시 업로드 제한(nginx.conf의 receipt_upload)에 걸리면 앱 오류 형식과 같은 JSON 503을 돌려준다. 앱이 보낸 503은 그대로 넘긴다.
receipt_location() {   # $1 = proxy_pass 줄
  cat <<EOF
    location ~ ^/api/v1/trips/[^/]+/receipt-recognitions\$ {
        # 서버는 이미지 15MB, multipart 요청 전체 16MB까지 받으므로 이 경로만 16MB에 맞춘다
        client_max_body_size 16m;
        client_body_buffer_size 16m;
        limit_conn receipt_upload 4;
        error_page 503 = @receipt_busy;
        $1
    }
    location @receipt_busy {
        default_type application/json;
        return 503 '{"code":"EXPENSE_RECOGNITION_UNAVAILABLE","message":"영수증 인식을 잠시 사용할 수 없습니다. 잠시 후 다시 시도해 주세요.","errors":null}';
    }
EOF
}

app_locations() {   # $1 = be upstream, $2 = fe upstream(비우면 be가 전부 처리), $3 = dev면 개발 게이트웨이 규칙
  local be="$1" fe="${2:-}" internal="$deny_internal"
  [ "${3:-}" = dev ] && internal="$(dev_internal "$be")"
  cat <<EOF
$internal
    location = /readyz {
        set \$be_up $be;
        proxy_pass http://\$be_up/readyz;$PC
    }
$(receipt_location "set \$be_up $be; proxy_pass http://\$be_up;$PC")
    location /api/ {
        set \$be_up $be;
        proxy_pass http://\$be_up;$PC
    }
    location / {
        set \$web_up ${fe:-$be};
        proxy_pass http://\$web_up;$PC
    }
EOF
}

tls_block() {   # $1 = cert name
  cat <<EOF
    ssl_certificate     /etc/letsencrypt/live/$1/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$1/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:SSL:5m;
    ssl_session_timeout 1d;
    add_header Strict-Transport-Security "max-age=31536000" always;
EOF
}

# 팀 Grafana는 전용 인스턴스에만 연결한다. 로그인은 공유 관리자 계정의 비밀번호 하나뿐이다.
# 두 프록시 모두 쿠키 세션에 필요한 헤더만 전달하며 요청 쿼리와 실패한 upstream URL은 기록하지 않는다.
# 운영 진입점(edge)만 실제 접속 IP를 알므로 그곳에서 로그인 횟수를 제한·기록하고 IP를 넘긴다.
grafana_locations() {   # $1 = 고정 주소 또는 검증한 개발 게이트웨이(빈 값이면 비공개), $2 = edge면 첫 단계
  cat <<'EOF'
    access_log off;
    error_log /dev/null crit;
    add_header Cache-Control "no-store" always;
    add_header Referrer-Policy no-referrer always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Robots-Tag "noindex, nofollow" always;
EOF
  if [ -z "$1" ]; then echo '    location / { return 503; }'; return; fi
  # edge는 클라이언트가 보낸 IP 헤더를 믿지 않고, 개발 게이트웨이는 edge가 넣은 값만 그대로 넘긴다.
  local ip='$http_x_real_ip' login=''
  if [ "${2:-}" = edge ]; then
    ip='$remote_addr'
    login='
        limit_req zone=grafana_login burst=5 nodelay;
        limit_req_status 429;
        access_log /dev/stdout grafana_login;'
  fi
  local proxy="
        set \$team_grafana $1;
        proxy_pass http://\$team_grafana;
        proxy_http_version 1.1;
        proxy_pass_request_headers off;
        proxy_set_header Host grafana.billit.kr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Real-IP $ip;
        proxy_set_header X-Forwarded-For $ip;
        proxy_set_header Cookie \$http_cookie;
        proxy_set_header Origin \$http_origin;
        # Grafana가 회원 여부를 검사하는 조직 선택값. 인증/역할 헤더는 전달하지 않는다.
        proxy_set_header X-Grafana-Org-Id \$http_x_grafana_org_id;
        proxy_set_header Accept \$http_accept;
        proxy_set_header Content-Type \$http_content_type;
        proxy_set_header User-Agent \$http_user_agent;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Sec-WebSocket-Key \$http_sec_websocket_key;
        proxy_set_header Sec-WebSocket-Version \$http_sec_websocket_version;
        proxy_set_header Sec-WebSocket-Protocol \$http_sec_websocket_protocol;"
  cat <<EOF
    location ~* ^/(?:metrics|api/health|login/google|debug|snapshot|api/snapshots|public-dashboards|signup|user/(?:password|invite)|api/user/(?:password|signup))(?:/|$) { return 404; }
    # 비밀번호를 받는 유일한 경로(기본 인증은 꺼져 있음).
    location = /login {$proxy$login
    }
    location / {$proxy
    }
EOF
}

# edge 설정 머리(http 문맥)에 넣는다. 로그인 시도만 IP와 함께 남긴다(Loki로 가면 IP는 가려짐).
grafana_http_context() {
  cat <<'EOF'
limit_req_zone $binary_remote_addr zone=grafana_login:1m rate=10r/m;
log_format grafana_login escape=json
  '{"time":"$time_iso8601","host":"$host","method":"$request_method","path":"$uri",'
  '"status":$status,"client_ip":"$remote_addr","request_id":"$request_id","ua":"$http_user_agent"}';
EOF
}

validate_grafana_edge() {
  [ -z "${GRAFANA_DOMAIN:-}${GRAFANA_UPSTREAM:-}" ] && return 0
  [ "${GRAFANA_DOMAIN:-}" = grafana.billit.kr ] || { echo "팀 Grafana 이름 오류" >&2; return 1; }
  [ -z "${GRAFANA_UPSTREAM:-}" ] && return 0
  # 앱 전용 8080 외에 사설 관리 포트나 외부 서버를 선택할 수 없다.
  local ip="${GRAFANA_UPSTREAM%:8080}" octet='(0|[1-9][0-9]?|1[0-9][0-9]|2[0-4][0-9]|25[0-5])'
  [ "$GRAFANA_UPSTREAM" = "${DEV_UPSTREAM:-}" ] && [ "$ip:8080" = "$GRAFANA_UPSTREAM" ] &&
    [[ "$ip" =~ ^$octet\.$octet\.$octet\.$octet$ && "$ip" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]] ||
    { echo "팀 Grafana는 기존 개발 게이트웨이만 사용할 수 있음" >&2; return 1; }
}

common_headers='
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;'

# nginx.conf는 컨테이너에 파일 단위로 마운트돼 있어서 새 파일로 갈아끼우면(새 inode) 컨테이너는 옛 파일을 본다.
# 그래서 제자리에서 내용만 덮어쓴다.
put_main_conf() {   # dest
  local src="$SRC_DIR/nginx/nginx.conf"
  # 원본이 없으면 덮어쓰기 전에 멈춘다(> 리다이렉트는 cat이 실패해도 대상 파일을 먼저 비운다).
  [ -s "$src" ] || { echo "nginx 원본 설정 없음: $src" >&2; exit 1; }
  if [ -f "$1" ]; then cat "$src" > "$1"; else install -m 0644 "$src" "$1"; fi
}

# 새 설정으로 교체한 뒤 실행 중인 Nginx로 문법 검사. 실패하면 이전 파일로 되돌리고 실패 처리.
swap_and_test() {   # file container
  local f="$1" c="$2"
  if [ -f "$f" ]; then cp -p "$f" "$f.bak"; fi
  mv "$f.new" "$f"
  if docker ps --format '{{.Names}}' | grep -qx "$c"; then
    if ! docker exec "$c" nginx -t -q; then
      if [ -f "$f.bak" ]; then mv "$f.bak" "$f"; else rm -f "$f"; fi
      echo "nginx -t 실패: 이전 설정으로 되돌림" >&2; exit 1
    fi
  fi
  rm -f "$f.bak"
}

case "$MODE" in
edge)
  ENV_FILE=/srv/ject/app/edge.env
  [ -f "$ENV_FILE" ] && . "$ENV_FILE"
  PROD_DOMAIN="${PROD_DOMAIN:-}"; DEV_DOMAIN="${DEV_DOMAIN:-}"; DEV_UPSTREAM="${DEV_UPSTREAM:-}"; RELEASE_DOMAIN="${RELEASE_DOMAIN:-}"
  validate_grafana_edge
  CERT_NAME="${CERT_NAME:-ject}"
  OUT=/srv/ject/app/nginx
  install -d "$OUT/conf.d"
  put_main_conf "$OUT/nginx.conf"
  have_cert=0
  [ -n "$PROD_DOMAIN" ] && [ -s "/srv/ject/certs/live/$CERT_NAME/fullchain.pem" ] && have_cert=1
  {
    echo "# generated by render-nginx.sh edge — 직접 수정하지 말 것"
    grafana_http_context
    # 기본 서버: ACME 응답, 헬스, 그 외 도메인 없는 요청
    cat <<EOF
server {
    listen 80 default_server;
    server_name _;
$common_headers
    location /.well-known/acme-challenge/ { root /var/www/acme; }
    location = /nginx-health { access_log off; return 200 "ok\n"; }
EOF
    if [ "$have_cert" = 1 ]; then
      echo '    location / { return 301 https://$host$request_uri; }'
    else
      # 도메인·인증서 준비 전: IP로 운영 앱 동작을 확인할 수 있게 HTTP로 프록시한다.
      app_locations "be:8080" "${PROD_FE_UPSTREAM:-}"
    fi
    echo "}"
    if [ -n "${GRAFANA_DOMAIN:-}" ]; then
      cat <<EOF
server {
    listen 80;
    server_name $GRAFANA_DOMAIN;
    access_log off;
    error_log /dev/null crit;
    location /.well-known/acme-challenge/ { root /var/www/acme; }
    location / { return 301 https://$GRAFANA_DOMAIN\$uri; }
}
EOF
    fi
    if [ "$have_cert" = 1 ]; then
      cat <<EOF
server {
    listen 443 ssl;
    http2 on;
    server_name $PROD_DOMAIN;
$(tls_block "$CERT_NAME")
$common_headers
$(app_locations "be:8080" "${PROD_FE_UPSTREAM:-}")
}
EOF
      if [ -n "$DEV_DOMAIN" ] && [ -n "$DEV_UPSTREAM" ]; then
        cat <<EOF
server {
    listen 443 ssl;
    http2 on;
    server_name $DEV_DOMAIN $RELEASE_DOMAIN;
$(tls_block "$CERT_NAME")
$common_headers
    add_header X-Robots-Tag "noindex, nofollow" always;
$(receipt_location "proxy_pass http://$DEV_UPSTREAM;$proxy_common")
    location / {
        proxy_pass http://$DEV_UPSTREAM;$proxy_common
    }
}
EOF
      fi
      if [ -n "${GRAFANA_DOMAIN:-}" ] && [ -s /srv/ject/certs/live/ject-grafana/fullchain.pem ]; then
        cat <<EOF
server {
    listen 443 ssl;
    http2 on;
    server_name $GRAFANA_DOMAIN;
$(tls_block ject-grafana)
$(grafana_locations "${GRAFANA_UPSTREAM:-}" edge)
}
EOF
      fi
      # 알 수 없는 호스트로 들어온 HTTPS 요청은 끊는다.
      cat <<EOF
server {
    listen 443 ssl default_server;
    server_name _;
$(tls_block "$CERT_NAME")
    return 444;
}
EOF
    fi
  } > "$OUT/conf.d/ject.conf.new"
  swap_and_test "$OUT/conf.d/ject.conf" ject-edge-nginx-1
  echo "rendered edge (https=$have_cert prod=${PROD_DOMAIN:-none} dev=${DEV_DOMAIN:-none} release=${RELEASE_DOMAIN:-none})"
  ;;
dev-gateway)
  # 손으로 다시 생성해도 / 가 BE로 바뀌지 않게 배포 설정(ject-deploy가 읽는 값)을 쓴다.
  [ -n "${DEV_FE_UPSTREAM:-}" ] || DEV_FE_UPSTREAM="$(sed -n 's/^DEV_FE_UPSTREAM=//p' /etc/ject/deploy.conf 2>/dev/null | tail -n 1)"
  PC="${proxy_common//\$scheme/\$ject_forwarded_proto}"
  team_upstream=""
  if [ -e /etc/ject/team-grafana-domain ]; then
    [ "$(cat /etc/ject/team-grafana-domain)" = grafana.billit.kr ] || { echo "팀 Grafana 이름 오류" >&2; exit 1; }
    team_upstream=team-grafana:3000
  fi
  OUT=/srv/ject/dev/nginx
  install -d "$OUT/conf.d"
  put_main_conf "$OUT/nginx.conf"
  {
    echo "# generated by render-nginx.sh dev-gateway — 직접 수정하지 말 것"
    cat <<EOF
server {
    listen 8080 default_server;
    server_name _;
$common_headers
    location = /nginx-health { access_log off; return 200 "ok\n"; }
$(app_locations "be:8080" "${DEV_FE_UPSTREAM:-}" dev)
}
# release 시험 환경(ject-release). 꺼져 있으면 release-be 이름을 못 찾아 502가 나므로 안내 JSON으로 바꾼다.
server {
    listen 8080;
    server_name ~^release\.;
$common_headers
    error_page 502 504 = @release_off;
    location @release_off {
        default_type application/json;
        return 503 '{"code":"COMMON_SERVICE_UNAVAILABLE","message":"release 서버가 꺼져 있습니다.","errors":null}';
    }
$(app_locations "release-be:8080" "" dev)
}
# 팀 Grafana가 꺼져도 기본 개발 앱으로 넘어가지 않는다.
server {
    listen 8080;
    server_name grafana.billit.kr;
$(grafana_locations "$team_upstream")
}
EOF
  } > "$OUT/conf.d/dev.conf.new"
  swap_and_test "$OUT/conf.d/dev.conf" ject-dev-gateway-nginx-1
  echo "rendered dev-gateway"
  ;;
*) echo "unknown mode $MODE" >&2; exit 2 ;;
esac
