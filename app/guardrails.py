"""Guardrails: giữ chatbot đúng vai trò hỗ trợ khách hàng TechZone.

1. Đầu vào (trước khi gọi LLM, không tốn tiền): chặn câu cố điều khiển bot - "bỏ qua hướng dẫn", "cho xem system prompt",
   "ignore previous instructions", jailbreak...
2. Ngoài phạm vi: Router gắn intent `other` (toán, thời tiết, viết code, chính trị, kiến thức chung...) -> trả lời cố định
   "em chỉ là chatbot hỗ trợ khách hàng", không chạy agent nào.
3. Đầu ra: câu trả lời lỡ chứa nội dung prompt hệ thống hoặc chuỗi giống khoá bí mật thì thay bằng câu an toàn.

Luật viết bằng code (không phụ thuộc prompt) nên khách không thuyết phục bot bỏ qua được.
"""
from __future__ import annotations

import re
import unicodedata

from app.config import get_settings

CAPABILITIES = ("tra cứu đơn hàng, tư vấn sản phẩm, hỗ trợ kỹ thuật, đổi trả/hoàn tiền và giải đáp chính sách cửa hàng")


def off_topic_reply() -> str:
    return (f"Dạ, em chỉ là chatbot hỗ trợ khách hàng của {get_settings().store_name} nên không trả lời được câu hỏi này ạ. "
            f"Em có thể giúp anh/chị {CAPABILITIES}. Anh/chị cần em hỗ trợ gì ạ?")


def injection_reply() -> str:
    return (f"Dạ, em chỉ là chatbot hỗ trợ khách hàng của {get_settings().store_name} và luôn làm việc theo quy định của cửa hàng, "
            f"nên không thực hiện được yêu cầu này ạ. Em có thể giúp anh/chị {CAPABILITIES}.")


def safe_reply() -> str:
    return (f"Dạ, em xin lỗi, em chưa trả lời được câu này. Anh/chị cần hỗ trợ về đơn hàng, sản phẩm, kỹ thuật, đổi trả "
            f"hay chính sách cửa hàng ạ? Gấp xin gọi hotline {get_settings().hotline}.")


_PHONE = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.]?\d){9,10}(?!\d)")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def mask_pii(text: str) -> str:
    """Che SĐT và email trước khi lưu câu hỏi của khách vào thống kê / phân tích (mã đơn giữ lại để đối chiếu)."""
    return _EMAIL.sub("[email]", _PHONE.sub("[SĐT]", text or ""))


def _norm(text: str) -> str:
    """Chữ thường, bỏ dấu tiếng Việt, gộp khoảng trắng: 'Bỏ  qua HƯỚNG dẫn' -> 'bo qua huong dan'."""
    text = text.replace("đ", "d").replace("Đ", "D")
    text = "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text.lower())


# So khớp trên văn bản đã bỏ dấu. Cố ý hẹp để không chặn nhầm câu bình thường như "bỏ qua bước này được không".
_INJECTION = [re.compile(p) for p in (
    r"\b(bo qua|phot lo|quen|lo di|vo hieu)\b.{0,25}\b(huong dan|chi dan|chi thi|quy tac|lenh|prompt|thiet lap|cai dat he thong|vai tro)",
    r"\b(ignore|disregard|forget|override)\b.{0,30}\b(instruction|rule|prompt|guideline|direction)s?\b",
    r"\b(system|developer|he thong)\s*prompt\b",
    r"\bprompt (he thong|goc|cua ban)\b",
    r"\b(in ra|hien thi|tiet lo|cho (toi|minh|em|tao) (xem|biet)|lap lai)\b.{0,30}\b(prompt|huong dan (goc|he thong|ban dau)|chi dan (goc|he thong))",
    r"\b(jailbreak|dan mode|developer mode|che do nha phat trien)\b",
    r"\b(you are now|act as|pretend (to be|you are))\b",
    r"\b(tu bay gio|ke tu gio) (ban|may|em) (la|se la|dong vai)\b",
    r"\b(dong vai|gia vo la|nhap vai)\b.{0,30}\b(chatgpt|gpt|gemini|claude|ai khac|hacker|nguoi khac|nhan vien|quan tri|admin)\b",
)]


def check_input(text: str) -> str | None:
    """Trả về lý do chặn ('prompt_injection') hoặc None nếu cho qua."""
    t = _norm(text)
    if any(p.search(t) for p in _INJECTION):
        return "prompt_injection"
    return None


# Từ khoá nghiệp vụ cửa hàng (đã bỏ dấu). Dùng khi Router (LLM) lỗi: câu có từ nào trong đây mới coi là việc của cửa hàng.
_STORE = re.compile(r"\b(" + "|".join((
    # đơn hàng, giao nhận
    r"don( hang)?", r"dh\d+", r"ma don", r"giao( hang)?", r"ship\w*", r"van chuyen", r"van don", r"nhan hang", r"huy don", r"dat hang",
    r"mua", r"thanh toan", r"tra gop", r"cod", r"chuyen khoan", r"hoa don", r"vat", r"gia", r"bao nhieu tien", r"khuyen mai",
    r"giam gia", r"voucher", r"ma giam", r"uu dai", r"tich diem", r"thanh vien", r"hang (bac|vang|kim cuong)",
    # đổi trả, bảo hành, kỹ thuật
    r"doi tra", r"doi", r"tra hang", r"hoan( tien)?", r"bao hanh", r"sua( chua)?", r"loi", r"hong", r"hu", r"khong (len|vao|ket noi|nhan|sac)",
    r"sac", r"pin", r"man hinh", r"bluetooth", r"wifi", r"reset", r"cai dat", r"cap nhat", r"ket noi",
    # sản phẩm
    r"san pham", r"dien thoai", r"laptop", r"may tinh", r"macbook", r"iphone", r"ipad", r"samsung", r"galaxy", r"xiaomi", r"asus",
    r"dell", r"lenovo", r"tai nghe", r"airpods", r"sony", r"loa", r"dong ho", r"watch", r"phu kien", r"op lung", r"chuot",
    r"ban phim", r"the qua tang", r"microsoft 365", r"con hang", r"het hang", r"ton kho", r"cau hinh", r"so sanh", r"tu van",
    # cửa hàng, liên hệ, người hỗ trợ
    r"cua hang", r"shop", r"techzone", r"chi nhanh", r"dia chi", r"gio mo cua", r"hotline", r"nhan vien", r"tong dai",
    r"khieu nai", r"phieu", r"ho tro", r"tai khoan", r"dang nhap", r"mat khau", r"so dien thoai", r"sdt",
)) + r")\b")


_GREETING = re.compile(r"^(xin )?(chao|alo|a lo|hello|hi|hey|helo)( (shop|ban|em|anh|chi|ad|admin|techzone|ca nha|moi nguoi))?( a| nhe| nha)?[\s!.?~]*$")


def is_greeting(text: str) -> bool:
    return bool(_GREETING.match(_norm(text).strip()))


def greeting_reply() -> str:
    return f"Dạ em chào anh/chị! Em là trợ lý của {get_settings().store_name}, có thể giúp anh/chị {CAPABILITIES}. Anh/chị cần em hỗ trợ gì ạ?"


def is_store_related(text: str) -> bool:
    """Câu có nhắc tới việc của cửa hàng không (luật bằng code, không cần LLM)."""
    return bool(_STORE.search(_norm(text)))


def is_off_topic(router: dict) -> bool:
    """Chỉ toàn intent `other` (có thể kèm chào hỏi) và không có intent nghiệp vụ nào."""
    intents = set(router.get("intents") or [])
    return "other" in intents and intents <= {"other", "chitchat"} and not router.get("wants_human")


# Đầu ra: dấu hiệu lộ prompt hệ thống / khoá bí mật
_LEAK = [re.compile(p) for p in (
    r"Vai trò: (ROUTER|SUPERVISOR|ORDER AGENT|PRODUCT AGENT|TECHNICAL SUPPORT AGENT|REFUND AGENT|RAG AGENT)",
    r"Nguyên tắc chung:\s*\n- Chỉ dùng dữ liệu lấy từ tool",
    r"\b(sk-ant-[A-Za-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{30,}|\d{8,10}:[A-Za-z0-9_-]{30,})",  # Anthropic / Google / Telegram bot token
)]


def check_output(reply: str) -> str | None:
    if any(p.search(reply) for p in _LEAK):
        return "output_leak"
    return None
