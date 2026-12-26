#!/bin/sh
# Chạy trong container "backup" (docker-compose.prod.yml). Mỗi BACKUP_INTERVAL_SECONDS: pg_dump + nén dữ liệu MinIO vào
# /backups (= ./backups/prod trên server). KHÔNG xoá bản nào: backup giữ mãi, dọn bằng tay khi cần. Khôi phục: deploy/README.md.
set -eu
mkdir -p /backups
while true; do
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  # ghi vào tên tạm rồi đổi tên: bản dump dở dang (lỗi giữa chừng) không bao giờ mang tên db-*.dump
  if pg_dump -Fc -f "/backups/db-$ts.dump.part"; then
    mv "/backups/db-$ts.dump.part" "/backups/db-$ts.dump"
    echo "{\"level\":\"INFO\",\"msg\":\"backup db ok\",\"file\":\"db-$ts.dump\",\"bytes\":$(wc -c < "/backups/db-$ts.dump")}"
  else
    echo "{\"level\":\"ERROR\",\"msg\":\"backup db FAILED\",\"file\":\"db-$ts.dump.part\"}"
  fi
  if [ -d /minio ]; then
    if tar -czf "/backups/files-$ts.tar.gz" -C /minio .; then
      echo "{\"level\":\"INFO\",\"msg\":\"backup files ok\",\"file\":\"files-$ts.tar.gz\"}"
    else
      echo "{\"level\":\"ERROR\",\"msg\":\"backup files FAILED\"}"
    fi
  fi
  sleep "${BACKUP_INTERVAL_SECONDS:-86400}"
done
