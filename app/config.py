from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # --- LLM ---
    # Nhà cung cấp cho Router, Supervisor và các agent: gemini (mặc định) | claude
    llm_provider: str = "gemini"
    gemini_model: str = "gemini-3.5-flash-lite"         # agent chuyên môn (gọi tool)
    gemini_supervisor_model: str = "gemini-3.1-flash-lite"  # Supervisor: kiểm duyệt + ghép câu trả lời (eval 25/11: 15/15, 3.5-flash-lite 12/15); để trống = GEMINI_MODEL
    gemini_router_model: str = "gemini-3.5-flash-lite"  # Router: phân loại, cần nhanh và rẻ
    gemini_fallback_models: str = "gemini-3.1-flash-lite"  # thử lần lượt khi model chính quá tải/treo (phân cách dấu phẩy)
    gemini_timeout: int = 40                            # giây chờ mỗi lần gọi trước khi coi là treo

    # Chỉ dùng khi LLM_PROVIDER=claude
    anthropic_api_key: str = ""             # đọc từ .env (SDK chỉ tự đọc biến môi trường hệ thống)
    model: str = "claude-opus-5-5"          # Supervisor + các agent chuyên môn
    router_model: str = "claude-opus-5-5"   # Có thể đổi sang claude-haiku-5-5 để rẻ/nhanh hơn
    router_effort: str = "low"
    agent_effort: str = "medium"
    supervisor_effort: str = "medium"
    enable_refusal_fallback: bool = True    # server-side fallback khi model từ chối (beta)
    max_agent_steps: int = 6                # giới hạn số vòng gọi tool của mỗi agent

    # --- RAG: embedding bằng Gemini hoặc Voyage; không có key nào thì dùng tìm kiếm từ khoá BM25 ---
    embedding_provider: str = "auto"        # auto | gemini | voyage | none  (auto: ưu tiên Gemini nếu có key)
    gemini_api_key: str = ""
    voyage_api_key: str = ""
    embedding_model: str = ""               # để trống = mặc định theo provider (gemini-embedding-2 / voyage-4)
    rag_top_k: int = 4
    embedding_rpm: int = 90                 # giới hạn tốc độ embed (gói Gemini miễn phí: 100 request/phút)
    embedding_dim: int = 1536               # rút gọn vector Gemini (index HNSW của pgvector tối đa 2000 chiều); 0 = mặc định model
    vector_store: str = "auto"              # auto (pgvector nếu có DATABASE_URL) | pgvector | json
    retrieval_candidates: int = 20          # số ứng viên lấy từ mỗi nhánh (vector, BM25) trước khi gộp
    rerank_provider: str = "gemini"         # gemini | none
    rerank_model: str = ""                  # để trống = GEMINI_ROUTER_MODEL
    rerank_candidates: int = 12             # số đoạn đưa cho reranker chấm
    rerank_min_score: float = 3.0           # bỏ đoạn reranker chấm dưới mức này (0-10)

    # --- LLM của RAG Agent ---
    rag_llm_provider: str = "gemini"        # gemini | claude
    rag_model: str = "gemini-3.5-flash-lite"
    rag_thinking_level: str = "low"         # minimal | low | medium | high

    def rag_uses_gemini(self) -> bool:
        return self.rag_llm_provider.lower() == "gemini" and bool(self.gemini_api_key)

    def resolved_embedding(self) -> tuple[str, str, str] | None:
        """Trả về (provider, model, api_key) hoặc None nếu không dùng embedding."""
        p = self.embedding_provider.lower()
        if p == "auto":
            p = "gemini" if self.gemini_api_key else "voyage" if self.voyage_api_key else "none"
        if p == "gemini" and self.gemini_api_key:
            model = self.embedding_model if self.embedding_model.startswith("gemini") else "gemini-embedding-2"
            return "gemini", model, self.gemini_api_key
        if p == "voyage" and self.voyage_api_key:
            model = self.embedding_model if self.embedding_model.startswith("voyage") else "voyage-4"
            return "voyage", model, self.voyage_api_key
        return None

    # --- Lưu trữ hội thoại ---
    # Ví dụ: postgresql://support:support@localhost:5432/support . Để trống = lưu trong bộ nhớ.
    database_url: str = ""
    # Chống trùng webhook. Ví dụ: redis://localhost:6379/0 . Để trống = bộ nhớ (chỉ đúng khi chạy 1 tiến trình).
    redis_url: str = ""
    webhook_dedup_ttl: int = 86400          # giây; Telegram chỉ gửi lại trong thời gian ngắn, 24h là dư

    # --- Nghiệp vụ ---
    data_dir: Path = ROOT / "data"
    runtime_dir: Path = ROOT / "data" / "runtime"
    media_dir: Path = ROOT / "data" / "media"   # ảnh sản phẩm tải lên (phục vụ tại /media/...)
    max_image_mb: int = 3
    store_name: str = "TechZone"
    # Khách CHƯA đăng nhập ở web chat: "guide" = trợ lý hướng dẫn sử dụng website, "support" = chatbot CSKH nhiều agent
    web_guest_bot: str = "guide"
    hotline: str = "1900 1234"
    # Tài khoản nhận chuyển khoản hiển thị khi khách đặt hàng (giá trị mẫu: đặt lại trong .env khi chạy thật)
    bank_name: str = "Vietcombank"
    bank_account_no: str = "0000 1234 5678"
    bank_account_name: str = "CONG TY TECHZONE (TAI KHOAN MAU)"
    # Ngày "hôm nay" của hệ thống. Để trống = dùng ngày thật; dữ liệu mẫu được sinh quanh 2026-11-24.
    today_override: str | None = "2026-11-24T09:00:00"

    # --- Đăng nhập nhân viên (dashboard) ---
    jwt_secret: str = ""                    # chuỗi ngẫu nhiên dài; để trống = sinh tạm mỗi lần chạy (đăng nhập lại sau restart)
    jwt_ttl_hours: int = 12
    admin_username: str = "admin"           # tài khoản admin tạo lần đầu khi chưa có nhân viên nào
    admin_password: str = ""                # để trống = sinh mật khẩu tạm và in ra log
    allow_staff_registration: bool = True   # cho nhân viên mới tự đăng ký (tài khoản chờ admin duyệt)
    admin_invite_code: str = ""             # mã mời để đăng ký tài khoản quản trị; để trống = tắt đăng ký admin
    customer_jwt_ttl_hours: int = 720       # khách hàng giữ đăng nhập 30 ngày
    rate_limit_register_per_hour: int = 5   # số lần đăng ký từ một IP mỗi giờ

    # --- Giới hạn tần suất ---
    rate_limit_user_per_minute: int = 12    # mỗi khách (web hoặc Telegram) tối đa N tin/phút
    rate_limit_ip_per_minute: int = 40      # web: mỗi IP tối đa N tin/phút (chặn đổi mã khách để lách giới hạn)
    rate_limit_login_per_5min: int = 10     # đăng nhập sai liên tục từ một IP
    rate_limit_orders_per_hour: int = 10    # mỗi khách tối đa N đơn đặt trên web/giờ (chặn giữ hàng ảo)
    rate_limit_suggest_per_minute: int = 10  # mỗi nhân viên tối đa N lần bấm "AI gợi ý"/phút (mỗi lần tốn 1 lượt gọi LLM)

    # --- Thống kê ---
    report_tz_offset_hours: int = 7         # ngày trong báo cáo tính theo giờ Việt Nam

    # --- Action Gateway: quyền hạn và phê duyệt thao tác (app/actions.py) ---
    approval_admin_threshold_vnd: int = 20_000_000   # khoản hoàn / thao tác trên mức này chỉ quản trị viên được duyệt
    notification_daily_limit: int = 3                # tối đa N thông báo chủ động / khách / 24 giờ
    proactive_auto_notify: bool = False              # True: thông báo chủ động mức thấp tự gửi, không chờ nhân viên duyệt

    # --- Supervisor vận hành + workflow (app/workflows/) ---
    ops_autopilot: bool = True              # chạy nền: Supervisor tự quyết định khi nào quét chủ động / phân tích nguyên nhân / lỗ hổng
    ops_interval_seconds: int = 300         # chu kỳ Supervisor vận hành xem tín hiệu
    proactive_interval_minutes: int = 30    # quét chủ động tối thiểu mỗi N phút
    stuck_order_days: int = 3               # đơn đã xác nhận quá N ngày chưa giao cho vận chuyển -> cảnh báo
    refund_sla_hours: int = 24              # yêu cầu hoàn tiền chờ duyệt quá N giờ -> cảnh báo
    waiting_staff_sla_minutes: int = 15     # khách chờ nhân viên quá N phút -> cảnh báo
    rca_window_days: int = 14               # cửa sổ phân tích nguyên nhân gốc
    rca_min_events: int = 5                 # đủ N khiếu nại/sự cố trong 24h thì Supervisor chạy RCA
    rca_cooldown_hours: int = 6             # không chạy RCA tự động dày hơn
    kg_min_unanswered: int = 3              # đủ N câu bot chưa trả lời được kể từ lần trước thì chạy tìm lỗ hổng tri thức
    kg_interval_hours: int = 24

    # --- Semantic cache (app/semantic_cache.py) ---
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.92          # cosine (embedding) để coi hai câu hỏi là một
    semantic_cache_lexical_threshold: float = 0.86  # Jaccard từ khoá khi không có embedding (hết quota / không có key)
    semantic_cache_ttl_hours: int = 168             # câu trả lời chính sách/hướng dẫn giữ 7 ngày (tài liệu đổi thì tự vô hiệu)
    embedding_cooldown_seconds: int = 600           # embedding lỗi (hết quota): tạm dùng từ khoá trong N giây rồi thử lại

    # --- Telegram Bot (token lấy từ @BotFather, không hết hạn) ---
    telegram_bot_token: str = ""
    telegram_mode: str = "auto"             # auto | polling | webhook | off
    telegram_webhook_url: str = ""          # https://<domain>/webhook/telegram (chế độ webhook)
    telegram_webhook_secret: str = ""       # chuỗi ngẫu nhiên; Telegram gửi kèm header để xác thực webhook
    telegram_api_base: str = "https://api.telegram.org"
    telegram_poll_timeout: int = 30         # giây chờ mỗi lần getUpdates

    def resolved_telegram_mode(self) -> str:
        if not self.telegram_bot_token or self.telegram_mode == "off":
            return "off"
        if self.telegram_mode == "auto":
            return "webhook" if self.telegram_webhook_url else "polling"
        return self.telegram_mode

    def now(self) -> datetime:
        return datetime.fromisoformat(self.today_override) if self.today_override else datetime.now()


@lru_cache
def get_settings() -> Settings:
    return Settings()
