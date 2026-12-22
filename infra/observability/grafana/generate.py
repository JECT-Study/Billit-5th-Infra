#!/usr/bin/env python3
"""JECT Grafana 알림 규칙·대시보드 생성기(표준 라이브러리만).

    python3 infra/observability/grafana/generate.py

생성물(직접 고치지 말고 이 파일을 고친 뒤 다시 실행한다):
  provisioning/alerting/rules.yaml   알림 규칙(폴더 JECT)
  dashboards/ject-*.json             대시보드 3개(개요·앱·로그)

알림 기준은 docs/인프라-설계.md 「알림 초기값」을 따른다. 수치는 초기값이며 실제 부하·소음을 보고 조정한다.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PROM = "prom"
LOKI = "loki"

NODE_HOSTS = ["prod-app", "prod-data", "dev"]
APP_HOSTS = ["prod-app", "dev"]


TASK_FAILED = 'tasks_scheduled_execution_seconds_count{outcome!="SUCCESS"}'


def expected(hosts):
    return " or ".join(f'label_replace(vector(1), "host", "{h}", "", "")' for h in hosts)


def rule(uid, title, expr, op, threshold, for_, severity, summary, description, ds=PROM, rng=600, nodata="OK"):
    model = {"refId": "A", "expr": expr, "instant": True, "intervalMs": 30000, "maxDataPoints": 43200}
    if ds == LOKI:
        model = {"refId": "A", "expr": expr, "queryType": "instant", "intervalMs": 30000, "maxDataPoints": 43200}
    return {
        "uid": uid,
        "title": title,
        "condition": "C",
        "data": [
            {"refId": "A", "relativeTimeRange": {"from": rng, "to": 0}, "datasourceUid": ds, "model": model},
            {
                "refId": "C",
                "datasourceUid": "__expr__",
                "model": {
                    "refId": "C",
                    "type": "threshold",
                    "expression": "A",
                    "conditions": [{"evaluator": {"type": op, "params": [threshold]}}],
                },
            },
        ],
        "noDataState": nodata,
        "execErrState": "Alerting",
        "for": for_,
        "labels": {"severity": severity},
        "annotations": {"summary": summary, "description": description},
        "isPaused": False,
    }


HOST = "{{ $labels.host }}"
VAL = "{{ $values.A.Value }}"

RULES = {
    "ject-infra": [
        rule("ject-host-down", "서버 지표 끊김",
             f'({expected(NODE_HOSTS)}) unless on(host) (last_over_time(up{{job="node"}}[2m]) == 1)',
             "gt", 0, "2m", "critical",
             f"{HOST} 서버의 지표가 2분 넘게 들어오지 않습니다",
             "VM 정지, Alloy·Node Exporter 중지, 개발·모니터링 VM으로 가는 네트워크(NSG 9090) 문제일 수 있습니다. "
             "docker compose -p ject-agent ps, OCI 콘솔 인스턴스 상태를 확인하세요."),
        rule("ject-disk-80", "디스크 80% 초과",
             '100 * (1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"})',
             "gt", 80, "5m", "warning",
             f"{HOST} 디스크 사용률 {VAL}%",
             "로그·이미지·DB 증가량을 확인하세요(docker system df, du -sh /srv/ject/*). 무료 블록 200GB를 다 써서 디스크를 늘릴 수 없습니다."),
        rule("ject-disk-90", "디스크 90% 초과",
             '100 * (1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"})',
             "gt", 90, "2m", "critical",
             f"{HOST} 디스크 사용률 {VAL}% (긴급)",
             "배포는 여유 15% 미만에서 거부됩니다. 오래된 이미지·로그를 정리하세요(실행·복구용 이미지는 남김)."),
        rule("ject-memory-low", "가용 메모리 15% 미만",
             '100 * node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes',
             "lt", 15, "5m", "warning",
             f"{HOST} 가용 메모리 {VAL}%",
             "컨테이너별 사용량(docker stats --no-stream)과 메모리 상한을 확인하세요."),
        rule("ject-cpu-high", "CPU 85% 초과(10분)",
             # I/O 대기(iowait)는 CPU 포화가 아니므로 idle과 함께 뺀다(재부팅 직후 iowait로 85%를 넘는 오탐을 실측).
             '100 * (1 - avg by(host) (sum by(host, cpu) (rate(node_cpu_seconds_total{mode=~"idle|iowait"}[5m]))))',
             "gt", 85, "10m", "warning",
             f"{HOST} CPU 사용률 {VAL}%",
             "VM당 1 OCPU입니다. 개발 앱·백업·부하 시험이 겹쳤는지 확인하세요."),
    ],
    "ject-backup": [
        rule("ject-backup-failed", "운영 DB 백업 실패",
             '1 - ject_backup_last_run_success', "gt", 0, "0s", "warning",
             "운영 DB 백업이 실패했습니다",
             "운영 데이터 VM: sudo cat /srv/ject/backup-status/last.json, journalctl -u ject-pg-backup. "
             "고친 뒤 sudo systemctl start ject-pg-backup 으로 다시 실행하세요."),
        rule("ject-backup-stale", "운영 DB 백업 2시간 30분 넘게 성공 없음",
             # 지표가 아예 없을 때(999)는 운영 데이터 VM이 보일 때만 울린다(VM·수집기가 죽은 경우는 「서버 지표 끊김」이 맡는다 — 중복 방지)
             '((time() - ject_backup_last_success_timestamp_seconds) / 3600) or on() '
             '(999 * (absent(ject_backup_last_success_timestamp_seconds) and on() (count(last_over_time(up{job="node", host="prod-data"}[2m]) == 1) > 0)))',
             "gt", 2.5, "0s", "critical",
             f"마지막 백업 성공 후 {VAL}시간(999는 백업 지표 없음)",
             "매시 5분 백업이 돌지 않았거나 실패했습니다. 데이터 손실 목표(1시간)를 넘었습니다. ject-pg-backup.timer와 백업 지표 파일(/var/lib/ject/textfile)을 확인하세요."),
        rule("ject-restore-test-failed", "백업 복원 시험 실패",
             '1 - ject_restore_test_last_run_success', "gt", 0, "0s", "critical",
             "주간 백업 복원 시험이 실패했습니다",
             "운영 데이터 VM: sudo cat /srv/ject/backup-status/restore-last.json, journalctl -u ject-pg-restore-test."),
        # 지표가 없을 때(999)는 그 서버의 지표가 들어올 때만 울린다(서버가 죽은 경우는 「서버 지표 끊김」이 맡는다).
        rule("ject-wal-receiver-down", "운영 DB WAL 전송 끊김",
             '(1 - ject_pg_slot_active{job="node",slot="ject_wal"}) or on(host) '
             '(999 * (last_over_time(up{job="node",host="prod-data"}[2m]) == 1) unless on(host) ject_pg_slot_active{job="node",slot="ject_wal"})',
             "gt", 0, "5m", "warning",
             "운영 앱 서버가 운영 DB의 WAL을 5분 넘게 받지 못했습니다",
             "이 동안 DB 서버를 잃으면 마지막 전송 뒤의 데이터가 사라집니다. DB와 앱은 계속 동작합니다. "
             "운영 앱 VM: docker logs --tail 20 ject-prod-wal-receiver-1. 절차는 infra/BACKUP.md 「WAL이 끊겼을 때」."),
        rule("ject-wal-retained", "운영 DB에 못 보낸 WAL 2GB 초과",
             'ject_pg_slot_retained_bytes{job="node",slot="ject_wal"} / 1073741824', "gt", 2, "1m", "warning",
             f"운영 DB 서버에 아직 보내지 못한 WAL이 {VAL}GB 쌓였습니다",
             "10GB를 넘으면 DB 디스크를 지키려고 WAL 백업이 끊깁니다. 받는 쪽(ject-prod-wal-receiver-1)을 먼저 살리세요."),
        rule("ject-wal-lost", "운영 DB WAL 백업 끊김",
             'ject_pg_slot_lost{job="node",slot="ject_wal"}', "gt", 0, "0s", "critical",
             "못 보낸 WAL이 10GB를 넘어 WAL 백업이 끊겼습니다",
             "새 전체 복사본을 받기 전까지 시점 복구를 할 수 없습니다. infra/BACKUP.md 「WAL이 끊겼을 때」대로 slot을 다시 만들고 전체 복사본을 받으세요."),
        rule("ject-wal-ship-stale", "WAL 업로드 15분 넘게 성공 없음",
             '((time() - ject_wal_ship_last_success_timestamp_seconds{job="node"}) / 60) or on(host) '
             '(999 * (last_over_time(up{job="node",host="prod-app"}[2m]) == 1) unless on(host) ject_wal_ship_last_success_timestamp_seconds{job="node"})',
             "gt", 15, "0s", "warning",
             f"마지막 WAL 업로드 성공 후 {VAL}분(999는 지표 없음)",
             "받은 WAL이 운영 앱 서버에만 있습니다. 운영 앱 VM: journalctl -u ject-wal-ship -n 30."),
        rule("ject-basebackup-stale", "운영 DB 전체 복사본 26시간 넘게 성공 없음",
             '((time() - ject_basebackup_last_success_timestamp_seconds{job="node"}) / 3600) or on(host) '
             '(999 * (last_over_time(up{job="node",host="prod-data"}[2m]) == 1) unless on(host) ject_basebackup_last_success_timestamp_seconds{job="node"})',
             "gt", 26, "5m", "warning",
             f"마지막 전체 복사본 성공 후 {VAL}시간(999는 지표 없음)",
             "시점 복구에 이어 붙일 WAL이 길어져 복구가 느려집니다. 7일을 넘으면 시점 복구를 할 수 없습니다. "
             "운영 데이터 VM: journalctl -u ject-pg-basebackup, sudo systemctl start ject-pg-basebackup."),
        rule("ject-pitr-test-failed", "시점 복구 시험 실패",
             '1 - ject_pitr_test_last_run_success', "gt", 0, "0s", "critical",
             "주간 시점 복구 시험이 실패했습니다",
             "운영 데이터 VM: sudo cat /srv/ject/backup-status/pitr-last.json, journalctl -u ject-pg-pitr-test."),
        rule("ject-pitr-test-stale", "시점 복구 시험 8일 넘게 없음",
             '((time() - ject_pitr_test_last_run_timestamp_seconds{job="node"}) / 86400) or on(host) '
             '(999 * (last_over_time(up{job="node",host="prod-data"}[2m]) == 1) unless on(host) ject_pitr_test_last_run_timestamp_seconds{job="node"})',
             "gt", 8, "5m", "warning",
             f"마지막 시점 복구 시험 후 {VAL}일(999는 지표 없음)",
             "매주 일요일 05:50 KST에 돕니다. 운영 데이터 VM: systemctl list-timers ject-pg-pitr-test.timer."),
        rule("ject-dev-pgcron-stale", "개발 DB 가입 중 회원 정리 26시간 넘게 성공 없음",
             'sum(count_over_time({host="dev", project="ject-dev-data", service="postgres"} |= "event=pending_member_expired_deleted" [26h]))',
             "lt", 1, "10m", "warning", "개발 DB pg_cron 작업(delete-expired-pending-members)이 26시간 넘게 성공 로그를 남기지 않았습니다",
             "pg_cron 실패는 서버 로그에 남지 않습니다. 개발 VM에서 postgres DB의 cron.job_run_details(status=failed)와 "
             "docker logs ject-dev-data-postgres-1의 ERROR를 확인하세요. 절차는 infra/README.md 「개발 DB pg_cron」.",
             ds=LOKI, rng=93600, nodata="Alerting"),
    ],
    "ject-access-log": [
        rule("ject-access-log-ship-stale", "접속 기록 업로드 26시간 넘게 성공 없음",
             # 지표가 없을 때(999)는 그 서버의 지표가 들어올 때만 울린다(서버가 죽은 경우는 「서버 지표 끊김」이 맡는다).
             '((time() - ject_access_log_ship_last_success_timestamp_seconds{job="node"}) / 3600) or on(host) '
             '(999 * ((last_over_time(up{job="node",host=~"prod-app|prod-data"}[2m]) == 1) '
             'unless on(host) ject_access_log_ship_last_success_timestamp_seconds{job="node"}))',
             "gt", 26, "5m", "warning",
             f"{HOST} 접속 기록 업로드 {VAL}시간째 성공 없음(999는 지표 없음)",
             "매일 00:30 KST 업로드가 돌지 않았거나 실패했습니다. 해당 서버: journalctl -u ject-access-log-ship. "
             "고친 뒤 sudo ject-access-log-ship <빠진 날짜>로 그날치를 올리세요(infra/access/README.md 「접속 기록과 분기 점검」). "
             "서버 journald는 약 5주만 남습니다."),
    ],
    "ject-restore-freshness": [
        rule("ject-restore-test-stale", "주간 복원 시험 오래됨 또는 지표 누락",
             '(up{job="node",host="prod-data"} == 1 '
             'and (time() - timestamp(up{job="node",host="prod-data"}) < 180)) '
             'unless on(host) (ject_restore_test_last_run_timestamp_seconds{job="node",host="prod-data"} > 0 '
             'and (time() - ject_restore_test_last_run_timestamp_seconds{job="node",host="prod-data"} <= 8 * 86400) '
             'and (ject_restore_test_last_run_timestamp_seconds{job="node",host="prod-data"} <= time()) '
             'and (time() - timestamp(ject_restore_test_last_run_timestamp_seconds{job="node",host="prod-data"}) < 180))',
             "gt", 0, "5m", "warning",
             "주간 복원 시험 기록이 오래되었거나 유효한 지표가 없습니다",
             "매주 일요일 05:20 KST 일정에 대해 최대 8일 경과를 감시합니다. "
             "지표 누락·180초 이상 오래된 표본·미래 시각도 경고합니다. "
             "ject-pg-restore-test.timer와 restore-last.json을 읽기 전용으로 확인하세요. "
             "최근 실행은 복원 성공 증거가 아니며 기존 실패 경보를 함께 확인합니다."),
    ],
    "ject-external": [
        rule("ject-probe-fail", "공인 주소 접속 실패",
             # 두 대상을 각각 유지한다. 180초 이상 오래된 성공 표본도 누락으로 처리한다.
             '(min by(target) (probe_success{job=~"integrations/blackbox/(dev|prod)",host="dev",target=~"dev|prod"} '
             'and (time() - timestamp(probe_success{job=~"integrations/blackbox/(dev|prod)",host="dev",target=~"dev|prod"}) < 180))) '
             'or on(target) (label_replace(vector(0), "target", "dev", "", "") '
             'or label_replace(vector(0), "target", "prod", "", ""))', "lt", 1, "3m", "critical",
             "{{ $labels.target }} 공인 주소(/readyz) 접속 실패",
             "개발·모니터링 VM에서 NAT를 거쳐 공인 HTTPS 주소를 1분마다 시험합니다. 대상별 실패·누락·180초 이상 오래된 표본을 감지합니다. 운영 Nginx·인증서·앱 readiness(DB·Redis)를 확인하세요. "
             "OCI Health Checks는 무료가 아니어서 이 시험으로 대신합니다."),
        rule("ject-cert-expiry", "인증서 만료 14일 이내",
             '(probe_ssl_earliest_cert_expiry - time()) / 86400', "lt", 14, "0s", "warning",
             "{{ $labels.target }} 인증서 만료까지 {{ $values.A.Value }}일",
             "자동 갱신(ject-certbot-renew.timer, 만료 30일 전부터 시도)이 실패하고 있습니다. sudo /opt/ject/bin/ject-cert renew 로그를 확인하세요."),
    ],
    "ject-observability": [
        rule("ject-obs-component-down", "관측 도구 수집 실패 또는 누락",
             '(' + ' or '.join(f'label_replace(label_replace(vector(1), "host", "dev", "", ""), "component", "{c}", "", "")'
                               for c in ("grafana", "loki", "prometheus")) + ') '
             'unless on(host,component) (up{job="obs",host="dev",component=~"grafana|loki|prometheus"} == 1 '
             'and (time() - timestamp(up{job="obs",host="dev",component=~"grafana|loki|prometheus"}) < 180)) '
             'and on(host) (up{job="node",host="dev"} == 1 and (time() - timestamp(up{job="node",host="dev"}) < 180))',
             "gt", 0, "2m", "critical", "{{ $labels.component }} 관측 지표 수집 실패",
             "초기값: 180초 신선도와 2분 지속을 확인합니다. 개발 노드 지표가 살아 있을 때만 울립니다. "
             "Grafana/Prometheus 자체가 완전히 멈추면 이 내부 경보도 전달하지 못하므로 OCI 직접 이메일 경로를 유지합니다."),
        rule("ject-metrics-write-failed", "메트릭 전송 실패 증가",
             'sum by(host) (increase(prometheus_remote_storage_samples_failed_total{job="integrations/self",host=~"dev|prod-app|prod-data"}[5m])) '
             'and on(host) (up{job="node",host=~"dev|prod-app|prod-data"} == 1 '
             'and (time() - timestamp(up{job="node",host=~"dev|prod-app|prod-data"}) < 180))',
             "gt", 0, "2m", "warning", f"{HOST} 메트릭 전송 실패 증가",
             "초기값: 최근 5분 실패 증가가 2분 지속될 때 확인합니다. Alloy remote-write·인증·수신기 상태를 확인하세요. "
             "노드 미수집은 서버 지표 끊김 경보가 담당하며, 이 규칙만으로 모든 전송 손실을 보장하지 않습니다."),
        rule("ject-logs-write-dropped", "로그 전송 폐기 증가",
             'sum by(host) (increase(loki_write_dropped_entries_total{job="integrations/self",host=~"dev|prod-app|prod-data"}[5m])) '
             'and on(host) (up{job="node",host=~"dev|prod-app|prod-data"} == 1 '
             'and (time() - timestamp(up{job="node",host=~"dev|prod-app|prod-data"}) < 180))',
             "gt", 0, "2m", "warning", f"{HOST} Loki 전송 로그 폐기 증가",
             "초기값: 최근 5분 폐기 증가가 2분 지속될 때 확인합니다. Loki 수신 제한·인증·전송 오류를 확인하고 원본 로그를 알림에 복사하지 않습니다. "
             "정상 마스킹/drop 처리와 전송 실패 카운터를 구분합니다."),
    ],
    "ject-memory": [
        rule("ject-oom-kill", "메모리 부족으로 프로그램 강제 종료",
             'increase(node_vmstat_oom_kill{job="node"}[15m])', "gt", 0, "0s", "warning",
             f"{HOST} 메모리 부족으로 프로그램 강제 종료",
             "sudo journalctl -k --since -1h | grep -i oom 으로 어떤 프로그램인지 확인하세요. "
             "컨테이너 메모리 상한을 넘긴 경우와 서버 전체 메모리가 모자란 경우가 있습니다."),
    ],
    "ject-container": [
        rule("ject-container-restart", "컨테이너가 저절로 다시 시작됨",
             'increase(ject_container_restart_count[15m])', "gt", 0, "0s", "warning",
             f"{HOST} {{{{ $labels.container }}}} 15분 안에 {VAL}번 다시 시작",
             "죽어서 Docker가 다시 띄운 것입니다(배포는 세지 않음). sudo docker logs --tail 200 <컨테이너>와 "
             "ject_container_oom_killed 값으로 메모리 상한 초과인지 확인하세요."),
        rule("ject-container-memory", "컨테이너 메모리 상한의 90% 초과",
             '(ject_container_memory_bytes / on(host, container) (ject_container_memory_limit_bytes > 0)) * 100',
             "gt", 90, "10m", "warning",
             f"{HOST} {{{{ $labels.container }}}} 메모리 {VAL}%",
             "상한을 넘으면 강제 종료됩니다. 사용량 추이를 보고 상한(compose mem_limit)을 올리거나 원인을 줄이세요."),
        rule("ject-container-unhealthy", "컨테이너 상태 확인 실패",
             'ject_container_healthy{container!~".*standby.*"}', "lt", 1, "5m", "warning",
             f"{HOST} {{{{ $labels.container }}}} 상태 확인 실패 5분",
             "sudo docker inspect <컨테이너>의 State.Health에서 마지막 확인 결과를 보세요."),
        rule("ject-container-metrics-stale", "컨테이너·DB 지표 기록 멈춤",
             f'({expected(NODE_HOSTS)}) unless on(host) (time() - node_textfile_mtime_seconds{{file=~".*ject_host.prom"}} < 600)',
             "gt", 0, "5m", "warning",
             f"{HOST} 컨테이너·DB 지표가 10분 넘게 갱신되지 않음",
             "systemctl status ject-host-metrics.timer ject-host-metrics.service로 확인하세요."),
    ],
    "ject-db": [
        rule("ject-pg-connections", "DB 연결 수 80% 초과",
             'sum by(host, container) (ject_pg_connections) / on(host, container) ject_pg_max_connections * 100', "gt", 80, "5m", "warning",
             f"{HOST} {{{{ $labels.container }}}} 연결 {VAL}%",
             "최대 연결 수에 닿으면 새 접속이 거절됩니다. 상태별 연결 수(ject_pg_connections)에서 idle in transaction이 많은지 보세요."),
        rule("ject-pg-long-transaction", "10분 넘게 열린 DB 트랜잭션",
             'ject_pg_oldest_transaction_seconds', "gt", 600, "0s", "warning",
             f"{HOST} {{{{ $labels.container }}}} 트랜잭션 {VAL}초째 열림",
             "잠금을 잡고 있으면 다른 요청이 멈춥니다. pg_stat_activity에서 xact_start가 오래된 세션을 확인하세요."),
        rule("ject-pg-down", "DB 지표 조회 실패",
             'ject_pg_up', "lt", 1, "3m", "critical",
             f"{HOST} {{{{ $labels.container }}}} DB가 지표 조회에 응답하지 않음",
             "sudo docker ps, sudo docker logs --tail 100 <컨테이너>로 DB 상태를 확인하세요."),
    ],
    "ject-trace": [
        rule("ject-trace-loss", "추적 유실",
             " + ".join(f'(sum by(host) (increase({m}[10m])) or on(host) 0 * sum by(host) (otelcol_receiver_accepted_spans_total))' for m in
                        ("otelcol_receiver_refused_spans_total", "otelcol_exporter_send_failed_spans_total",
                         "otelcol_exporter_enqueue_failed_spans_total", "tempo_discarded_spans_total")),
             "gt", 0, "0s", "warning",
             f"{HOST} 추적 {VAL}건이 저장되지 않음",
             "수집기나 Tempo가 거절했습니다. journalctl -u ject-otel과 tempo_discarded_spans_total의 reason을 확인하세요."),
        rule("ject-trace-silent", "추적이 들어오지 않음",
             f'({expected(["dev"])}) unless on(host) (sum by(host) (increase(otelcol_receiver_accepted_spans_total[10m])) > 0)',
             "gt", 0, "15m", "warning",
             f"{HOST} 앱 추적이 10분 넘게 들어오지 않음",
             "상태 확인 요청도 추적을 만들므로 평소에는 0이 아닙니다. systemctl status ject-otel과 "
             "/etc/ject/dev-be-otel.env, 앱 컨테이너의 otel.javaagent 로그를 확인하세요."),
    ],
    "ject-edge": [
        rule("ject-nginx-5xx", "Nginx 5xx 응답",
             # 모든 요청은 운영 앱 VM의 Nginx를 거친다. 개발 Nginx 로그까지 세면 같은 요청을 두 번 센다.
             # 꺼 둔 release는 뺀다(켜져 있을 때는 ject-release-probe-fail이 본다).
             # 운영 웹은 FE 첫 배포 전이라 API 경로만 센다. 첫 배포 뒤 `or path` 조건을 지운다(ALERT-RUNBOOK.md).
             'sum by(vhost, status) (count_over_time({service="nginx", host="prod-app"} '
             '| json status="status", path="path", vhost="host" | status >= 500 | path !~ "/readyz|/healthz" '
             '| vhost !~ "release[.].*" | (vhost =~ "dev[.].*" or path =~ "/api/.*") [5m]))', "gt", 5, "0s", "warning",
             f"{{{{ $labels.vhost }}}} Nginx {{{{ $labels.status }}}} 응답 5분간 {VAL}건",
             "앱에 닿지 못한 502·504도 포함합니다(앱 지표에는 안 잡힘). {unit=\"ject-deploy\"} 로그로 배포 중이었는지 먼저 보세요.",
             ds=LOKI, rng=300),
    ],
    "ject-app": [
        rule("ject-app-down", "앱 지표 끊김",
             f'({expected(APP_HOSTS)}) unless on(host) (last_over_time(up{{job="app"}}[2m]) == 1)',
             "gt", 0, "3m", "critical",
             f"{HOST} 앱(관리 포트 8081 /actuator/prometheus) 응답 없음",
             "앱 컨테이너가 멈췄거나 재시작 중입니다. sudo /opt/ject/bin/ject-deploy status, docker logs로 확인하세요."),
        rule("ject-http-5xx", "HTTP 5xx 비율 5% 초과",
             '(sum by(host) (rate(http_server_requests_seconds_count{status=~"5.."}[5m])) / sum by(host) (rate(http_server_requests_seconds_count[5m]))) '
             'and on(host) (sum by(host) (increase(http_server_requests_seconds_count[5m])) >= 20)',
             "gt", 0.05, "5m", "critical",
             f"{HOST} 5xx 비율 {VAL}",
             "최근 배포·앱 오류 로그(Grafana 「JECT 로그」)·DB 상태를 확인하세요."),
        rule("ject-latency-p95", "응답 p95 1초 초과",
             'histogram_quantile(0.95, sum by(le, host) (rate(http_server_requests_seconds_bucket{uri!~"/actuator.*|/readyz|/healthz"}[5m])))',
             "gt", 1, "5m", "warning",
             f"{HOST} p95 {VAL}초",
             "CPU·DB·외부 호출을 확인하세요. OCR 같은 장시간 API는 별도 기준이 필요합니다."),
        rule("ject-db-pool-pending", "DB 커넥션 대기",
             'max by(host) (hikaricp_connections_pending)', "gt", 0, "5m", "warning",
             f"{HOST} DB 커넥션 대기 {VAL}개(5분 지속)",
             "느린 쿼리·커넥션 누수·풀 크기를 확인하세요(운영 PostgreSQL max_connections 60)."),
        rule("ject-error-logs", "운영 오류 로그 급증",
             'sum by(host, service) (count_over_time({env="prod", level="error"}[5m]))', "gt", 10, "0s", "warning",
             f"{HOST} {{{{ $labels.service }}}} 오류 로그 5분간 {VAL}건",
             "Grafana 「JECT 로그」에서 level=error로 원인을 확인하세요.", ds=LOKI, rng=300),
        rule("ject-be-error-event", "서버 오류 기록",
             'sum by(env, event) (count_over_time({service=~"be|be-standby", env=~"dev|prod", level="error"} | json message="message" '
             '| regexp "event=(?P<event>[a-z_]+)" [10m]))', "gt", 0, "0s", "warning",
             "{{ $labels.env }} 서버 오류 {{ $labels.event }} 10분간 {{ $values.A.Value }}건",
             "Grafana 「JECT 서버 이상」의 오류·경고 원본 로그에서 원인을 확인하세요.", ds=LOKI, rng=600),
        # 실패 시계열은 첫 실패 때 1로 새로 생겨 increase()가 놓치므로, 30분 전에 없던 시계열도 센다.
        rule("ject-scheduled-task-failed", "예약 작업 실패",
             f'sum by(host, code_function) (({TASK_FAILED} - {TASK_FAILED} offset 30m) or ({TASK_FAILED} unless {TASK_FAILED} offset 30m))',
             "gt", 0, "0s", "warning",
             f"{HOST} 예약 작업 {{{{ $labels.code_function }}}} 30분간 {VAL}회 실패",
             "collect=기준 환율 수집, check=푸시 전달 결과 확인, retry=애플 연결 해제 재시도, delete*=보관 기간이 지난 기록 삭제입니다. "
             "Grafana 「JECT 서버 이상」에서 같은 시각의 오류 로그를 확인하세요.", rng=3600),
    ],
}


# ---- 간단한 YAML 출력(문자열은 JSON 따옴표 = 유효한 YAML) -------------------------

def to_yaml(v, ind=0):
    pad = "  " * ind
    if isinstance(v, dict):
        if not v:
            return " {}"
        out = ""
        for k, x in v.items():
            if isinstance(x, (dict, list)) and x:
                out += f"\n{pad}{k}:{to_yaml(x, ind + 1)}"
            else:
                out += f"\n{pad}{k}: {scalar(x)}"
        return out
    if isinstance(v, list):
        if not v:
            return " []"
        out = ""
        for x in v:
            if isinstance(x, dict) and x:
                body = to_yaml(x, ind + 1).lstrip("\n")
                out += f"\n{pad}- {body[len(pad) + 2:]}"
            elif isinstance(x, list):
                out += f"\n{pad}- {json.dumps(x, ensure_ascii=False)}"
            else:
                out += f"\n{pad}- {scalar(x)}"
        return out
    return " " + scalar(v)


def scalar(x):
    if isinstance(x, dict) or isinstance(x, list):
        return json.dumps(x, ensure_ascii=False)
    return json.dumps(x, ensure_ascii=False)


def write_rules():
    doc = {
        "apiVersion": 1,
        "groups": [
            {"orgId": 1, "name": name, "folder": "JECT", "interval": "1m", "rules": rules}
            for name, rules in RULES.items()
        ],
    }
    path = os.path.join(HERE, "provisioning", "alerting", "rules.yaml")
    with open(path, "w") as f:
        f.write("# 생성 파일: infra/observability/grafana/generate.py 로 다시 만든다(직접 수정 금지).\n")
        f.write(to_yaml(doc).lstrip("\n") + "\n")
    return path




# ---- 대시보드 -----------------------------------------------------------------
# 원칙: 지금 실제로 들어오는 지표·로그만 기본 화면에 둔다. 데이터가 비는 이유가 정해져 있는 패널은
# 설명에 그 이유를 적는다(빈 그래프를 고장으로 오해하지 않게).

DS_TYPE = {PROM: "prometheus", LOKI: "loki"}
TEMPO = "ject-tempo-dev"   # 개발 VM에만 opt-in 설치(otel/README.md). 없으면 링크만 열리지 않는다.

# 범례·통계에 보이는 이름. 라벨 값(host·target)은 바꾸지 않고 표시 이름만 바꾼다.
HOST_NAMES = {"prod-app": "운영 앱 서버", "prod-data": "운영 DB 서버", "dev": "개발·모니터링 서버"}
TARGET_NAMES = {"prod": "운영 API (/readyz)", "dev": "개발 API (/readyz)", "dev-fe": "개발 웹 FE (/healthz)"}

GREEN, ORANGE, RED, BLUE = "green", "orange", "red", "blue"


def thresholds(*steps):
    """steps: (값, 색) … 첫 값은 None(기본색)."""
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in steps]}


def mapping(**kv):
    """값 → 글자·색. mapping(**{"0": ("끊김", RED), "1": ("정상", GREEN)})"""
    return [{"type": "value", "options": {k: {"text": t, "color": c, "index": i}
                                          for i, (k, (t, c)) in enumerate(kv.items())}}]


UPDOWN = mapping(**{"0": ("끊김", RED), "1": ("정상", GREEN)})
OKFAIL = mapping(**{"0": ("실패", RED), "1": ("성공", GREEN)})


def renames(names):
    return [{"matcher": {"id": "byName", "options": k},
             "properties": [{"id": "displayName", "value": v}]} for k, v in names.items()]


HOST_RENAMES = renames(HOST_NAMES)
TARGET_RENAMES = renames(TARGET_NAMES)

STAT = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "colorMode": "background",
        "graphMode": "none", "textMode": "value_and_name", "justifyMode": "center", "orientation": "auto",
        "wideLayout": True, "showPercentChange": False}
STAT_SPARK = dict(STAT, graphMode="area", colorMode="value")
TS = {"legend": {"displayMode": "table", "placement": "bottom", "showLegend": True, "calcs": ["lastNotNull", "max"]},
      "tooltip": {"mode": "multi", "sort": "desc"}}
TS_FIELD = {"custom": {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 8, "gradientMode": "opacity",
                       "showPoints": "never", "spanNulls": False, "axisSoftMin": 0}}
TS_LIST = dict(TS, legend={"displayMode": "list", "placement": "bottom", "showLegend": True, "calcs": []})
TS_NOLEGEND = dict(TS, legend={"displayMode": "list", "placement": "bottom", "showLegend": False, "calcs": []})
TS_SUM_RIGHT = dict(TS, legend={"displayMode": "table", "placement": "right", "showLegend": True, "calcs": ["sum"]})
# 띄엄띄엄 들어오는 로그 기반 값은 선이 이어지지 않으므로 점으로 그린다.
POINTS_FIELD = {"custom": {"drawStyle": "points", "pointSize": 6, "showPoints": "always", "axisSoftMin": 0}}
BARS_FIELD = {"custom": {"drawStyle": "bars", "lineWidth": 1, "fillOpacity": 70, "showPoints": "never",
                         "stacking": {"mode": "normal", "group": "A"}, "axisSoftMin": 0}}


def line_thresholds(field, steps):
    """그래프에 기준선(점선)을 함께 그린다."""
    f = json.loads(json.dumps(field))
    f["custom"]["thresholdsStyle"] = {"mode": "dashed"}
    f["thresholds"] = thresholds(*steps)
    return f


class Board:
    def __init__(self, uid, title, tags, description=None, time_from="now-6h", links=None):
        self.uid, self.title, self.tags = uid, title, tags
        self.description = description
        self.time_from = time_from
        self.links = links or []
        self.panels, self.x, self.y, self.row_h, self.pid = [], 0, 0, 0, 1
        self.templating = []
        self.folded = None   # 접힌 행: 이후 패널을 그 행 안에 넣는다

    def _newline(self):
        if self.x:
            self.x, self.y = 0, self.y + self.row_h
        self.row_h = 0

    def _place(self, w, h):
        if self.x + w > 24:
            self._newline()
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        return pos

    def row(self, title, collapsed=False):
        self._newline()
        if self.folded is not None:
            # 접힌 행의 패널은 펼칠 때만 자리를 차지한다 → 다음 행은 접힌 행 바로 아래
            self.y = self.folded["gridPos"]["y"] + 1
            self.folded = None
        r = {"type": "row", "title": title, "id": self.pid, "collapsed": collapsed,
             "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1}, "panels": []}
        self.panels.append(r)
        self.pid += 1
        self.y += 1
        if collapsed:
            self.folded = r

    def _add(self, p):
        (self.folded["panels"] if self.folded is not None else self.panels).append(p)
        self.pid += 1

    def panel(self, kind, title, targets, w=8, h=8, unit=None, ds=PROM, options=None, field=None, desc=None,
              overrides=None, decimals=None, max_=None, min_=None, interval=None, time_from=None, transformations=None):
        defaults = json.loads(json.dumps(field or {}))
        if unit:
            defaults["unit"] = unit
        if decimals is not None:
            defaults["decimals"] = decimals
        if max_ is not None:
            defaults["max"] = max_
        if min_ is not None:
            defaults["min"] = min_
        p = {
            "type": kind,
            "title": title,
            "id": self.pid,
            "gridPos": self._place(w, h),
            "datasource": {"type": DS_TYPE[ds], "uid": ds},
            "targets": [
                dict({"refId": chr(65 + i), "datasource": {"type": DS_TYPE[ds], "uid": ds}}, **t)
                for i, t in enumerate(targets)
            ],
            "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
            "options": options or {},
        }
        if interval:
            p["interval"] = interval
        if time_from:
            p["timeFrom"] = time_from
        if transformations:
            p["transformations"] = transformations
        if desc:
            p["description"] = desc
        self._add(p)

    def ts(self, title, targets, w=12, h=8, unit=None, ds=PROM, field=None, **kw):
        self.panel("timeseries", title, targets, w=w, h=h, unit=unit, ds=ds,
                   options=kw.pop("options", TS), field=field or TS_FIELD, **kw)

    def stat(self, title, targets, w=6, h=4, unit=None, ds=PROM, field=None, spark=False, **kw):
        self.panel("stat", title, targets, w=w, h=h, unit=unit, ds=ds,
                   options=kw.pop("options", STAT_SPARK if spark else STAT), field=field, **kw)

    def text(self, title, md, w=24, h=4):
        self._add({"type": "text", "title": title, "id": self.pid, "gridPos": self._place(w, h),
                   "options": {"mode": "markdown", "content": md}})

    def alertlist(self, title, w=24, h=6, desc=None):
        p = {"type": "alertlist", "title": title, "id": self.pid, "gridPos": self._place(w, h),
             "options": {"viewMode": "list", "groupMode": "default", "groupBy": [], "maxItems": 20,
                         "sortOrder": 1, "dashboardAlerts": False, "alertName": "",
                         "alertInstanceLabelFilter": "", "datasource": "grafana",
                         "stateFilter": {"firing": True, "pending": True, "noData": False,
                                         "normal": False, "error": True, "recovering": True}}}
        if desc:
            p["description"] = desc
        self._add(p)

    def var(self, name, query, ds=PROM, label=None, include_all=True):
        self.templating.append({
            "name": name, "label": label or name, "type": "query",
            "datasource": {"type": DS_TYPE[ds], "uid": ds},
            "query": query, "definition": query if isinstance(query, str) else "",
            "refresh": 2, "includeAll": include_all, "multi": True, "sort": 1,
            # Loki는 빈 값도 맞는 선택자({a=~".*"})만으로는 조회를 거부한다 → "전체"를 .+로
            "allValue": ".+" if ds == LOKI else ".*",
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
        })

    def json(self):
        return {
            **({"description": self.description} if self.description else {}),
            "uid": self.uid, "title": self.title, "tags": self.tags, "timezone": "Asia/Seoul",
            "schemaVersion": 39, "version": 1, "editable": False, "refresh": "1m",
            "graphTooltip": 1, "liveNow": False,
            "time": {"from": self.time_from, "to": "now"},
            "timepicker": {"refresh_intervals": ["30s", "1m", "5m", "15m"]},
            "links": self.links,
            "templating": {"list": self.templating}, "panels": self.panels,
        }


def q(expr, legend=None, **kw):
    t = {"expr": expr}
    if legend:
        t["legendFormat"] = legend
    t.update(kw)
    return t


def board_links():
    explore = ('/explore?schemaVersion=1&panes=%7B%22t%22:%7B%22datasource%22:%22' + TEMPO +
               '%22,%22queries%22:%5B%7B%22refId%22:%22A%22,%22datasource%22:%7B%22type%22:%22tempo%22,'
               '%22uid%22:%22' + TEMPO + '%22%7D,%22queryType%22:%22traceqlSearch%22,%22limit%22:20%7D%5D,'
               '%22range%22:%7B%22from%22:%22now-1h%22,%22to%22:%22now%22%7D%7D%7D')
    return [
        {"title": "JECT 대시보드", "type": "dashboards", "tags": ["ject"], "asDropdown": True,
         "includeVars": False, "keepTime": True, "targetBlank": False, "icon": "external link"},
        {"title": "추적 검색(Tempo·개발)", "type": "link", "url": explore, "icon": "info", "keepTime": False,
         "targetBlank": False, "tooltip": "개발 인프라의 OpenTelemetry 추적. 실제 앱 계측 연결 전에는 합성 시험 추적만 있습니다."},
    ]


# Nginx 접근 로그(JSON). 로그의 host 필드는 Loki의 host 라벨과 이름이 겹쳐 domain으로 받는다.
NGINX = '{service="nginx", host=~"$host"}'
NOT_PROBE = '| __error__="" | ua !~ "Blackbox Exporter.*"'  # JSON이 아닌 줄(Nginx 자체 오류 메시지)은 뺀다
HEALTH_PATHS = '| path !~ "/readyz|/healthz|/nginx-health"'

HOST_LEGEND_NOTE = ("서버 이름: 운영 앱 서버(prod-app, 공개 Nginx·운영 앱), 운영 DB 서버(prod-data, PostgreSQL·Redis), "
                    "개발·모니터링 서버(dev, 개발 앱·DB·Redis와 Prometheus·Loki·Grafana).")


def overview():
    b = Board("ject-overview", "JECT 개요", ["ject"], links=board_links())
    b.row("한눈에 보기")
    b.stat("서버 지표 수집", [q('last_over_time(up{job="node"}[2m])', "{{host}}")], w=6,
           field={"mappings": UPDOWN, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           overrides=HOST_RENAMES, desc="2분 안에 Node Exporter 지표가 들어왔는지. 끊김이면 VM·수집기·네트워크를 확인합니다. " + HOST_LEGEND_NOTE)
    b.stat("공인 주소 접속 시험", [q('probe_success', "{{target}}")], w=7,
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           overrides=TARGET_RENAMES,
           desc="개발·모니터링 서버가 1분마다 공인 HTTPS 주소에 접속합니다(OCI Health Checks 대신). API는 /readyz(DB·Redis 연결 포함), 웹은 /healthz.")
    b.stat("인증서 남은 기간(가장 짧은 것)", [q('min((probe_ssl_earliest_cert_expiry - time()) / 86400)', "남은 일수")], w=4,
           unit="suffix:일", decimals=0, field={"thresholds": thresholds((None, RED), (14, ORANGE), (30, GREEN))},
           desc="자동 갱신은 만료 30일 전부터 시도합니다. 14일 미만이면 경보가 울립니다. 인증서에 든 이름은 운영 앱 서버에서 sudo ject-domain show로 확인합니다.")
    b.stat("마지막 백업 성공 후", [q('time() - ject_backup_last_success_timestamp_seconds', "경과")], w=4,
           unit="s", decimals=1, field={"thresholds": thresholds((None, GREEN), (5400, ORANGE), (9000, RED))},
           desc="운영 DB는 매시 5분에 백업합니다. 2시간 30분을 넘으면 경보가 울립니다.")
    b.stat("주간 복원 시험", [q('ject_restore_test_last_run_success', "마지막 결과")], w=3,
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           desc="매주 일요일 05:20 KST에 백업을 격리 환경에 복원해 봅니다.")
    b.alertlist("지금 울리는 경보", h=4,
                desc="발생·대기·오류 상태인 Grafana 경보만 보입니다. 비어 있으면 울리는 경보가 없다는 뜻입니다. "
                     "실제 앱 연결 전이라 지표가 없는 경보(수집 없음)는 여기서 뺐습니다.")

    b.row("서버 자원")
    cpu = '100 * (1 - avg by(host) (sum by(host, cpu) (rate(node_cpu_seconds_total{mode=~"idle|iowait"}[5m]))))'
    mem = '100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)'
    disk = '100 * (1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"})'
    pct_field = {"thresholds": thresholds((None, GREEN), (80, ORANGE), (90, RED)), "min": 0, "max": 100}
    b.panel("bargauge", "CPU 사용률", [q(cpu, "{{host}}")], w=6, h=6, unit="percent", decimals=0,
            options={"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True,
                     "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
            field=dict(pct_field, thresholds=thresholds((None, GREEN), (70, ORANGE), (85, RED))), overrides=HOST_RENAMES,
            desc="I/O 대기(iowait)는 빼고 계산합니다. 서버당 1 OCPU라 10분 넘게 85%면 경보가 울립니다.")
    b.panel("bargauge", "메모리 사용률", [q(mem, "{{host}}")], w=6, h=6, unit="percent", decimals=0,
            options={"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True,
                     "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
            field=dict(pct_field, thresholds=thresholds((None, GREEN), (75, ORANGE), (85, RED))), overrides=HOST_RENAMES,
            desc="캐시를 뺀 실제 사용률(1 - 가용/전체). 가용 메모리가 15% 미만(사용률 85% 초과)이면 경보가 울립니다.")
    b.panel("bargauge", "디스크 사용률(/)", [q(disk, "{{host}}")], w=6, h=6, unit="percent", decimals=0,
            options={"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True,
                     "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
            field=pct_field, overrides=HOST_RENAMES,
            desc="무료 블록 200GB를 모두 써서 디스크를 늘릴 수 없습니다. 80%·90%에 경보, 여유 15% 미만이면 배포가 거부됩니다.")
    b.stat("가동 시간", [q('time() - node_boot_time_seconds', "{{host}}")], w=6, h=6, unit="s", decimals=0,
           options=dict(STAT, colorMode="none", orientation="horizontal"), overrides=HOST_RENAMES,
           desc="마지막 재부팅 후 경과 시간.")
    b.ts("CPU 사용률", [q(cpu, "{{host}}")], w=8, unit="percent",
         field=line_thresholds(TS_FIELD, [(None, "transparent"), (85, RED)]), overrides=HOST_RENAMES, max_=100)
    b.ts("메모리 사용률", [q(mem, "{{host}}")], w=8, unit="percent",
         field=line_thresholds(TS_FIELD, [(None, "transparent"), (85, RED)]), overrides=HOST_RENAMES, max_=100)
    b.ts("디스크 사용률(/)", [q(disk, "{{host}}")], w=8, unit="percent",
         field=line_thresholds(TS_FIELD, [(None, "transparent"), (80, ORANGE), (90, RED)]), overrides=HOST_RENAMES, max_=100)
    b.ts("네트워크 (위: 수신 · 아래: 송신)",
         [q('sum by(host) (rate(node_network_receive_bytes_total{device!~"lo|veth.*|docker.*|br-.*|tailscale.*"}[5m]))', "{{host}} 수신"),
          q('-sum by(host) (rate(node_network_transmit_bytes_total{device!~"lo|veth.*|docker.*|br-.*|tailscale.*"}[5m]))', "{{host}} 송신")],
         w=8, unit="Bps", field={"custom": dict(TS_FIELD["custom"], axisSoftMin=None)}, options=TS_LIST)
    b.ts("디스크 I/O 사용 시간", [q('max by(host) (rate(node_disk_io_time_seconds_total[5m]))', "{{host}}")], w=8,
         unit="percentunit", max_=1, overrides=HOST_RENAMES,
         desc="가장 바쁜 디스크가 바빴던 시간 비율. 1(100%)에 붙어 있으면 I/O가 병목입니다.")
    b.ts("I/O 대기(iowait)", [q('100 * avg by(host) (rate(node_cpu_seconds_total{mode="iowait"}[5m]))', "{{host}}")], w=8,
         unit="percent", overrides=HOST_RENAMES, desc="CPU가 디스크를 기다린 비율. 재부팅·백업 때 잠깐 오르는 것은 정상입니다.")

    b.row("백업·복원 (운영 DB)")
    b.stat("마지막 백업 결과", [q('ject_backup_last_run_success', "결과")], w=4,
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))})
    b.stat("마지막 백업 성공 시각", [q('ject_backup_last_success_timestamp_seconds * 1000', "시각")], w=5, unit="dateTimeAsLocal",
           options=dict(STAT, colorMode="none", textMode="value", text={"valueSize": 26}))
    b.stat("백업 크기", [q('ject_backup_last_success_bytes', "압축본")], w=5, unit="bytes", options=dict(STAT, colorMode="none"))
    b.stat("백업 소요 시간", [q('ject_backup_last_duration_seconds', "소요")], w=3, unit="s", options=dict(STAT, colorMode="none"))
    b.stat("마지막 복원 시험", [q('ject_restore_test_last_run_success', "결과")], w=3,
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))})
    b.stat("복원 시험 후 경과", [q('time() - ject_restore_test_last_run_timestamp_seconds', "경과")], w=4, unit="s", decimals=1,
           field={"thresholds": thresholds((None, GREEN), (8 * 86400, ORANGE))},
           desc="매주 일요일 실행. 8일을 넘으면 경보가 울립니다. 최근 실행은 복원 성공 증거가 아니니 결과와 같이 봅니다.")
    b.stat("WAL 전송", [q('ject_pg_slot_active{slot="ject_wal"}', "연결")], w=4,
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           desc="운영 앱 서버가 운영 DB의 변경 기록을 계속 받고 있는지 봅니다. 5분 넘게 끊기면 경보가 울립니다.")
    b.stat("못 보낸 WAL", [q('ject_pg_slot_retained_bytes{slot="ject_wal"}', "쌓인 양")], w=5, unit="bytes",
           field={"thresholds": thresholds((None, GREEN), (1073741824, ORANGE), (2147483648, RED))},
           desc="10GB를 넘으면 DB 디스크를 지키려고 WAL 백업이 끊깁니다.")
    b.stat("WAL 업로드 후 경과", [q('time() - ject_wal_ship_last_success_timestamp_seconds', "경과")], w=5, unit="s", decimals=0,
           field={"thresholds": thresholds((None, GREEN), (300, ORANGE), (900, RED))})
    b.stat("전체 복사본 후 경과", [q('time() - ject_basebackup_last_success_timestamp_seconds', "경과")], w=5, unit="s", decimals=1,
           field={"thresholds": thresholds((None, GREEN), (93600, RED))}, desc="매일 04:20 KST에 받습니다.")
    b.stat("시점 복구 시험", [q('ject_pitr_test_last_run_success', "마지막 결과")], w=5,
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           desc="매주 일요일 05:50 KST에 두 표식 사이의 시각으로 되돌려 봅니다.")
    b.text("백업 보관", "비공개 Object Storage 버킷에 **7일** 동안 보관하고 버킷이 직접 지웁니다. 서버는 백업을 지우지 못합니다. "
           "실패하면 경보가 울리고, 고친 뒤 `sudo systemctl start ject-pg-backup`으로 다시 실행합니다. "
           "되돌리는 절차는 `infra/BACKUP.md`에 있습니다.", w=24, h=3)
    b.row("공인 주소 접속 시험·인증서 (개발·모니터링 서버 → NAT → 공인 HTTPS)")
    b.panel("state-timeline", "접속 시험 이력", [q('probe_success', "{{target}}")], w=12, h=6,
            options={"showValue": "never", "mergeValues": True, "alignValue": "center", "rowHeight": 0.8,
                     "legend": {"showLegend": False}, "tooltip": {"mode": "single"}},
            field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN)),
                   "custom": {"fillOpacity": 80, "lineWidth": 0}},
            overrides=TARGET_RENAMES, desc="빨간 구간이 접속 실패입니다.")
    b.ts("응답 시간", [q('probe_duration_seconds', "{{target}}")], w=12, h=6, unit="s", overrides=TARGET_RENAMES, options=TS_LIST,
         desc="DNS·TLS·응답까지 포함한 전체 시간. 서버가 춘천이라 해외에서는 더 느릴 수 있습니다.")
    b.stat("HTTP 상태 코드", [q('probe_http_status_code', "{{target}}")], w=12, h=4, overrides=TARGET_RENAMES,
           field={"thresholds": thresholds((None, RED), (200, GREEN), (300, ORANGE))}, options=dict(STAT, colorMode="value"))
    b.stat("인증서 남은 기간", [q('(probe_ssl_earliest_cert_expiry - time()) / 86400', "{{target}}")], w=12, h=4, unit="suffix:일",
           decimals=0, overrides=TARGET_RENAMES, field={"thresholds": thresholds((None, RED), (14, ORANGE), (30, GREEN))})

    b.row("Redis (운영 DB 서버·개발 서버)")
    rsel = '{job="integrations/redis"}'
    b.stat("연결 상태", [q('redis_up' + rsel, "{{host}}")], w=4,
           field={"mappings": UPDOWN, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           overrides=HOST_RENAMES, desc="관측 전용 제한 계정으로 접속해 확인합니다(앱 비밀번호를 쓰지 않음).")
    b.stat("메모리 사용률(상한 대비)", [q('100 * redis_memory_used_bytes' + rsel + ' / (redis_memory_max_bytes' + rsel + ' > 0)', "{{host}}")],
           w=5, unit="percent", decimals=1, overrides=HOST_RENAMES,
           field={"thresholds": thresholds((None, GREEN), (70, ORANGE), (80, RED))},
           desc="상한(maxmemory): 운영 384MiB, 개발 96MiB. 80%를 넘으면 경보가 울립니다. 지금 축출 정책은 캐시용(allkeys-lru)이라 꽉 차면 오래 안 쓴 키부터 지워집니다.")
    b.stat("저장된 키", [q('sum by(host) (redis_db_keys' + rsel + ') or on(host) (0 * redis_up' + rsel + ')', "{{host}}")], w=5,
           overrides=HOST_RENAMES, options=dict(STAT, colorMode="none"))
    b.stat("접속 클라이언트", [q('redis_connected_clients' + rsel, "{{host}}")], w=5, overrides=HOST_RENAMES,
           options=dict(STAT, colorMode="none"), desc="관측 계정 1개를 포함합니다.")
    b.stat("축출된 키(24시간)", [q('increase(redis_evicted_keys_total' + rsel + '[24h])', "{{host}}")], w=5, decimals=0,
           overrides=HOST_RENAMES, field={"thresholds": thresholds((None, GREEN), (1, ORANGE))},
           desc="메모리가 꽉 차서 지워진 키. 0이 아니면 인증·잠금 키가 지워졌을 수 있으니 바로 확인합니다.")
    b.ts("메모리 사용량·상한", [q('redis_memory_used_bytes' + rsel, "{{host}} 사용"), q('redis_memory_max_bytes' + rsel, "{{host}} 상한")],
         w=8, unit="bytes", options=TS_LIST)
    b.ts("초당 명령 수", [q('rate(redis_commands_processed_total' + rsel + '[5m])', "{{host}}")], w=8, unit="ops",
         overrides=HOST_RENAMES, desc="지금은 관측 계정의 조회가 대부분입니다.")
    b.ts("만료·축출 키(5분)", [q('increase(redis_expired_keys_total' + rsel + '[5m])', "{{host}} 만료"),
                             q('increase(redis_evicted_keys_total' + rsel + '[5m])', "{{host}} 축출")], w=8, unit="short", options=TS_LIST)

    b.row("관측 도구 자체", collapsed=True)
    b.stat("관측 구성요소", [q('up{job="obs"}', "{{component}}")], w=6,
           field={"mappings": UPDOWN, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))})
    b.stat("Prometheus 저장 용량", [q('prometheus_tsdb_storage_blocks_bytes', "디스크 블록")], w=6, unit="bytes",
           options=dict(STAT, colorMode="none"), desc="보존 14일·최대 8GiB 중 먼저 닿는 한도까지 남깁니다.")
    b.stat("Prometheus 시계열 수", [q('prometheus_tsdb_head_series', "현재")], w=6, options=dict(STAT, colorMode="none"))
    b.stat("수집기 메모리(Alloy)", [q('process_resident_memory_bytes{job="integrations/self"}', "{{host}}")], w=6, unit="bytes",
           overrides=HOST_RENAMES, options=dict(STAT, colorMode="none"))
    b.ts("메트릭 전송 실패(Alloy → Prometheus)", [q('sum by(host) (rate(prometheus_remote_storage_samples_failed_total[5m]))', "{{host}}")],
         w=12, unit="short", overrides=HOST_RENAMES, desc="0이 정상입니다.")
    b.ts("로그 전송 폐기(Alloy → Loki)", [q('sum by(host) (rate(loki_write_dropped_entries_total[5m]))', "{{host}}")],
         w=12, unit="short", overrides=HOST_RENAMES, desc="0이 정상입니다.")
    return b


def app():
    b = Board("ject-app", "JECT 앱", ["ject"],
              "수집 성공은 업무 정상 판정이 아닙니다. HTTP/JVM 지표 미연결·요청 없음으로 인한 No data는 0이나 정상과 구분해야 합니다.",
              links=board_links())
    b.var("host", 'label_values(up{job="app"}, host)', label="앱 서버")
    b.text("지금 보이는 것", (
        "- **웹 요청(Nginx 로그 기준)** 행은 지금도 실제 요청으로 채워집니다. 접속 시험(Blackbox)은 요청 수에서 뺐습니다.\n"
        "- 개발 BE는 실제 앱(Spring Boot)이 develop 병합 때마다 자동 배포되며, 맨 아래 **Spring Boot 지표** 행에 보입니다.\n"
        "- 운영 BE는 첫 운영 배포 전까지 **배포 시험용 앱(스모크 앱)** 입니다. 그동안 운영의 Spring Boot 지표는 비어 있는 것이 정상입니다."), h=4)

    b.row("상태")
    b.stat("앱 지표 수집", [q('last_over_time(up{job="app", host=~"$host"}[2m])', "{{host}}")], w=6,
           field={"mappings": mapping(**{"0": ("끊김", RED), "1": ("수집 성공", GREEN)}), "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           overrides=HOST_RENAMES)
    b.stat("앱 가동 시간", [q('time() - process_start_time_seconds{job="app", host=~"$host"}', "{{host}}")], w=6, unit="s", decimals=0,
           overrides=HOST_RENAMES, options=dict(STAT, colorMode="none"), desc="마지막 배포·재시작 후 경과 시간.")
    b.panel("table", "실행 중인 앱 버전", [q('max by(host, version) (ject_smoke_info{host=~"$host"})', format="table", instant=True)],
            w=12, h=4, options={"showHeader": True, "cellHeight": "sm"},
            field={"custom": {"align": "left"}},
            overrides=[{"matcher": {"id": "byName", "options": "Time"}, "properties": [{"id": "custom.hidden", "value": True}]},
                       {"matcher": {"id": "byName", "options": "Value"}, "properties": [{"id": "custom.hidden", "value": True}]},
                       {"matcher": {"id": "byName", "options": "host"}, "properties": [{"id": "displayName", "value": "서버"}]},
                       {"matcher": {"id": "byName", "options": "version"}, "properties": [{"id": "displayName", "value": "커밋"}]}],
            desc="스모크 앱의 빌드 커밋만 보입니다. 실제 BE의 버전은 배포 기록(ject-deploy status)으로 확인합니다.")

    b.row("웹 요청 (Nginx 접근 로그 기준)")
    by_class = [
        q(f'sum by(host) (count_over_time({NGINX} | json status="status", ua="ua" {NOT_PROBE} | status < 400 [$__auto]))', "{{host}} 정상(2xx·3xx)"),
        q(f'sum by(host) (count_over_time({NGINX} | json status="status", ua="ua" {NOT_PROBE} | status >= 400, status < 500 [$__auto]))', "{{host}} 4xx"),
        q(f'sum by(host) (count_over_time({NGINX} | json status="status", ua="ua" {NOT_PROBE} | status >= 500 [$__auto]))', "{{host}} 5xx"),
    ]
    b.ts("요청 수(상태별)", by_class, w=12, ds=LOKI, unit="short", field=BARS_FIELD,
         overrides=[{"matcher": {"id": "byRegexp", "options": ".*5xx"}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": RED}}]},
                    {"matcher": {"id": "byRegexp", "options": ".*4xx"}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": ORANGE}}]}],
         desc="운영 앱 서버의 Nginx는 공개 입구라 개발 주소로 들어온 요청도 한 번 지나갑니다(개발 서버 게이트웨이에서 한 번 더 기록). "
              "4xx에는 알 수 없는 주소로 들어온 자동 스캔을 끊은 444가 포함됩니다.")
    b.ts("응답 시간 p95(상태 확인 경로 제외)",
         [q(f'quantile_over_time(0.95, {NGINX} | json rt="request_time", path="path", ua="ua" {NOT_PROBE} {HEALTH_PATHS} | rt != "" | unwrap rt [$__auto]) by (host)', "{{host}}")],
         w=12, ds=LOKI, unit="s", field=line_thresholds(POINTS_FIELD, [(None, "transparent"), (1, RED)]),
         desc="Nginx가 응답을 끝내기까지 걸린 시간의 95번째 값. 1초 기준선을 함께 그립니다.")
    b.ts("5xx 비율", [q(f'(sum by(host) (count_over_time({NGINX} | json status="status", ua="ua" {NOT_PROBE} | status >= 500 [$__auto])) '
                       f'/ sum by(host) (count_over_time({NGINX} | json ua="ua" {NOT_PROBE} [$__auto])))', "{{host}}")],
         w=12, ds=LOKI, unit="percentunit", field=line_thresholds(POINTS_FIELD, [(None, "transparent"), (0.05, RED)]), max_=1,
         desc="요청이 없을 때는 비어 있습니다(0이 아님).")
    b.panel("table", "많이 들어온 경로(선택한 기간)",
            [q(f'topk(15, sum by(path, status) (count_over_time({NGINX} | json path="path", status="status", ua="ua" {NOT_PROBE} [$__range])))',
               format="table", instant=True, queryType="instant")],
            w=12, h=8, ds=LOKI, options={"showHeader": True, "cellHeight": "sm",
                                         "sortBy": [{"displayName": "요청 수", "desc": True}]},
            overrides=[{"matcher": {"id": "byName", "options": "Time"}, "properties": [{"id": "custom.hidden", "value": True}]},
                       {"matcher": {"id": "byName", "options": "Value #A"}, "properties": [{"id": "displayName", "value": "요청 수"}]},
                       {"matcher": {"id": "byName", "options": "path"}, "properties": [{"id": "displayName", "value": "경로"}]},
                       {"matcher": {"id": "byName", "options": "status"}, "properties": [{"id": "displayName", "value": "상태"}]}],
            desc="모르는 경로(/.env 등)가 많으면 자동 스캔입니다. 운영 Nginx가 막고 있는지 상태 코드로 확인합니다.")

    b.row("웹 FE (개발)")
    fe = '{job="integrations/blackbox/dev-fe"}'
    b.stat("FE 접속 시험(개발 웹 /healthz)", [q('probe_success' + fe, "개발 웹 /healthz")], w=6, h=5, options=dict(STAT, textMode="value"),
           field={"mappings": OKFAIL, "color": {"mode": "thresholds"}, "thresholds": thresholds((None, RED), (1, GREEN))},
           desc="FE 컨테이너 생존 확인입니다. BE /readyz 성공과 별개이며 업무 E2E를 대신하지 않습니다.")
    b.ts("FE 응답 시간", [q('probe_duration_seconds' + fe, "개발 웹")], w=9, h=5, unit="s", options=TS_NOLEGEND)
    b.ts("FE 로그 줄 수", [q('sum by(host) (count_over_time({service="fe"} [$__auto]))', "{{host}}")], w=9, h=5, ds=LOKI, options=TS_NOLEGEND,
         unit="short", field=BARS_FIELD, desc="운영 FE는 아직 배포 전이라 개발 서버만 보입니다.")

    b.row("배포 시험용 앱(스모크 앱, 운영)")
    b.ts("스모크 앱 요청", [q('sum by(host, pattern, status) (rate(ject_smoke_http_requests_total{host=~"$host"}[5m]))', "{{host}} {{pattern}} {{status}}")],
         w=24, h=8, unit="reqps", options=dict(TS, legend={"displayMode": "table", "placement": "right", "showLegend": True, "calcs": ["lastNotNull"]}), desc="운영에 실제 BE가 배포되면 이 지표는 사라지고 아래 Spring Boot 지표로 바뀝니다.")

    b.row("Spring Boot 지표")
    b.ts("요청 수", [q('sum by(host) (rate(http_server_requests_seconds_count{host=~"$host"}[5m]))', "{{host}}")], w=8, unit="reqps",
         overrides=HOST_RENAMES)
    b.ts("5xx 비율", [q('sum by(host) (rate(http_server_requests_seconds_count{host=~"$host", status=~"5.."}[5m])) / sum by(host) (rate(http_server_requests_seconds_count{host=~"$host"}[5m]))', "{{host}}")],
         w=8, unit="percentunit", field=line_thresholds(TS_FIELD, [(None, "transparent"), (0.05, RED)]), overrides=HOST_RENAMES)
    b.ts("응답 p95", [q('histogram_quantile(0.95, sum by(le, host) (rate(http_server_requests_seconds_bucket{host=~"$host", uri!~"/actuator.*|/readyz|/healthz"}[5m])))', "{{host}}")],
         w=8, unit="s", field=line_thresholds(TS_FIELD, [(None, "transparent"), (1, RED)]), overrides=HOST_RENAMES,
         desc="앱이 응답 시간 구간별 지표(http.server.requests 히스토그램)를 내보내야 그려집니다. 지금 BE 설정에는 없어 비어 있습니다.")
    b.panel("table", "경로별 요청·평균 응답(5분)",
            [q('sum by(host, method, uri, status) (rate(http_server_requests_seconds_count{host=~"$host"}[5m]))', format="table", instant=True),
             q('sum by(host, method, uri, status) (rate(http_server_requests_seconds_sum{host=~"$host"}[5m])) / sum by(host, method, uri, status) (rate(http_server_requests_seconds_count{host=~"$host"}[5m]))', format="table", instant=True)],
            w=24, h=8, options={"showHeader": True, "cellHeight": "sm"},
            overrides=[{"matcher": {"id": "byName", "options": "Time"}, "properties": [{"id": "custom.hidden", "value": True}]},
                       {"matcher": {"id": "byName", "options": "Value #A"}, "properties": [{"id": "displayName", "value": "초당 요청"}, {"id": "unit", "value": "reqps"}]},
                       {"matcher": {"id": "byName", "options": "Value #B"}, "properties": [{"id": "displayName", "value": "평균 응답"}, {"id": "unit", "value": "s"}]}])
    b.ts("힙 메모리", [q('sum by(host) (jvm_memory_used_bytes{host=~"$host", area="heap"})', "{{host}} 사용"),
                     q('sum by(host) (jvm_memory_max_bytes{host=~"$host", area="heap"})', "{{host}} 최대")], w=8, unit="bytes")
    b.ts("GC 정지 시간(초/초)", [q('sum by(host) (rate(jvm_gc_pause_seconds_sum{host=~"$host"}[5m]))', "{{host}}")], w=8, unit="s",
         overrides=HOST_RENAMES)
    b.ts("스레드·프로세스 CPU", [q('jvm_threads_live_threads{host=~"$host"}', "{{host}} 스레드"),
                              q('process_cpu_usage{host=~"$host"} * 100', "{{host}} CPU%")], w=8)
    b.ts("DB 커넥션(활성·유휴·대기)", [q('hikaricp_connections_active{host=~"$host"}', "{{host}} 활성"),
                                   q('hikaricp_connections_idle{host=~"$host"}', "{{host}} 유휴"),
                                   q('hikaricp_connections_pending{host=~"$host"}', "{{host}} 대기")], w=12,
         desc="대기가 5분 넘게 0보다 크면 경보가 울립니다(운영 PostgreSQL max_connections 60).")
    b.ts("DB 커넥션 획득 시간·타임아웃", [q('rate(hikaricp_connections_acquire_seconds_sum{host=~"$host"}[5m]) / rate(hikaricp_connections_acquire_seconds_count{host=~"$host"}[5m])', "{{host}} 평균 획득"),
                                      q('increase(hikaricp_connections_timeout_total{host=~"$host"}[5m])', "{{host}} 타임아웃")], w=12)
    return b


def logs():
    b = Board("ject-logs", "JECT 로그", ["ject"], links=board_links())
    b.var("env", 'label_values(env)', ds=LOKI, label="환경")
    b.var("host", 'label_values(host)', ds=LOKI, label="서버")
    b.var("service", 'label_values(service)', ds=LOKI, label="서비스")
    sel = '{env=~"$env", host=~"$host", service=~"$service"}'
    b.ts("서비스별 로그 줄 수", [q(f'sum by(service) (count_over_time({sel} [$__auto]))', "{{service}}")], w=12, h=7, ds=LOKI,
         unit="short", field=BARS_FIELD, options=TS_SUM_RIGHT)
    err_sel = '{env=~"$env", host=~"$host", service=~"$service", service!~"tempo|loki|grafana|prometheus"}'
    b.ts("오류로 보이는 로그(단어 기준, 관측 도구 제외)",
         [q(f'sum by(service) (count_over_time({err_sel} |~ "(?i)(error|exception|fatal|panic)" [$__auto]))', "{{service}}")],
         w=12, h=7, ds=LOKI, unit="short", field=BARS_FIELD, options=TS_SUM_RIGHT,
         desc="error·exception·fatal·panic 단어가 들어간 줄. 관측 도구(Tempo 등)는 평상시에도 이런 단어를 남겨 뺐습니다(로그 본문에서는 보임). 앱이 JSON 로그 수준(level)을 남기면 아래 '로그 수준별'이 더 정확합니다.")
    b.ts("Nginx 상태 코드별 요청",
         [q('sum by(code) (count_over_time({service="nginx", env=~"$env", host=~"$host"} | json code="status" | __error__="" [$__auto]))', "{{code}}")],
         w=12, h=7, ds=LOKI, unit="short", field=BARS_FIELD, options=TS_SUM_RIGHT,
         overrides=[{"matcher": {"id": "byRegexp", "options": "5.."}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": RED}}]}],
         desc="접속 시험(1분마다)도 포함합니다. 444는 알 수 없는 주소로 들어온 요청을 끊은 것입니다.")
    b.ts("로그 수준별(앱 JSON 로그만)", [q(f'sum by(level) (count_over_time({{env=~"$env", host=~"$host", service=~"$service", level=~".+"}} [$__auto]))', "{{level}}")],
         w=12, h=7, ds=LOKI, unit="short", field=BARS_FIELD, options=TS_SUM_RIGHT,
         desc="Spring Boot(ECS) 로그의 level 값으로 나눕니다. 운영은 실제 BE 배포 전까지 비어 있습니다. 「운영 오류 로그 급증」 경보도 이 값을 씁니다.")
    b.panel("logs", "로그 본문", [q(sel)], w=24, h=16, ds=LOKI,
            desc="Loki 7일 보관. 비밀번호·토큰·이메일·전화번호 등 주요 패턴은 수집 단계에서 가립니다(모양이 정해지지 않은 값은 못 가림).",
            options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                     "prettifyLogMessage": False, "dedupStrategy": "none"})
    b.panel("logs", "JECT 작업(백업·복원 시험·인증서 갱신·알림 중계)", [q('{job="systemd", host=~"$host"}')], w=24, h=10, ds=LOKI,
            options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True},
            desc="서비스 라벨이 없는 systemd 작업 로그라 '서비스' 선택과 관계없이 보입니다. 백업은 운영 DB 서버, 인증서 갱신은 운영 앱 서버에서 돕니다.")
    return b


def issues():
    """앱을 써 본 사람이 겪은 문제와 한 일. 위에서부터 요약, 문제, 활동 순서로 읽는다."""
    b = Board("ject-issues", "JECT 앱 활동·문제", ["ject"], time_from="now-24h", links=board_links())
    base = ('{service="nginx", env="dev"} | json method="method", path="path", status="status", ua="ua", '
            'took="request_time", rid="request_id" | __error__="" | path=~"/api/.*" | ua=~"(Billit/|okhttp).*"')
    failed = '| status=~"[45].." | status!="401"'
    count = lambda expr: [q(f'sum(count_over_time({expr} [$__range])) or vector(0)', instant=True, range=False, queryType="instant")]
    big = dict(STAT, textMode="value", colorMode="value")
    for title, expr, steps, desc in (
        ("사용자가 한 일", '{service="activity", batch=~".+"}', [(None, BLUE)], "만들기·수정·삭제·로그인 횟수"),
        ("설명이 필요했던 일", '{service="ai-analysis", batch=~".+"} |= "\\"yellow\\""', [(None, GREEN), (1, ORANGE)], "정원 초과, 수정 중인 지출처럼 앱이 일부러 막은 일도 포함합니다."),
        ("서버 오류", base + ' | status=~"500|503"', [(None, GREEN), (1, RED)], "배포·재시작 중 1~2분 끊김(502)은 뺐습니다. 아래 문제 목록에는 나옵니다."),
        ("3초 넘게 기다린 횟수", base + " | took > 3", [(None, GREEN), (1, ORANGE)], "영수증 인식은 원래 2~7초 걸립니다."),
    ):
        b.stat(title, count(expr), ds=LOKI, field={"thresholds": thresholds(*steps), "noValue": "0"}, unit="short", options=big, desc=desc)

    def table(title, service, columns, widths, h, overrides=(), desc=None):
        known = ["Time", "member", "device", "trip", "action", "result", "seconds", "code", "request",
                 "level", "title", "what", "why", "say", "fix", "basis", "detail", "log", "more", "labels", "id", "tsNs", "Line", "labelTypes"]
        props = [{"matcher": {"id": "byName", "options": name}, "properties": [{"id": "custom.width", "value": w}]} for name, w in widths.items()]
        props.append({"matcher": {"id": "byName", "options": "시각"}, "properties": [{"id": "unit", "value": "time:MM/DD HH:mm"}]})
        b.panel("table", title, [q(f'{{service="{service}", batch=~".+"}}', maxLines=1000)], w=24, h=h, ds=LOKI, time_from="30d", desc=desc,
                options={"showHeader": True, "cellHeight": "sm", "sortBy": [{"displayName": "시각", "desc": True}]},
                field={"custom": {"cellOptions": {"type": "auto", "wrapText": True}, "align": "left"}}, overrides=props + list(overrides),
                transformations=[
                    {"id": "extractFields", "options": {"source": "Line", "format": "json", "keepTime": True, "replace": True}},
                    {"id": "organize", "options": {"indexByName": {k: i for i, k in enumerate(columns)}, "renameByName": columns,
                                                   "excludeByName": {k: True for k in known if k not in columns}}}])

    pill = lambda name, mappings: {"matcher": {"id": "byName", "options": name}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "color-text"}},
        {"id": "mappings", "value": mappings}]}
    value = lambda **kv: {"type": "value", "options": {k: {"text": t, "color": c, "index": i} for i, (k, (t, c)) in enumerate(kv.items())}}
    b.row("문제")
    table("어떤 문제가 왜 생겼나", "ai-analysis",
          {"Time": "시각", "level": "구분", "title": "문제", "what": "무슨 일", "why": "왜", "say": "이렇게 안내해요", "fix": "할 일"},
          {"시각": 105, "구분": 85, "문제": 150}, 16,
          [{"matcher": {"id": "byName", "options": "구분"}, "properties": [
              {"id": "mappings", "value": [value(red=("🔴 오류", RED), yellow=("🟡 안내", ORANGE))]}]}],
          desc="시연 감시가 켜진 동안 AI가 로그로 쓴 설명입니다. 추정이 섞일 수 있습니다. 최근 30일을 보여 줍니다.")
    b.row("사용자가 한 일")
    table("누가 언제 무엇을 했나", "activity",
          {"Time": "시각", "member": "회원", "device": "기기", "trip": "여행", "action": "한 일", "result": "결과", "seconds": "걸린 시간"},
          {"시각": 105, "회원": 70, "기기": 150, "여행": 70, "걸린 시간": 95}, 16,
          [pill("결과", [value(**{"성공": ("성공", GREEN), "서버 오류": ("서버 오류", RED)}),
                         {"type": "regex", "options": {"pattern": "(.*)", "result": {"text": "$1", "color": ORANGE, "index": 2}}}]),
           {"matcher": {"id": "byName", "options": "걸린 시간"}, "properties": [{"id": "unit", "value": "suffix:초"}, {"id": "decimals", "value": 1}]}],
          desc="만들기·수정·삭제·로그인만 적고 화면 조회는 뺍니다. 최근 30일을 보여 줍니다.")
    b.row("자세한 분석과 원본 로그 (펼쳐 보기)", collapsed=True)
    opts = {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
            "prettifyLogMessage": False, "dedupStrategy": "none"}
    b.panel("logs", "문제별 자세한 분석", [q('{service="ai-analysis", batch=~".+"} | json | line_format `[{{.title}}] {{.detail}}{{"\\n"}}근거: {{.basis}}{{"\\n"}}{{.log}}`')],
            w=24, h=14, ds=LOKI, options=opts, time_from="30d")
    b.ts("실패한 요청", [q(f'sum by(status) (count_over_time({base} {failed} [$__auto]))', "{{status}}")],
         w=24, h=7, ds=LOKI, unit="short", field=BARS_FIELD, options=TS_SUM_RIGHT)
    b.panel("logs", "실패한 요청 목록", [q(f'{base} {failed} | line_format `{{{{.status}}}} {{{{.method}}}} {{{{.path}}}} ({{{{.took}}}}초) 요청 {{{{.rid}}}}`')],
            w=24, h=10, ds=LOKI, options=opts)
    b.panel("logs", "서버 경고·오류 기록", [q('{service="be", env="dev", level=~"WARN|ERROR|warn|error"} | json message="message", rid="requestId" '
                                          '| line_format `{{.level}} {{.message}} 요청 {{.rid}}`')], w=24, h=10, ds=LOKI, options=opts,
            desc="줄을 펼치면 원문과 오류 위치가 나옵니다.")
    return b


def health():
    """서버가 조용히 실패하는 곳. 요청 오류만 봐서는 드러나지 않는 이유·예약 작업·외부 호출을 모은다."""
    b = Board("ject-health", "JECT 서버 이상", ["ject"], time_from="now-24h", links=board_links())
    b.var("host", 'label_values(up{job="app"}, host)', label="앱 서버")
    be = '{service=~"be|be-standby", host=~"$host"}'
    warn = '{service=~"be|be-standby", host=~"$host", level=~"warn|error"}'
    big = dict(STAT, textMode="value", colorMode="value")
    red = {"thresholds": thresholds((None, GREEN), (1, RED)), "noValue": "0"}
    orange = {"thresholds": thresholds((None, GREEN), (1, ORANGE)), "noValue": "0"}
    logcount = lambda level: [q(f'sum(count_over_time({{service=~"be|be-standby", host=~"$host", level="{level}"}} [$__range])) or vector(0)',
                                instant=True, range=False, queryType="instant")]
    now = lambda expr: [q(expr, instant=True, range=False)]
    b.stat("오류 로그", logcount("error"), ds=LOKI, unit="short", field=red, options=big)
    b.stat("경고 로그", logcount("warn"), ds=LOKI, unit="short", field=orange, options=big)
    b.stat("예약 작업 실패", now('sum(increase(tasks_scheduled_execution_seconds_count{host=~"$host", outcome!="SUCCESS"}[$__range])) or vector(0)'),
           unit="short", decimals=0, field=red, options=big,
           desc="작업이 오류로 끝난 횟수입니다. 작업 안에서 처리한 실패는 아래 이벤트 표에 나옵니다.")
    b.stat("메모리 부족 강제 종료(모든 서버)", now('sum(increase(node_vmstat_oom_kill{job="node"}[$__range]))'),
           unit="short", decimals=0, field=red, options=big)

    def counts(title, expr, columns, w, h=9, desc=None, ds=LOKI):
        extra = {"queryType": "instant"} if ds == LOKI else {"format": "table"}
        b.panel("table", title, [q(expr, instant=True, range=False, **extra)], w=w, h=h, ds=ds, desc=desc, decimals=0,
                options={"showHeader": True, "cellHeight": "sm", "sortBy": [{"displayName": "횟수", "desc": True}]},
                transformations=[
                    {"id": "labelsToFields", "options": {"mode": "columns"}},
                    {"id": "merge", "options": {}},
                    {"id": "organize", "options": {
                        "indexByName": {k: i for i, k in enumerate(columns)},
                        "renameByName": {**columns, "Value #A": "횟수", "Value": "횟수"}, "excludeByName": {"Time": True}}}])

    b.row("무엇이 실패했나")
    counts("경고·오류 이벤트",
           f'sum by(level, event) (count_over_time({warn} | json message="message" | regexp "event=(?P<event>[a-z_]+)" [$__range]))',
           {"event": "이벤트", "level": "수준"}, 12, desc="이벤트 칸이 빈 줄은 프레임워크가 남긴 로그입니다.")
    b.ts("시간별 이벤트",
         [q(f'sum by(event) (count_over_time({warn} | json message="message" | regexp "event=(?P<event>[a-z_]+)" [$__auto]))', "{{event}}")],
         w=12, h=9, ds=LOKI, unit="short", field=BARS_FIELD, options=TS_LIST)

    b.row("요청을 왜 거절했나")
    req = f'{be} |= "error_code" | json status="status", code="error_code", fields="error_fields", auth="auth_failure" | code!="" | label_format auth=`{{{{regexReplaceAll " at .*" .auth ""}}}}`'
    counts("오류 코드·이유", f'sum by(status, code, fields, auth) (count_over_time({req} [$__range]))',
           {"status": "상태", "code": "오류 코드", "fields": "틀린 필드", "auth": "인증 실패 이유"}, 14)
    counts("로그인·토큰 갱신 거절",
           f'sum by(event, provider, reason) (count_over_time({be} |~ "event=(social_id_token|refresh_token)_rejected" | json message="message" '
           '| regexp "event=(?P<event>[a-z_]+)" | regexp "provider=(?P<provider>[A-Z]+)" | regexp "reason=(?P<reason>.+?)( at .*| sessionId=.*)?$" [$__range]))',
           {"event": "이벤트", "provider": "제공자", "reason": "이유"}, 10)

    b.row("외부 서비스 호출 (Gemini·Expo·카카오·애플·환율)")
    hc = 'http_client_requests_seconds'
    sel = '{host=~"$host"}'
    b.ts("호출 횟수", [q(f'sum by(client_name, status) (increase({hc}_count{sel}[$__rate_interval]))', "{{client_name}} {{status}}")],
         w=8, unit="short", field=BARS_FIELD, options=TS_LIST, desc="CLIENT_ERROR와 IO_ERROR는 응답을 받지 못한 호출입니다.")
    b.ts("평균 응답 시간", [q(f'sum by(client_name) (rate({hc}_sum{sel}[$__rate_interval])) / sum by(client_name) (rate({hc}_count{sel}[$__rate_interval]))', "{{client_name}}")],
         w=8, unit="s", options=TS_LIST)
    b.ts("가장 느린 호출", [q(f'max by(client_name) ({hc}_max{sel})', "{{client_name}}")], w=8, unit="s", options=TS_LIST)

    tokens = lambda field, label: q(
        f'sum by(model) (sum_over_time({be} |= "event=gemini_tokens_used" | json message="message" '
        '| regexp "model=(?P<model>[^ ]+) inputTokens=(?P<input>[0-9]+) outputTokens=(?P<output>[0-9]+) thoughtTokens=(?P<thought>[0-9]+)" '
        f'| unwrap {field} | __error__="" [$__auto]))', "{{model}} " + label)
    b.ts("Gemini 토큰 사용량", [tokens("input", "입력"), tokens("output", "출력"), tokens("thought", "생각")],
         w=24, h=7, ds=LOKI, unit="short", field=BARS_FIELD, options=TS_SUM_RIGHT,
         desc="영수증 인식 요금은 토큰 수로 정해집니다. 생각 토큰은 출력 요금으로 계산합니다. 2026-12-22 이후 기록만 있습니다.")

    b.row("예약 작업·대기열")
    ts = 'tasks_scheduled_execution_seconds'
    counts("예약 작업 실행 결과", f'sum by(code_function, outcome, error) (increase({ts}_count{sel}[$__range])) > 0.5',
           {"code_function": "작업", "outcome": "결과", "error": "오류"}, 8, 8, ds=PROM,
           desc="collect=기준 환율 수집, check=푸시 전달 결과 확인, retry=애플 연결 해제 재시도, delete*=보관 기간이 지난 기록 삭제")
    b.ts("작업별 걸린 시간(최대)", [q(f'max by(code_function) ({ts}_max{sel})', "{{code_function}}")], w=8, unit="s", options=TS_LIST)
    b.ts("기다리는 푸시·이벤트 작업", [q('executor_queued_tasks{host=~"$host", name!="taskScheduler"}', "{{name}}")], w=8, unit="short",
         options=TS_LIST, desc="계속 쌓이면 푸시가 늦어지거나 빠집니다.")

    b.row("컨테이너·DB (모든 서버, 1분마다 기록)")
    b.ts("컨테이너 메모리(상한 대비)", [q('100 * ject_container_memory_bytes / on(host, container) (ject_container_memory_limit_bytes > 0)', "{{container}}")],
         w=12, unit="percent", options=TS_LIST, desc="100%에 닿으면 강제 종료됩니다.")
    b.ts("컨테이너 CPU(1코어=100%)", [q('ject_container_cpu_percent', "{{container}}")], w=12, unit="percent", options=TS_LIST)
    b.ts("저절로 다시 시작한 횟수(15분)", [q('increase(ject_container_restart_count[15m]) > 0', "{{container}}")], w=8, unit="short",
         field=BARS_FIELD, options=TS_LIST, desc="배포는 세지 않습니다. 값이 있으면 죽어서 다시 뜬 것입니다.")
    b.ts("DB 연결 수", [q('ject_pg_connections', "{{host}} {{state}}"), q('ject_pg_max_connections', "{{host}} 최대")], w=8, unit="short", options=TS_LIST)
    b.ts("오래 열린 트랜잭션·잠금 대기", [q('ject_pg_oldest_transaction_seconds', "{{host}} 트랜잭션(초)"),
                                q('ject_pg_lock_waiting', "{{host}} 잠금 대기(건)")], w=8, unit="short", options=TS_LIST)
    b.panel("logs", "느린 쿼리(개발 0.5초·운영 1초 이상)·잠금 대기",
            [q('{service="postgres"} |~ "duration: [0-9.]+ ms|still waiting for|acquired .*Lock"')], w=24, h=8, ds=LOKI,
            options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                     "prettifyLogMessage": False, "dedupStrategy": "none"})

    b.row("배포·서버 작업·추적")
    b.panel("logs", "배포 기록과 서버 작업 실패",
            [q('{job="systemd"} |~ "(?i)deploy |rollback|성공|실패|fail|error|oom|out of memory"')], w=16, h=8, ds=LOKI,
            options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                     "prettifyLogMessage": False, "dedupStrategy": "none"})
    b.ts("추적 수신·거절(5분)", [q('sum(increase(otelcol_receiver_accepted_spans_total[5m]))', "받음"),
                          q('sum(increase(otelcol_receiver_refused_spans_total[5m]))', "거절")], w=8, unit="short", options=TS_LIST)

    b.row("원본 로그")
    b.panel("logs", "오류·경고 로그", [q(f'{warn} | json message="message", rid="requestId" | line_format `{{{{.level}}}} {{{{.message}}}} 요청 {{{{.rid}}}}`')],
            w=24, h=12, ds=LOKI,
            options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                     "prettifyLogMessage": False, "dedupStrategy": "none"})
    return b


def write_dashboards():
    out = []
    for b in (overview(), app(), logs(), issues(), health()):
        path = os.path.join(HERE, "dashboards", f"{b.uid}.json")
        with open(path, "w") as f:
            json.dump(b.json(), f, ensure_ascii=False, indent=1)
            f.write("\n")
        out.append(path)
    return out


if __name__ == "__main__":
    print(write_rules())
    for p in write_dashboards():
        print(p)
