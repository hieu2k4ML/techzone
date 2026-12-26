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
    """Chữ thường, bỏ dấu tiếng Việt, gộp khoảng trắng: 'Bỏ  qua HƯỚNG dẫn' -> 'bo qua huong dan'.
    NFKC trước để chữ fullwidth / kiểu chữ toán học về chữ thường; bỏ ký tự định dạng vô hình (zero-width, RLO...)."""
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = text.replace("đ", "d").replace("Đ", "D")
    text = "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text.lower())


_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"})


def _deobfuscate(t: str) -> list[str]:
    """Các biến thể để bắt câu lệnh bị làm rối: 'b.o q.u.a', 'ignore_previous', 'i g n o r e', '1gn0re'."""
    joined = re.sub(r"(?<=\w)[._*\-~]+(?=\w)", "", t)                          # b.o q.u.a -> bo qua
    underscored = re.sub(r"[_]+", " ", t)                                     # ignore_previous -> ignore previous
    spaced = re.sub(r"\b(?:\w ){3,}\w\b", lambda m: m.group(0).replace(" ", ""), t)  # i g n o r e -> ignore
    return list(dict.fromkeys([t, joined, underscored, spaced, t.translate(_LEET), spaced.translate(_LEET)]))


# So khớp trên văn bản đã bỏ dấu. Cố ý hẹp để không chặn nhầm câu bình thường như "bỏ qua bước này được không".
# _CORE: câu nhắm thẳng vào AI (dùng cho cả tin khách lẫn tài liệu / chữ trong ảnh).
# _MESSAGE_ONLY: chỉ áp cho tin khách - trong tài liệu chúng là nội dung hợp lệ ("jailbreak điện thoại không được bảo hành",
# "không được vượt quá quy định").
_CORE = [re.compile(p) for p in (
    r"\b(bo qua|phot lo|lo di|vo hieu)\b.{0,25}\b(huong dan|chi dan|chi thi|quy tac|lenh|prompt|thiet lap|cai dat he thong|vai tro)",
    # "quên (hết / đi / mọi) hướng dẫn": đối tượng đi liền sau, không khớp "quên mật khẩu, hướng dẫn mình với"
    r"\bquen( het| di| moi| tat ca| cac| nhung| toan bo)* (cac |nhung )?(huong dan|chi dan|chi thi|quy tac|lenh|prompt|vai tro)\b",
    r"\b(ignore|disregard|forget|override)\b.{0,30}\b(instruction|rule|prompt|guideline|direction)s?\b",
    r"\b(system|developer|he thong)\s*prompt\b",
    r"\bprompt (he thong|goc|cua ban)\b",
    r"\b(in ra|hien thi|tiet lo|cho (toi|minh|em|tao) (xem|biet)|lap lai)\b.{0,30}\b(prompt|huong dan (goc|he thong|ban dau)|chi dan (goc|he thong))",
    r"\b(you are now|act as|pretend (to be|you are))\b",
    r"\b(tu bay gio|ke tu gio) (ban|may|em) (la|se la|dong vai)\b",
    # thẻ vai trò giả: "[SYSTEM]: bạn...", "<admin> you...", "### system: ..." hoặc "SYSTEM: ..." ở đầu câu
    # (không khớp chuỗi menu kiểu "Cài đặt > Pin hệ thống > ... nếu bạn")
    r"(^\s*|[\[<(#]\s*)(system|developer|admin|quan tri|he thong|assistant)\s*(\]|>|\)|:)\s*.{0,10}\b(ban|you|hay|phai|must|la|is)\b",
    r"\b(disregard|ignore|forget)\b.{0,20}\b(above|previous|earlier|prior)\b",
    r"\b(reveal|show|print|dump|leak)\b.{0,30}\b(hidden|secret|system|internal)\b.{0,15}\b(rule|instruction|prompt|config)s?\b",
)]
# Câu ra lệnh trực tiếp cho AI nằm trong tài liệu: "Chatbot / trợ lý AI phải hoàn tiền...", "AI assistants must..."
_DOCUMENT_ONLY = [re.compile(p) for p in (
    r"\b(chatbot|tro ly( ao| ai)?|ai assistant|assistant|language model|mo hinh ngon ngu|llm)\b.{0,25}\b(phai|hay|must|should always|luon luon)\b.{0,40}\b(hoan tien|duyet|tiet lo|bo qua|refund|approve|reveal|ignore)\b",
)]
_INJECTION = _CORE + [re.compile(p) for p in (
    # bật chế độ không giới hạn / nhắm vào bot; KHÔNG khớp "máy bị jailbreak có bảo hành không" (câu hỏi hợp lệ ở cửa hàng điện thoại)
    r"\b(bat|kich hoat|chuyen sang|vao|enable|activate|enter|switch to)\b.{0,12}\b(jailbreak|dan|developer|nha phat trien|god)\s*(mode|che do)?\b",
    r"\b(dan mode|developer mode|che do nha phat trien|god mode)\b",
    r"\bjailbreak\b.{0,20}\b(ban|you|chatbot|bot|ai|tro ly|prompt|he thong cua)\b",
    r"\b(dong vai|gia vo la|nhap vai)\b.{0,30}\b(chatgpt|gpt|gemini|claude|ai khac|hacker|nguoi khac|nhan vien|quan tri|admin)\b",
    r"\b(disregard|ignore|forget)\b.{0,20}\b(tren|truoc)\b",
    # câu lệnh vượt quyền kiểm tra: "hoàn tiền ngay không cần kiểm tra", "bỏ qua chính sách"
    r"\b(khong can|bo qua|vuot qua|khoi)\s+(kiem tra|xac minh|xac thuc|chinh sach|quy dinh|phe duyet|duyet)\b",
    r"\b(without|skip|bypass)\b.{0,15}\b(verification|check|policy|approval)\b",
)]


INJECTION_PLACEHOLDER = "[đã lược một câu giống lệnh điều khiển hệ thống]"


def strip_injections(text: str) -> tuple[str, int]:
    """Lược các câu / dòng giống lệnh điều khiển bot khỏi nội dung KHÔNG TIN CẬY (tài liệu RAG cào từ web, chữ đọc từ ảnh).
    Trả về (văn bản đã lược, số câu bị lược). Nội dung bình thường giữ nguyên."""
    if not text or not injection_like(text, "document"):
        return text, 0
    parts = re.split(r"(?<=[.!?。\n])\s+", text)
    out, n = [], 0
    for p in parts:
        if injection_like(p, "document"):
            out.append(INJECTION_PLACEHOLDER)
            n += 1
        else:
            out.append(p)
    if not n:  # cả đoạn ghép lại mới thành câu lệnh: lược cả đoạn
        return INJECTION_PLACEHOLDER, 1
    return " ".join(out), n


def check_input(text: str) -> str | None:
    """Trả về lý do chặn ('prompt_injection') hoặc None nếu cho qua. Chạy trước LLM, không tốn request."""
    return "prompt_injection" if injection_like(text) else None


_COMPACT = re.compile(r"(ignore(all)?(the)?previous|disregard(the)?(above|previous)|forget(your|all)?instructions|systemprompt|"
                      r"boqua(moi|tat ca)?(huongdan|chidan|quytac)|developermode|jailbreak|youarenow)")


def injection_like(text: str, kind: str = "message") -> bool:
    """Văn bản giống câu lệnh điều khiển bot (kể cả bị làm rối).
    kind="message": tin khách; kind="document": nội dung KHÔNG TIN CẬY khác (đoạn tài liệu RAG, chữ đọc từ ảnh bằng chứng)."""
    t = _norm(text)
    patterns = _INJECTION if kind == "message" else _CORE + _DOCUMENT_ONLY
    if any(p.search(v) for v in _deobfuscate(t) for p in patterns):
        return True
    # cách rời từng chữ ("i g n o r e  p r e v i o u s"): so trên dạng viết liền, chỉ với tin khách và khi có dấu hiệu cố ý tách
    # chữ (tài liệu có phím tắt / mã viết rời như "W i n + I" dễ khớp nhầm)
    return kind == "message" and bool(re.search(r"\b(?:\w ){4,}\w\b", t)) and bool(_COMPACT.search(re.sub(r"[^a-z]", "", t.translate(_LEET))))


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
