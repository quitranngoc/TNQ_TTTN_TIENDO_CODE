# TICKETDESK PRODUCTION RUNBOOK

Tài liệu vận hành hệ thống TicketDesk (Django 6.1, DRF, HTMX, PostgreSQL, Celery, Redis, Sentry).

## 1. Thông tin hệ thống

Người phụ trách: Trần Ngọc Quí (qtran19052004@gmail.com)  
Kho mã nguồn: https://github.com/quitranngoc/TNQ_TTTN_TIENDO_CODE (nhánh chính: Develop)  
Docker Image (GHCR): ghcr.io/quitranngoc/tnq_tttn_tiendo_code (tag: latest, Develop, sha-commit)  
Trang web chạy thật: https://ticketdesk-9ssk.onrender.com (HTTPS tự động)  
Health check: https://ticketdesk-9ssk.onrender.com/healthz/  
Tài liệu API (Swagger): https://ticketdesk-9ssk.onrender.com/docs  
Trang quản trị Admin: https://ticketdesk-9ssk.onrender.com/admin/  
Database Production: Render PostgreSQL 18.7 (ticketdesk-db / ticketdesk_0nsb, Singapore, SSL Require)  
Database Local Docker: Container db (PostgreSQL 16, cổng localhost:5433, volume pgdata)  
Giám sát lỗi: Sentry project ticketdesk (bật Alert Rule gửi Email khi phát sinh lỗi mới)  
Nơi lưu Secret: Render Environment Variables (production) và tệp .env cục bộ (mẫu tại .env.example)

## 2. Quy trình Deploy và Rollback

Luồng phát hành chuẩn:  
Nhánh tính năng -> Pull Request -> CI (Ruff + Pytest) xanh -> Merge vào Develop -> Build GHCR + Render Auto Deploy -> Kiểm tra /healthz/

### A. Trên Render.com (môi trường đang chạy thật)

1. Deploy tự động: Merge Pull Request vào nhánh Develop, Render sẽ tự build Docker image, chạy migrate, khởi động Gunicorn và kiểm tra /healthz/.
2. Deploy thủ công: Mở Render Dashboard -> chọn service ticketdesk -> bấm Manual Deploy -> chọn Deploy latest commit.
3. Rollback nhanh: Mở service ticketdesk -> vào tab Events -> chọn bản deploy ổn định trước đó -> bấm Rollback to this deploy.

### B. Trên VPS Linux (Docker Compose + Nginx + Certbot)

1. Cài cấu hình Nginx và cấp chứng chỉ HTTPS:

    sudo cp deploy/nginx/ticketdesk.conf /etc/nginx/sites-available/ticketdesk
    sudo ln -s /etc/nginx/sites-available/ticketdesk /etc/nginx/sites-enabled/
    sudo nginx -t && sudo systemctl reload nginx
    sudo certbot --nginx -d ticketdesk.example.com

2. Deploy bản mới nhất:

    bash scripts/deploy.sh

3. Rollback về bản trước (ví dụ tag sha-5420491):

    bash scripts/deploy.sh sha-5420491

4. Kiểm tra bảo mật trước mỗi bản phát hành (yêu cầu 0 issues):

    python manage.py check --deploy --settings=config.settings_prod

## 3. Xem Log và Giám sát

1. Log trên Render: Vào Render Dashboard -> service ticketdesk -> tab Logs (chế độ Live tail).
2. Log trên VPS hoặc Docker local:

    docker compose logs -f web worker beat
    docker compose logs --tail=200 web

3. Kiểm tra web và kết nối database còn sống:

    curl -fsS https://ticketdesk-9ssk.onrender.com/healthz/

4. Theo dõi lỗi 500 và stack trace: Kiểm tra tab Issues trên Sentry Dashboard và hộp thư Email cảnh báo.

## 4. Xử lý sự cố thường gặp

1. Lỗi 500 sau khi deploy  
Dấu hiệu: Sentry gửi Email báo lỗi, log web hiện Traceback.  
Cách xử lý: Xem nguyên nhân trên Sentry và Logs. Nếu không sửa kịp trong 5 phút thì Rollback ngay về bản ổn định trước đó rồi mới điều tra.

2. Health check /healthz/ lỗi  
Dấu hiệu: Render báo Failed deploy hoặc trả mã 503.  
Cách xử lý: Kiểm tra log web, biến DATABASE_URL, ALLOWED_HOSTS và cấu hình SECURE_REDIRECT_EXEMPT cho /healthz/.

3. Redis ngừng hoạt động  
Dấu hiệu: Worker báo lỗi kết nối Redis, thống kê tải chậm.  
Cách xử lý: Chạy docker compose restart redis worker beat. Có thể tạm đặt USE_REDIS_CACHE=False để web vẫn phục vụ bình thường.

4. Migration lỗi giữa chừng  
Dấu hiệu: Container web thoát với mã lỗi khi chạy migrate.  
Cách xử lý: Luôn xóa cột theo 2 lần deploy (lần 1 bỏ code dùng cột, lần 2 mới xóa cột). Nếu hỏng dữ liệu thì rollback và khôi phục từ bản backup gần nhất.

5. Hết dung lượng ổ đĩa (VPS)  
Dấu hiệu: Lỗi No space left on device, PostgreSQL không ghi được dữ liệu.  
Cách xử lý: Kiểm tra bằng df -h, dọn container/image cũ bằng docker system prune -f và xóa bớt tệp backup quá hạn.

## 5. Backup và Khôi phục Database

Nguyên tắc: Chỉ coi là có backup khi đã thử khôi phục thành công, và luôn giữ ít nhất 1 bản sao ngoài máy chủ.

Luồng thao tác:  
PostgreSQL -> pg_dump (.dump) -> Kiểm tra bằng pg_restore --list -> Lưu bản sao -> Khôi phục bằng pg_restore --clean

### A. Lịch backup tự động hằng ngày trên VPS (02:00 sáng)

    0 2 * * * COMPOSE_FILE=/srv/ticketdesk/docker-compose.prod.yml BACKUP_DIR=/srv/backup /srv/ticketdesk/scripts/backup.sh >> /var/log/ticketdesk-backup.log 2>&1

### B. Backup thủ công

1. Trên Linux / macOS / Git Bash:

    bash scripts/backup.sh

2. Trên Windows PowerShell (Docker local):

    docker compose exec -T db pg_dump -U postgres -Fc -f /tmp/ticketdesk_manual.dump ticketdesk
    docker compose cp db:/tmp/ticketdesk_manual.dump backups\ticketdesk_manual.dump

### C. Khôi phục từ tệp .dump

1. Trên Linux / macOS / Git Bash:

    bash scripts/restore.sh backups/ticketdesk_YYYY-MM-DD_HHMMSS.dump

2. Trên Windows PowerShell (Docker local):

    docker compose cp backups\ticketdesk_manual.dump db:/tmp/restore.dump
    docker compose exec -T db pg_restore -U postgres -d ticketdesk --clean --if-exists --no-owner --no-privileges /tmp/restore.dump

## 6. Nhật ký diễn tập Backup và Khôi phục

Thời điểm thực hiện: 2026-12-22 22:55 (GMT+7)  
Người thực hiện: Trần Ngọc Quí  
Môi trường: PostgreSQL 16 Docker (database ticketdesk, cổng localhost:5433)  
Tệp backup: backups/ticketdesk_2026-12-22_225459.dump (55,970 bytes, 155 mục hợp lệ)  
Mô phỏng sự cố: Xóa thử 2 dòng (1 dòng mới nhất bảng comment, 1 dòng mới nhất bảng export_job)  
Thời gian khôi phục: 0.9 giây (exit code 0)  
Kết luận: PASS (khôi phục toàn vẹn 100% dữ liệu)

Đối chiếu số dòng dữ liệu (Trước khi xóa / Sau khi xóa thử / Sau khi khôi phục):

auth_user: 8 / 8 / 8 (Khớp)  
user_profile: 8 / 8 / 8 (Khớp)  
category: 5 / 5 / 5 (Khớp)  
ticket: 8 / 8 / 8 (Khớp)  
comment: 1 / 0 / 1 (Khôi phục đủ)  
attachment: 4 / 4 / 4 (Khớp)  
export_job: 6 / 5 / 6 (Khôi phục đủ)
