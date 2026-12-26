"""Nhập ảnh sản phẩm thật từ Wikimedia Commons theo data/product_images.json.

    python scripts/fetch_product_images.py            # nhập cho SKU chưa có ảnh
    python scripts/fetch_product_images.py --force    # nhập lại (thay ảnh Commons cũ, giữ ảnh tự tải lên)

- Chỉ nhận file có giấy phép mở (CC0, Public domain, CC BY, CC BY-SA). Lưu tác giả, giấy phép, link trang gốc vào
  products.image_credits để cửa hàng ghi công (CC BY / BY-SA bắt buộc).
- Tải bản thu nhỏ rộng 1200px do Commons tạo (không chỉnh sửa nội dung ảnh), lưu qua app/media.py như ảnh tải lên.
- Gọi API chậm (vài giây mỗi lần) theo quy định của Wikimedia. Dùng curl: Wikimedia chặn một số thư viện HTTP.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import media  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.data_store import get_store  # noqa: E402
from app.persistence import get_persistence  # noqa: E402

API = "https://commons.wikimedia.org/w/api.php"
UA = "TechZoneCatalogBot/0.1"
OPEN_LICENSES = re.compile(r"^(CC0|Public domain|CC BY(-SA)? [1-4]\.0)", re.I)
WIDTH = 1200


def curl(url: str) -> bytes:
    out = subprocess.run(["curl", "-sfL", "--max-time", "60", "-A", UA, url], capture_output=True)
    if out.returncode:
        raise RuntimeError(f"curl lỗi {out.returncode}: {url}")
    return out.stdout


def info(titles: list[str]) -> dict[str, dict]:
    params = {"action": "query", "format": "json", "titles": "|".join(titles), "prop": "imageinfo",
              "iiprop": "url|extmetadata|mime", "iiurlwidth": WIDTH,
              "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist"}
    for attempt in range(5):
        time.sleep(3 + attempt * 8)
        try:
            data = json.loads(curl(API + "?" + urllib.parse.urlencode(params)))
            break
        except (ValueError, RuntimeError):
            print("  Commons bận, thử lại...")
    else:
        raise RuntimeError("Không gọi được Commons API")
    norm = {n["to"]: n["from"] for n in (data["query"].get("normalized") or [])}
    out = {}
    for p in data["query"]["pages"].values():
        if "imageinfo" not in p:
            print(f"  KHÔNG CÓ FILE: {p.get('title')}")
            continue
        ii = p["imageinfo"][0]
        md = ii.get("extmetadata") or {}
        author = html.unescape(re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value", ""))).strip() or "Không rõ"
        out[norm.get(p["title"], p["title"])] = {
            "title": p["title"].removeprefix("File:"), "author": re.sub(r"\s+", " ", author)[:120],
            "license": md.get("LicenseShortName", {}).get("value", ""), "license_url": md.get("LicenseUrl", {}).get("value"),
            "source": ii["descriptionurl"], "download": ii.get("thumburl") or ii["url"],
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    manifest = json.loads((get_settings().data_dir / "product_images.json").read_text(encoding="utf-8"))
    repo = get_persistence().products
    for sku, titles in manifest.items():
        if sku.startswith("_"):
            continue
        p = repo.get(sku)
        if not p:
            print(f"{sku}: không có trong danh mục, bỏ qua")
            continue
        credits = p.get("image_credits") or {}
        own = [u for u in p.get("images") or [] if u not in credits]  # ảnh nhân viên tự tải lên: giữ nguyên
        if any(u in credits for u in p.get("images") or []) and not args.force:
            print(f"{sku}: đã có ảnh Commons, bỏ qua (--force để nhập lại)")
            continue
        print(f"{sku}: {len(titles)} ảnh")
        meta = info(titles)
        new_urls, new_credits = [], {}
        for t in titles:
            m = meta.get(t)
            if not m:
                continue
            if not OPEN_LICENSES.match(m["license"] or ""):
                print(f"  bỏ {t}: giấy phép '{m['license']}' không phải giấy phép mở")
                continue
            time.sleep(2)
            url = media.save(sku, curl(m.pop("download")))
            new_urls.append(url)
            new_credits[url] = m
            print(f"  + {m['title']} · {m['author']} · {m['license']}")
        for u in p.get("images") or []:  # xoá file ảnh Commons cũ khi nhập lại
            if u in credits:
                media.delete(sku, u)
        images = (new_urls + own)[: media.MAX_IMAGES]
        repo.update(sku, {"images": images, "image_credits": {u: c for u, c in new_credits.items() if u in images}}, by="commons-import")
    get_store().invalidate_products()
    print("Xong.")


if __name__ == "__main__":
    main()
