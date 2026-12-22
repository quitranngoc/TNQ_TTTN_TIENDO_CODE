# TicketDesk — Production Runbook

Tài liệu vận hành hệ thống **TicketDesk** (Django 6.1 + DRF + HTMX + PostgreSQL 16 + Celery/Redis + Sentry).

---

## 1. Thông tin hệ thống

| Hạng mục | Giá trị |
| --- | --- |
| **Người phụ trách** | Trần Ngọc Quí (`qtran19052004@gmail.com`) |
| **Mã nguồn (GitHub)** | https://github.com/quitranngoc/TNQ_TTTN_TIENDO_CODE (nhánh chính: `Develop`) |
| **Container Registry (GHCR)** | `ghcr.io/quitranngoc/tnq_tttn_tiendo_code` (Public — tags: `latest`, `Develop`, `sha-<commit>`) |
| **Production URL (Render.com)** | https://ticketdesk-9ssk.onrender.com (HTTPS tự động) |
| **Health Check Endpoint** | https://ticketdesk-9ssk.onrender.com/healthz/ |
| **API Swagger Docs** | https://ticketdesk-9ssk.onrender.com/docs |
| **Database Production** | Render Managed PostgreSQL (`ticketdesk-db`, Region Singapore) |
| **Database Local Docker** | Container `db` (`postgres:16`, port `localhost:5433`, volume `pgdata`) |
| **Giám sát lỗi (Sentry)** | Sentry Organization (Project: `ticketdesk`, có Alert Rule gửi Email khi xuất hiện lỗi mới) |
| **Nơi lưu Secret** | Render Environment Variables (production) và tệp `.env` cục bộ (không commit lên Git; mẫu tại `.env.example`) |

---

## 2. Quy trình Deploy & Rollback

### A. Trên Render.com (môi trường chạy thật hiện tại)
1. **Deploy tự động:** Mở Pull Request từ nhánh tính năng vào `Develop` → chờ GitHub Actions CI (`Lint & Pytest`) pass xanh → Merge PR vào `Develop` → Render tự động build Docker image, chạy `python manage.py migrate --noinput`, khởi động Gunicorn và xác minh `/healthz/`.
2. **Deploy thủ công:** Vào Render Dashboard → Service `ticketdesk` → **Manual Deploy → Deploy latest commit**.
3. **Rollback trên Render:** Vào Service `ticketdesk` → tab **Events** → chọn bản deploy thành công trước đó → bấm **Rollback to this deploy**.

### B. Trên VPS Linux (Docker Compose + Nginx + Certbot)
1. **Cấu hình Nginx & HTTPS:**
   ```bash
   sudo cp deploy/nginx/ticketdesk.conf /etc/nginx/sites-available/ticketdesk
   sudo ln -s /etc/nginx/sites-available/ticketdesk /etc/nginx/sites-enabled/
   sudo nginx -t && sudo systemctl reload nginx
   sudo certbot --nginx -d ticketdesk.example.com
   ```
2. **Deploy phiên bản mới nhất:**
   ```bash
   bash scripts/deploy.sh
   ```
3. **Rollback về image tag trước đó (ví dụ `sha-5420491`):**
   ```bash
   bash scripts/deploy.sh sha-5420491
   ```
4. **Kiểm tra checklist bảo mật trước mỗi bản phát hành:**
   ```bash
   python manage.py check --deploy --settings=config.settings_prod
   ```
   Bắt buộc: `DEBUG=False`, `ALLOWED_HOSTS` khớp tên miền, `DJANGO_SECRET_KEY` đọc từ biến môi trường, kết quả `check --deploy` trả về `0 issues`.

---

## 3. Xem Log & Giám sát

- **Trên Render:** Render Dashboard → Service `ticketdesk` → tab **Logs** (chế độ *Live tail*).
- **Trên VPS / Docker local:**
  ```bash
  docker compose logs -f web worker beat
  docker compose logs --tail=200 web
  ```
- **Kiểm tra trạng thái dịch vụ & health check:**
  ```bash
  curl -fsS https://ticketdesk-9ssk.onrender.com/healthz/
  ```
- **Theo dõi lỗi 500 & stack trace:** Kiểm tra mục **Issues** trên Sentry Dashboard và hộp thư cảnh báo Email.

---

## 4. Xử lý sự cố thường gặp

| Sự cố | Dấu hiệu | Cách xử lý |
| --- | --- | --- |
| **Site trả lỗi 500 sau deploy** | Sentry bắn cảnh báo, log `web` có Traceback | 1. Mở Sentry/Logs xem nguyên nhân.<br>2. Nếu không sửa nhanh được trong 5 phút → **Rollback** về bản deploy/tag image ổn định trước đó.<br>3. Điều tra và vá lỗi trên nhánh mới rồi mở PR. |
| **Health check `/healthz/` fail** | Render báo `Failed deploy` hoặc `503` | Kiểm tra log `web`, biến `DATABASE_URL`, `ALLOWED_HOSTS` và đảm bảo `SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]` còn hiệu lực. |
| **Redis chết / không kết nối được** | Worker báo lỗi kết nối Redis, cache chậm | Kiểm tra `docker compose ps redis`, khởi động lại `docker compose restart redis worker beat`; tạm thời set `USE_REDIS_CACHE=False` nếu cần duy trì web. |
| **Migration lỗi giữa chừng** | Container `web` thoát với mã lỗi khi chạy `migrate` | Không xóa cột trực tiếp trong 1 lần deploy (luôn làm 2 pha: pha 1 bỏ code dùng cột, pha 2 mới xóa cột). Nếu migration hỏng dữ liệu → rollback code + khôi phục từ bản backup gần nhất. |
| **Hết dung lượng ổ đĩa (VPS)** | Lỗi `No space left on device`, Postgres không ghi được | Chạy `df -h`, dọn image/container cũ bằng `docker system prune -f`, kiểm tra thư mục backup cũ (`find /srv/backup -name "*.dump" -mtime +14 -delete`). |

---

## 5. Backup & Khôi phục Database

> Nguyên tắc: **Backup chưa từng khôi phục thử thì chưa được coi là backup.** Luôn lưu bản sao ra ngoài server (ví dụ máy cá nhân hoặc cloud storage).

### A. Lịch backup định kỳ trên VPS (Cron — 02:00 sáng mỗi ngày)
```cron
0 2 * * * COMPOSE_FILE=/srv/ticketdesk/docker-compose.prod.yml BACKUP_DIR=/srv/backup /srv/ticketdesk/scripts/backup.sh >> /var/log/ticketdesk-backup.log 2>&1
```

### B. Chạy backup thủ công
- Linux / macOS / Git Bash:
  ```bash
  bash scripts/backup.sh
  ```
- Windows PowerShell (Docker local):
  ```powershell
  docker compose exec -T db pg_dump -U postgres -Fc -f /tmp/ticketdesk_manual.dump ticketdesk
  docker compose cp db:/tmp/ticketdesk_manual.dump backups\ticketdesk_manual.dump
  ```

### C. Khôi phục từ file `.dump`
- Linux / macOS / Git Bash:
  ```bash
  bash scripts/restore.sh backups/ticketdesk_YYYY-MM-DD_HHMMSS.dump
  ```
- Windows PowerShell (Docker local):
  ```powershell
  docker compose cp backups\ticketdesk_manual.dump db:/tmp/restore.dump
  docker compose exec -T db pg_restore -U postgres -d ticketdesk --clean --if-exists --no-owner --no-privileges /tmp/restore.dump
  ```

---

## 6. Nhật ký diễn tập Backup → Xóa dữ liệu → Khôi phục

- **Thời điểm diễn tập:** `2026-12-22 22:55 (GMT+7)`
- **Người thực hiện:** Trần Ngọc Quí
- **Môi trường:** PostgreSQL 16 Docker (`django_27_10_ticketdesk-db-1`, database `ticketdesk`, cổng `localhost:5433`)
- **Tệp backup:** `backups/ticketdesk_2026-12-22_225459.dump` (`55,970 bytes`, `155` mục hợp lệ qua `pg_restore --list`)
- **Thao tác mô phỏng sự cố:** Xóa thử 2 bản ghi (`1` dòng mới nhất trong bảng `comment`, `1` dòng mới nhất trong bảng `export_job`)
- **Thời gian khôi phục (`pg_restore --clean --if-exists`):** `0.9 giây` (exit code `0`)
- **Kết quả đối chiếu dữ liệu:**

| Bảng | Trước khi xóa | Sau khi xóa thử | Sau khi khôi phục | Kết quả |
| --- | :---: | :---: | :---: | :---: |
| `auth_user` | 8 | 8 | 8 | ✅ Khớp |
| `user_profile` | 8 | 8 | 8 | ✅ Khớp |
| `category` | 5 | 5 | 5 | ✅ Khớp |
| `ticket` | 8 | 8 | 8 | ✅ Khớp |
| `comment` | 1 | 0 | 1 | ✅ Khôi phục đủ |
| `attachment` | 4 | 4 | 4 | ✅ Khớp |
| `export_job` | 6 | 5 | 6 | ✅ Khôi phục đủ |

- **Kết luận:** **PASS** — Bản backup hợp lệ, quy trình khôi phục nhanh (`< 1s`) và bảo toàn 100% dữ liệu.
