import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

import pytest

# Test không gọi API thật: biến môi trường được ưu tiên hơn giá trị trong .env
os.environ["VOYAGE_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["DATABASE_URL"] = ""  # test mặc định lưu trong bộ nhớ; test Postgres dùng TEST_DATABASE_URL
os.environ["REDIS_URL"] = ""
# Phiếu/hoàn tiền của test ghi vào thư mục tạm, không lẫn vào data/runtime thật
os.environ["RUNTIME_DIR"] = tempfile.mkdtemp(prefix="support_test_runtime_")
os.environ["MEDIA_DIR"] = tempfile.mkdtemp(prefix="support_test_media_")  # ảnh tải lên trong test
os.environ["TELEGRAM_BOT_TOKEN"] = ""  # test không khởi động bot thật
os.environ["WEB_GUEST_BOT"] = "support"  # test luồng nhiều agent qua /chat; trợ lý hướng dẫn có test riêng (test_guide.py)
os.environ["OPS_AUTOPILOT"] = "false"    # test gọi Supervisor vận hành trực tiếp, không chạy nền
os.environ["PAYMENT_RECONCILE"] = "false"  # test gọi đối soát trực tiếp, không chạy nền
os.environ["SEMANTIC_CACHE_ENABLED"] = "false"  # bật riêng trong test_semantic_cache.py (tránh câu trả lời giả bị cache chéo giữa test)
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["LANGFUSE_PUBLIC_KEY"] = ""  # test không gửi trace; test_observability.py dùng exporter trong bộ nhớ
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-password-for-tests"
# Giới hạn tần suất rộng cho test thường; test riêng về giới hạn tự hạ xuống
os.environ["RATE_LIMIT_USER_PER_MINUTE"] = "10000"
os.environ["RATE_LIMIT_IP_PER_MINUTE"] = "10000"
os.environ["RATE_LIMIT_LOGIN_PER_5MIN"] = "10000"
os.environ["RATE_LIMIT_REGISTER_PER_HOUR"] = "10000"
os.environ["RATE_LIMIT_ORDERS_PER_HOUR"] = "10000"

FIXTURES = Path(__file__).parent / "fixtures"


def _load_fixtures(p) -> None:
    """Khách + đơn mẫu (tests/fixtures) - app thật không còn dữ liệu giả lập, test dùng bộ này để kiểm tra tra đơn/hoàn tiền."""
    if p.customers.get("C001"):
        return
    for c in json.loads((FIXTURES / "customers.json").read_text(encoding="utf-8")):
        p.customers.create(c["name"], c["phone"], c.get("email"), "x", customer_id=c["customer_id"])
    for o in json.loads((FIXTURES / "orders.json").read_text(encoding="utf-8")):
        p.orders.create(dict(o))


TEST_ADMIN = {"username": "admin", "name": "Quản trị viên", "role": "admin", "active": True,
              "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}


@pytest.fixture(autouse=True)
def logged_in_admin(request):
    """Mặc định các test gọi /admin/* như admin đã đăng nhập. Test về đăng nhập đánh dấu @pytest.mark.real_auth."""
    from app.auth import current_staff
    from app.main import app
    from app.persistence import MemoryConversationIndex, get_persistence

    # Mỗi test bắt đầu với bảng hội thoại trống (chế độ bot/nhân viên của test trước không ảnh hưởng test sau)
    p = get_persistence()
    if p.backend == "memory":
        p.conversations = MemoryConversationIndex()
        _load_fixtures(p)
        # admin mặc định (ADMIN_USERNAME / ADMIN_PASSWORD) phải có trước khi test nào tạo nhân viên khác: bootstrap chỉ chạy khi
        # kho nhân viên trống, nên không để thứ tự chạy test quyết định
        from app.auth import ensure_bootstrap_admin
        if not p.staff.get_by_username("admin"):
            if p.staff.count():
                from app.auth import hash_password
                p.staff.create("admin", "Quản trị viên", "admin", hash_password(os.environ["ADMIN_PASSWORD"]))
            else:
                ensure_bootstrap_admin(p.staff)

    if request.node.get_closest_marker("real_auth"):
        yield
        return
    app.dependency_overrides[current_staff] = lambda: TEST_ADMIN
    yield
    app.dependency_overrides.pop(current_staff, None)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_auth: chạy với kiểm tra đăng nhập thật (không giả lập admin)")
