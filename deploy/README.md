# Triển khai production

```
Internet ──443──▶ Caddy (HTTPS Let's Encrypt, header bảo mật, log JSON)
                   ├─ /        ▶ web  (Next.js standalone, :3000)
                   └─ /api/*   ▶ api  (FastAPI, uvicorn N worker, :8000)  ── postgres (pgvector) · redis · minio
migrate (Alembic, chạy xong rồi thoát) ─▶ api chỉ khởi động sau khi migrate thành công
backup  (pg_dump + nén MinIO mỗi ngày ─▶ ./backups/prod, không tự xoá)
```

Chỉ Caddy mở cổng 80/443. Postgres, Redis, MinIO và api chỉ nằm trong mạng nội bộ Docker.

## Lần đầu

Cần một VPS Linux có Docker (2 vCPU / 4 GB RAM là đủ cho bản demo) và một domain có bản ghi A trỏ về IP của VPS.

```bash
sudo mkdir -p /opt/techzone && cd /opt/techzone
git clone <repo> .                                  # hoặc chỉ chép docker-compose.prod.yml + deploy/
cp deploy/.env.prod.example .env.prod && chmod 600 .env.prod
nano .env.prod                                      # DOMAIN, mật khẩu, GEMINI_API_KEY, JWT_SECRET, ADMIN_PASSWORD...
mkdir -p backups/prod
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
curl https://<DOMAIN>/api/health/ready              # {"ok": true, "checks": {...}}
```

Khi khởi động lần đầu, api sẽ embed tài liệu RAG (tốn quota Gemini embedding, khoảng 1.600 đoạn). Cách tránh: nạp bản backup từ máy dev (xem "Khôi phục"), hoặc đặt `RAG_BUILD_INDEX=false` rồi bật lại sau.

## Bí mật

- Mọi khoá chỉ nằm trong `.env.prod` trên server (`chmod 600`, đã có trong `.gitignore`). Image Docker không chứa khoá nào (`.dockerignore` loại `.env*`).
- GitHub Actions chỉ cần `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_DOMAIN`, đặt trong environment `production`. Bật "Required reviewers" để mỗi lần deploy phải có người duyệt.
- Đổi khoá: sửa `.env.prod` rồi chạy `docker compose ... up -d`. Đổi `JWT_SECRET` thì mọi người phải đăng nhập lại.
- Bản demo công khai: chỉ bật `PAYMENT_SANDBOX=true` nếu chấp nhận ai cũng bấm "đã thanh toán" được, và không dùng khoá cổng thanh toán thật.

## Cập nhật phiên bản

- Tự động: đẩy tag `v*`. Workflow `.github/workflows/deploy.yml` sẽ build image, đẩy lên GHCR, rồi SSH vào server: backup DB → `pull` → `up -d` (migrate tự chạy trước api) → chờ `/api/health/ready`.
- Bằng tay: `git pull && docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build`.
- Migration chỉ thêm bảng / cột (xem `migrations/versions/`). Trước khi chạy có thể xem SQL bằng `docker compose ... run --rm migrate python scripts/migrate.py --sql`.

## Health check và log

| Endpoint | Dùng cho |
|---|---|
| `GET /api/health/live` | tiến trình còn sống (healthcheck trong Dockerfile), không chạm DB |
| `GET /api/health/ready` | DB trả lời, schema đúng revision, Redis trả lời; lỗi thì trả 503 (compose chờ cái này trước khi mở Caddy) |
| `GET /api/health` | chi tiết: RAG, Telegram, quota Gemini, Redis Pub/Sub |

Log api ở dạng JSON một dòng (`LOG_FORMAT=json`), mỗi request có `request_id`. Mã này cũng được trả ở header `X-Request-ID`, và Caddy tự sinh nếu request chưa có. Access log không ghi query string vì có thể chứa chữ ký thanh toán. Docker giữ log tối đa 5 × 20 MB cho mỗi container. Xem log: `docker compose ... logs -f api | jq`.

## Backup

- Container `backup` chạy mỗi `BACKUP_INTERVAL_SECONDS` (mặc định 1 ngày). Mỗi lần tạo `db-<giờ>.dump` (pg_dump định dạng custom) và `files-<giờ>.tar.gz` (dữ liệu MinIO: ảnh sản phẩm, bằng chứng) trong `./backups/prod`.
- **Không tự xoá bản nào.** Theo dõi dung lượng ổ đĩa và dọn bằng tay. Nên chép `backups/prod` sang nơi khác (máy khác / object storage), vì backup nằm cùng máy với DB thì mất máy là mất luôn.
- Backup ngay lập tức: `docker compose ... exec backup sh -c 'pg_dump -Fc -f /backups/db-manual-$(date -u +%Y%m%dT%H%M%SZ).dump'`.
- Máy dev: `python scripts/backup.py` (dump vào `backups/`), `python scripts/backup.py --list`.

## Khôi phục (luôn vào database MỚI, không ghi đè)

```bash
# máy dev
python scripts/backup.py --restore backups/db-XXXX.dump --into support_restore
# production
python scripts/backup.py --container techzone-postgres-1 --restore backups/prod/db-XXXX.dump --into support_restore
```

Kiểm tra DB mới. Nếu ổn thì trỏ api sang DB đó: đặt `POSTGRES_DB=support_restore` trong `.env.prod` rồi chạy `up -d`. DB cũ vẫn còn nguyên, bạn tự quyết định khi nào bỏ. Khôi phục ảnh / bằng chứng: giải nén `files-<giờ>.tar.gz` vào một volume MinIO mới.

Đã thử ngày 28/11: backup DB dev 12 MB, khôi phục vào `support_restore_test` ra đủ 27 bảng, số đơn, 1.565 đoạn RAG và đúng revision `0003_payment_reconcile`.
