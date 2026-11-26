"""Mở rộng tài liệu nội bộ (data/docs/source/*.md) thành sổ tay chi tiết khoảng 100 trang mỗi file, bằng Gemini.

Chạy:  python scripts/expand_docs.py                    (tất cả tài liệu, mỗi tài liệu 100 mục)
       python scripts/expand_docs.py --only bao-hanh --sections 40
Sau đó: python scripts/build_index.py

Nguyên tắc giữ đúng chính sách (tài liệu gốc là NGUỒN SỰ THẬT):
- File kết quả data/docs/<tên>.md = toàn văn tài liệu gốc (phần "Chính sách gốc") + các mục mở rộng.
- Mục mở rộng: FAQ, tình huống mẫu, quy trình cho nhân viên, lưu ý theo nhóm sản phẩm, câu trả lời mẫu, ngoại lệ...
  Chỉ diễn giải/áp dụng chính sách gốc; điều gì tài liệu gốc không nói thì ghi "liên hệ nhân viên/hotline để xác nhận".
- Kiểm tra bằng code: mục có con số (tiền, %, số ngày/giờ/tháng, số điện thoại...) KHÔNG có trong tài liệu gốc bị loại
  và viết lại (tối đa 2 lần), để bot không trả lời sai chính sách vì nội dung sinh tự động.
- Lưu dần vào data/docs/_gen/<tên>.json sau mỗi lô: dừng giữa chừng thì chạy lại sẽ tiếp tục, không viết lại phần đã có.
- Gói Gemini miễn phí có giới hạn request/phút: gặp 429 thì chờ rồi gửi lại.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import gemini_llm  # noqa: E402
from app.config import get_settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "docs" / "source"
OUT = ROOT / "data" / "docs"
CACHE = OUT / "_gen"
BATCH = 5
MIN_CHARS = 1800  # mục ngắn hơn bị viết lại
log = logging.getLogger("expand_docs")
_print_lock = threading.Lock()

OUTLINE_SCHEMA = {
    "type": "object",
    "properties": {"sections": {"type": "array", "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "angle": {"type": "string"}},
        "required": ["title", "angle"], "additionalProperties": False}}},
    "required": ["sections"], "additionalProperties": False,
}
SECTIONS_SCHEMA = {
    "type": "object",
    "properties": {"sections": {"type": "array", "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "content": {"type": "string"}},
        "required": ["title", "content"], "additionalProperties": False}}},
    "required": ["sections"], "additionalProperties": False,
}

SYSTEM = """Bạn là biên tập viên viết SỔ TAY NỘI BỘ cho bộ phận chăm sóc khách hàng của TechZone (bán lẻ điện thoại, laptop,
máy tính bảng, âm thanh, đồng hồ, phụ kiện chính hãng). Sổ tay dùng cho nhân viên và chatbot tra cứu để trả lời khách.

LUẬT BẮT BUỘC:
1. Tài liệu gốc được cung cấp là NGUỒN SỰ THẬT. Mọi con số (số tiền, %, số ngày/giờ/tháng, mức phí, hạng mức, số điện thoại,
   địa chỉ, giờ mở cửa) CHỈ được lấy đúng từ tài liệu gốc. TUYỆT ĐỐI không thêm con số, mức phí, thời hạn, điều kiện,
   địa chỉ, chương trình, đối tác hay chính sách mới không có trong tài liệu gốc.
2. Điều tài liệu gốc không quy định: viết rõ "trường hợp này cần nhân viên xác nhận" hoặc "khách liên hệ hotline", không tự đặt ra quy định.
3. Viết tiếng Việt, rõ ràng, thực tế: diễn giải, áp dụng vào tình huống cụ thể, ví dụ hội thoại, quy trình từng bước,
   lưu ý khi tư vấn, lỗi hay gặp, câu trả lời mẫu xưng "em" gọi khách "anh/chị".
4. Không dùng tiêu đề Markdown (#, ##, ###) trong nội dung; được dùng gạch đầu dòng "-", danh sách đánh số và **in đậm**.
5. Mỗi mục độc lập, đọc riêng vẫn hiểu (nhắc lại ngữ cảnh chính sách liên quan), không lặp nguyên văn mục khác."""


def call(schema: dict, prompt: str, max_tokens: int = 16000) -> dict:
    """Gọi Gemini có chờ khi hết quota phút (429) hoặc quá tải; lỗi khác báo ngay."""
    s = get_settings()
    for attempt in range(12):
        try:
            return gemini_llm.structured(model=s.gemini_model, system=SYSTEM, messages=[{"role": "user", "content": prompt}],
                                         schema=schema, thinking_level="low", max_tokens=max_tokens)
        except gemini_llm.GeminiError as e:
            msg = str(e)
            if any(code in msg for code in ("429", "503", "500", "không phản hồi", "JSON không hợp lệ")) and attempt < 11:
                wait = 20 + 10 * attempt
                m = re.search(r'retryDelay":\s*"(\d+)s', msg)
                if m:
                    wait = int(m.group(1)) + 2
                log.warning("Gemini tạm thời lỗi (%s...), chờ %ss", msg[:60], wait)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError("Gemini không phản hồi sau nhiều lần thử")


# ------------------------------------------------------------------ kiểm tra con số
NUM = re.compile(r"\d[\d.,]*")


def _norm(n: str) -> str:
    return n.replace(".", "").replace(",", "").lstrip("0") or "0"


def allowed_numbers(source: str) -> set[str]:
    nums = {_norm(n) for n in NUM.findall(source)}
    # 1.000.000đ viết tắt 1 triệu: chấp nhận cả dạng rút gọn của số tiền có trong gốc
    for n in list(nums):
        if len(n) >= 7 and n.endswith("000000"):
            nums.add(n[:-6])
        if len(n) >= 4 and n.endswith("000"):
            nums.add(n[:-3])
    return nums


def bad_numbers(text: str, allowed: set[str]) -> list[str]:
    """Số lớn hơn 10 không có trong tài liệu gốc (số thứ tự bước 1-10 được phép)."""
    out = []
    for raw in NUM.findall(text):
        n = _norm(raw.rstrip(".,"))
        if n.isdigit() and int(n) <= 10:
            continue
        if n not in allowed:
            out.append(raw)
    return out


# ------------------------------------------------------------------ sinh từng tài liệu
def say(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


def expand(doc: Path, n_sections: int) -> Path:
    source = doc.read_text(encoding="utf-8")
    title = re.search(r"^#\s+(.+)$", source, re.M).group(1).strip()
    allowed = allowed_numbers(source)
    cache_path = CACHE / f"{doc.stem}.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {"outline": [], "sections": {}}

    def save():
        CACHE.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")

    # Dàn ý: Gemini hay trả ít hơn số mục yêu cầu trong một lần, nên bổ sung từng đợt 25 mục (gửi kèm tiêu đề đã có để không trùng)
    stalls = 0
    while len(cache["outline"]) < n_sections and stalls < 4:
        have = [o["title"] for o in cache["outline"]]
        want = min(25, n_sections - len(have))
        existing = "\n".join(f"- {t}" for t in have) or "(chưa có)"
        out = call(OUTLINE_SCHEMA, f"""Tài liệu gốc:\n<goc>\n{source}\n</goc>\n
Sổ tay mở rộng tài liệu "{title}" đã có các mục:\n{existing}\n
Lập thêm ĐÚNG {want} mục MỚI, không trùng ý các mục trên. Trải đều các dạng:
- câu hỏi thường gặp của khách (mỗi mục 1 nhóm câu hỏi), tình huống thực tế và cách xử lý,
- quy trình từng bước cho nhân viên, cách giải thích chính sách cho khách khó tính,
- áp dụng cho từng nhóm sản phẩm (điện thoại, laptop, máy tính bảng, tai nghe/loa, đồng hồ, phụ kiện, phần mềm, thẻ quà tặng),
- ví dụ tính toán bằng đúng con số trong tài liệu gốc, trường hợp ngoại lệ/không áp dụng, câu trả lời mẫu, lỗi tư vấn hay gặp.
title: tiêu đề ngắn (dưới 90 ký tự), angle: 1 câu mô tả nội dung cần viết.""", max_tokens=8000)
        seen = {t.lower() for t in have}
        new = [s for s in out.get("sections", []) if s.get("title") and s["title"].lower() not in seen]
        stalls = stalls + 1 if not new else 0
        cache["outline"] = (cache["outline"] + new)[:n_sections]
        save()
    outline = cache["outline"]
    say(f"[{doc.stem}] dàn ý {len(outline)} mục, đã viết {len(cache['sections'])}")

    todo = [o for o in outline if o["title"] not in cache["sections"]]
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        for attempt in range(3):
            listing = "\n".join(f"- {o['title']}: {o['angle']}" for o in batch)
            out = call(SECTIONS_SCHEMA, f"""Tài liệu gốc (nguồn sự thật, chỉ dùng con số trong này):\n<goc>\n{source}\n</goc>\n
Viết nội dung cho {len(batch)} mục sau của sổ tay "{title}", giữ nguyên title.
Mỗi mục DÀI 2.800-3.500 ký tự, chia 5-9 đoạn ngắn (mỗi đoạn một ý, xuống dòng giữa các đoạn), có gạch đầu dòng
hoặc các bước đánh số khi phù hợp, có ví dụ hội thoại khách - nhân viên, nhiều chi tiết thực tế:\n{listing}""")
            rejected = []
            for sec in out.get("sections", []):
                t, content = sec.get("title", "").strip(), sec.get("content", "").strip()
                if t not in {o["title"] for o in batch} or len(content) < MIN_CHARS:
                    continue
                bad = bad_numbers(content, allowed)
                if bad:
                    rejected.append(f"{t} ({', '.join(bad[:4])})")
                    continue
                cache["sections"][t] = re.sub(r"^#+\s*", "", content, flags=re.M)  # bỏ tiêu đề lỡ sinh ra
            save()
            batch = [o for o in batch if o["title"] not in cache["sections"]]
            if rejected:
                say(f"[{doc.stem}] loại {len(rejected)} mục có số không có trong tài liệu gốc: {'; '.join(rejected)[:200]}")
            if not batch:
                break
        say(f"[{doc.stem}] {len(cache['sections'])}/{len(outline)} mục")

    # Ghép file: chính sách gốc + các mục mở rộng theo thứ tự dàn ý
    body = re.sub(r"^#\s+.+\n", "", source, count=1).strip()
    body = re.sub(r"^##\s+", "## Chính sách gốc - ", body, flags=re.M)
    parts = [f"# {title}\n",
             "<!-- Sổ tay nội bộ. Phần \"Chính sách gốc\" là nguồn sự thật (data/docs/source); các mục sau sinh bằng "
             "scripts/expand_docs.py và đã kiểm tra không chứa con số ngoài chính sách gốc. -->\n", body, ""]
    for o in outline:
        if o["title"] in cache["sections"]:
            parts += [f"## {o['title']}", cache["sections"][o["title"]], ""]
    out_path = OUT / doc.name
    out_path.write_text("\n".join(parts).rstrip() + "\n", encoding="utf-8")
    chars = out_path.stat().st_size
    say(f"[{doc.stem}] XONG: {len(cache['sections'])} mục, ~{len(out_path.read_text(encoding='utf-8')):,} ký tự (~{chars // 3000} trang)")
    return out_path


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--sections", type=int, default=100)
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    docs = sorted(SRC.glob("*.md"))
    if args.only:
        docs = [d for d in docs if d.stem == args.only]
    if not docs:
        print(f"Không có tài liệu gốc trong {SRC}")
        return 1
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for f in [pool.submit(expand, d, args.sections) for d in docs]:
            f.result()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
