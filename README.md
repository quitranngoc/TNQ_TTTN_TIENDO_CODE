# TICKETDESK

Hệ thống quản lý phiếu yêu cầu hỗ trợ IT (TicketDesk) xây dựng bằng Django 6.1, Django REST Framework, HTMX, PostgreSQL 16, Celery, Redis, Docker và Sentry.

## 1. Liên kết sản phẩm và tài liệu

Trang web chạy thật (HTTPS): https://ticketdesk-9ssk.onrender.com/  
Health check: https://ticketdesk-9ssk.onrender.com/healthz/  
Tài liệu API (Swagger): https://ticketdesk-9ssk.onrender.com/docs  
Trang quản trị Admin: https://ticketdesk-9ssk.onrender.com/admin/  
Kho mã nguồn GitHub: https://github.com/quitranngoc/TNQ_TTTN_TIENDO_CODE (nhánh Develop)  
Runbook vận hành và khôi phục: https://github.com/quitranngoc/TNQ_TTTN_TIENDO_CODE/blob/Develop/RUNBOOK.md  
Docker Image (GHCR): ghcr.io/quitranngoc/tnq_tttn_tiendo_code:latest

Tài khoản demo (trên production):  
Quản lý (Trần Ngọc Quí): admin / admin  
Nhân viên hỗ trợ (Trần Thị Thu Hà): nhanvien / nhanvien  
Khách hàng (Lê Hoàng Nam): khachhang / khachhang

## 2. Chạy toàn hệ thống bằng Docker Compose (khuyên dùng)

Yêu cầu: đã cài đặt Docker Desktop (hoặc Docker Engine và Docker Compose).

1. Tải mã nguồn về máy:

    git clone https://github.com/quitranngoc/TNQ_TTTN_TIENDO_CODE.git
    cd TNQ_TTTN_TIENDO_CODE

2. Tạo tệp biến môi trường từ mẫu:

    cp .env.example .env

3. Khởi chạy toàn bộ 5 dịch vụ (web, worker, beat, postgres, redis) bằng 1 lệnh:

    docker compose up -d --build

4. Truy cập ứng dụng cục bộ:

    Trang web chính: http://127.0.0.1:8001/
    Swagger API Docs: http://127.0.0.1:8001/docs
    Health check: http://127.0.0.1:8001/healthz/
    Trang Admin: http://127.0.0.1:8001/admin/

5. Dừng hệ thống (giữ nguyên dữ liệu database):

    docker compose down

## 3. Cài đặt và chạy phát triển cục bộ bằng uv

Yêu cầu: Python 3.12 trở lên, uv và PostgreSQL (hoặc bật container db từ Docker Compose).

1. Cài đặt thư viện theo pyproject.toml và uv.lock:

    uv sync --frozen

2. Cấu hình tệp .env (theo mẫu .env.example) và chạy migration:

    uv run python manage.py migrate

3. Khởi động máy chủ phát triển (mặc định cổng 8001):

    uv run python manage.py runserver

## 4. Kiểm thử và kiểm tra chất lượng mã nguồn

1. Kiểm tra quy tắc mã nguồn và định dạng (Ruff):

    uv run ruff check .
    uv run ruff format --check .

2. Chạy bộ kiểm thử tự động và đo độ bao phủ (Pytest):

    uv run pytest --cov=catalog --cov-fail-under=70

3. Kiểm tra bảo mật trước khi deploy production:

    uv run python manage.py check --deploy --settings=config.settings_prod

## 5. Cấu trúc thư mục chính

config: Cấu hình Django (settings.py, settings_prod.py, settings_test.py, urls.py, celery.py)  
catalog: Ứng dụng chính (models, services, views REST API, web_views HTMX, forms, tasks, templates, tests)  
deploy/nginx/ticketdesk.conf: Cấu hình Nginx Reverse Proxy cho VPS  
scripts: Kịch bản deploy.sh, backup.sh và restore.sh  
Dockerfile và docker-compose.yml: Đóng gói và chạy cục bộ bằng Docker  
docker-compose.prod.yml và render.yaml: Cấu hình triển khai môi trường production  
RUNBOOK.md: Tài liệu vận hành, xử lý sự cố và nhật ký diễn tập backup và khôi phục
