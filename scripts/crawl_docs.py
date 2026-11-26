"""Cào tài liệu công khai trên mạng làm tri thức cho RAG Agent và Tech Agent.

Chạy:  python scripts/crawl_docs.py            (cào tất cả nguồn trong SOURCES)
       python scripts/crawl_docs.py --only luat-bvqlntd-2023
Sau đó: python scripts/build_index.py           (chunking + embedding + lưu pgvector)

- Kết quả: data/docs/web/<id>.md, đầu file ghi nguồn, ngày cào, loại tài liệu.
- Tôn trọng robots.txt; mỗi trang chỉ tải 1 lần, nghỉ giữa các request.
- Chỉ lấy phần nội dung chính (bỏ menu, footer, script), chuyển sang Markdown: h1 -> #, h2/h3 -> ## (mỗi mục ## thành 1 chunk).
  Văn bản luật: dòng "Điều N." và "Chương ..." thành tiêu đề ## để mỗi điều luật là một chunk.
- Nội dung thuộc về trang nguồn; chỉ dùng nội bộ để trả lời khách, câu trả lời có ghi nguồn.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.robotparser
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup, NavigableString, Tag

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "docs" / "web"
USER_AGENT = "Mozilla/5.0 (compatible; SupportKnowledgeCrawler/1.0)"
MAX_CHARS = 80_000  # chặn trang quá dài làm phình index


@dataclass
class Source:
    id: str
    url: str
    doc_type: str          # policy (chính sách / quyền lợi khách) | troubleshooting (hướng dẫn xử lý lỗi)
    title: str             # tiêu đề hiển thị khi trích nguồn
    selector: str | None = None  # CSS selector vùng nội dung chính (None = tự đoán)
    max_chars: int = MAX_CHARS


# Chỉ chọn trang cho phép cào (robots.txt) và trả HTML có sẵn nội dung. Trang bắt bật JavaScript/chống bot thì bỏ, không vượt.
SOURCES = [
    Source("apple-toi-da-hoa-pin", "https://www.apple.com/vn/batteries/maximizing-performance/", "troubleshooting",
           "Apple - Tối đa hóa thời lượng và tuổi thọ của pin"),
    Source("microsoft-meo-tiet-kiem-pin-windows",
           "https://support.microsoft.com/vi-vn/windows/experience/power-battery/battery-saving-tips-for-windows",
           "troubleshooting", "Microsoft - Mẹo tiết kiệm pin cho Windows 11/10"),
    Source("samsung-chinh-sach-bao-hanh", "https://www.samsung.com/vn/support/warranty/", "policy",
           "Samsung Việt Nam - Chính sách bảo hành"),
    Source("luat-bvqlntd-2023",
           "https://caselaw.vn/van-ban-phap-luat/411464-luat-bao-ve-quyen-loi-nguoi-tieu-dung-so-19-2023-qh15-ngay-20-06-2023-cua-quoc-hoi",
           "policy", "Luật Bảo vệ quyền lợi người tiêu dùng 2023 (19/2023/QH15)", max_chars=260_000),
    Source("moit-quy-dinh-moi-luat-bvqlntd",
           "https://moit.gov.vn/tin-tuc/bao-chi-voi-nguoi-dan/mot-so-quy-dinh-moi-tai-luat-bao-ve-quyen-loi-nguoi-tieu-dung-nam-2023.html",
           "policy", "Bộ Công Thương - Một số quy định mới tại Luật Bảo vệ quyền lợi người tiêu dùng 2023"),
]

DROP_TAGS = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "iframe", "svg", "button", "select"]
DROP_HINTS = re.compile(r"(menu|breadcrumb|footer|header|sidebar|share|social|cookie|banner|related|comment|navbar|popup|modal|advert|login)",
                        re.I)
LEGAL_HEADING = re.compile(r"^(Điều\s+\d+[a-z]?\.|Chương\s+[IVXLC\d]+|CHƯƠNG\s+[IVXLC\d]+|Mục\s+\d+\.)")


def allowed_by_robots(url: str, http: httpx.Client) -> bool:
    parts = urlparse(url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = http.get(f"{parts.scheme}://{parts.netloc}/robots.txt", timeout=15)
        if r.status_code >= 400:
            return True  # không có robots.txt: được phép
        rp.parse(r.text.splitlines())
    except httpx.HTTPError:
        return True
    return rp.can_fetch(USER_AGENT, url)


def _clean_text(s: str) -> str:
    # Gộp mọi khoảng trắng kể cả xuống dòng: văn bản luật hay ngắt dòng giữa câu
    return re.sub(r"\s+", " ", s).strip()


NUMBERED_HEADING = re.compile(r"^\d{1,2}\.\s+\S.{2,110}$")  # "1. Về kết cấu, bố cục"


def _is_heading(t: str, legal: bool) -> bool:
    if not legal:
        return False
    if LEGAL_HEADING.match(t) and len(t) < 250:
        return True
    return bool(NUMBERED_HEADING.match(t)) and not t.endswith((".", ";", ",", ":"))


def main_container(soup: BeautifulSoup, selector: str | None) -> Tag:
    if selector and (el := soup.select_one(selector)):
        return el
    for tag in DROP_TAGS:
        for el in soup.find_all(tag):
            el.decompose()
    for el in soup.find_all(True):
        if el.attrs is None:
            continue
        hint = " ".join(el.get("class", [])) + " " + (el.get("id") or "")
        if hint.strip() and DROP_HINTS.search(hint) and el.name not in ("body", "html", "main", "article"):
            el.decompose()
    for cand in (soup.find("main"), soup.find("article")):
        if cand and len(cand.get_text(strip=True)) > 400:
            return cand
    # Không có <main>/<article>: chọn khối có nhiều chữ trong thẻ <p>/<li> nhất
    best, best_len = soup.body or soup, 0
    for el in soup.find_all(["div", "section"]):
        n = sum(len(p.get_text(strip=True)) for p in el.find_all(["p", "li"], recursive=True))
        if n > best_len * 1.15 or (n >= best_len and el in best.descendants if isinstance(best, Tag) else False):
            best, best_len = el, n
    return best


def to_markdown(root: Tag, legal: bool) -> list[str]:
    lines: list[str] = []

    def emit(line: str):
        line = line.rstrip()
        if line and (not lines or lines[-1] != line):
            lines.append(line)

    def walk(node):
        for child in node.children:
            if isinstance(child, NavigableString):
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name in ("h1",):
                emit(f"# {_clean_text(child.get_text(' '))}")
            elif name in ("h2", "h3"):
                emit(f"## {_clean_text(child.get_text(' '))}")
            elif name in ("h4", "h5", "h6"):
                emit(f"**{_clean_text(child.get_text(' '))}**")
            elif name == "li":
                t = _clean_text(child.get_text(" "))
                if t:
                    emit(f"- {t}")
            elif name in ("p", "td", "blockquote"):
                t = _clean_text(child.get_text(" "))
                if not t:
                    continue
                emit(f"## {t}" if _is_heading(t, legal) else t)
            elif name in ("ul", "ol", "div", "section", "article", "main", "table", "tbody", "tr", "span", "font", "strong", "b", "em"):
                if name in ("span", "font", "strong", "b", "em") and child.find(["p", "li", "div"]) is None:
                    t = _clean_text(child.get_text(" "))
                    if t and child.parent and child.parent.name in ("div", "section", "td"):
                        if _is_heading(t, legal):
                            emit(f"## {t}")
                        elif len(t) > 40:
                            emit(t)
                    continue
                walk(child)
    walk(root)
    return lines


def crawl(src: Source, http: httpx.Client) -> Path | None:
    if not allowed_by_robots(src.url, http):
        print(f"[bỏ qua] {src.id}: robots.txt không cho phép")
        return None
    r = http.get(src.url, timeout=30, follow_redirects=True)
    if r.status_code != 200:
        print(f"[lỗi] {src.id}: HTTP {r.status_code}")
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    root = main_container(soup, src.selector)
    legal = src.doc_type == "policy"  # chính sách/luật: nhận diện "Điều N.", "Chương", "1. Tiêu đề"
    lines = to_markdown(root, legal)
    lines = [l for l in lines if not l.startswith("# ")]  # tiêu đề h1 do mình đặt
    # Bỏ mục rỗng (tiêu đề không có nội dung, thường là menu/footer còn sót): "## A" ngay sau là "## B" hoặc hết file
    lines = [l for i, l in enumerate(lines)
             if not (l.startswith("## ") and (i + 1 == len(lines) or lines[i + 1].startswith("## ")))]
    body = "\n".join(lines)
    if len(body) < 500:
        print(f"[lỗi] {src.id}: chỉ lấy được {len(body)} ký tự (trang có thể render bằng JavaScript)")
        return None
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS].rsplit("\n", 1)[0]
    if not re.search(r"^## ", body, re.M):
        body = "## Nội dung\n" + body  # bảo đảm có ít nhất một mục để chunking
    header = (f"<!-- source: {src.url}\n     crawled: {date.today().isoformat()}\n     doc_type: {src.doc_type}\n"
              f"     Nội dung thuộc về trang nguồn; dùng nội bộ cho chatbot, trả lời có ghi nguồn. -->\n")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{src.id}.md"
    out.write_text(f"{header}# {src.title}\n\nNguồn: {src.url}\n\n{body}\n", encoding="utf-8")
    sections = len(re.findall(r"^## ", body, re.M))
    print(f"[ok] {src.id}: {len(body):,} ký tự, {sections} mục -> {out.relative_to(ROOT)}")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="chỉ cào nguồn có id này")
    args = ap.parse_args()
    ok = 0
    with httpx.Client(headers={"User-Agent": USER_AGENT, "Accept-Language": "vi-VN,vi;q=0.9"}) as http:
        for src in SOURCES:
            if args.only and src.id != args.only:
                continue
            try:
                ok += crawl(src, http) is not None
            except httpx.HTTPError as e:
                print(f"[lỗi] {src.id}: {type(e).__name__}")
            time.sleep(1.5)  # lịch sự với máy chủ nguồn
    print(f"Xong: {ok} tài liệu")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
