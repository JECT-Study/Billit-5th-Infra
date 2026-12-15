# 개발 DB용 PostgreSQL + pg_cron. 가입 중 회원 주기 삭제(서버 docs/operations/configuration.md)에 쓴다.
# postgresql-17-cron 패키지가 17.12 이상을 요구해 17.11에서 올렸다.
FROM postgres:17.12-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-17-cron \
 && rm -rf /var/lib/apt/lists/*
