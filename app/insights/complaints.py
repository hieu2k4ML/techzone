"""Tự động gom nhóm khiếu nại tương tự, tìm chủ đề mới và phát hiện vấn đề đang gia tăng.

Khác Root Cause (nhóm theo chiều có cấu trúc: sản phẩm, đơn vị vận chuyển, mã lỗi), ở đây nhóm theo NỘI DUNG khách viết,
nên bắt được cả vấn đề chưa có nhãn (ví dụ "sạc không vào", "app ngân hàng không nhận vân tay").

1. Văn bản khiếu nại: câu hỏi của lượt chat có intent complaint / refund / tech_support, mô tả vấn đề trong phiếu, lý do hoàn tiền,
   ca xử lý, bình luận 👎. Thêm tên sản phẩm của đơn liên quan để các khiếu nại cùng sản phẩm gần nhau hơn. Bỏ trùng.
2. Vector TF-IDF trên âm tiết + cặp âm tiết (từ ghép tiếng Việt), bỏ dấu để "sac khong vao" = "sạc không vào".
   Chạy hoàn toàn cục bộ: không tốn quota embedding và chạy được cả khi Gemini lỗi.
3. Gom cụm: gán lần lượt vào cụm gần nhất (cosine với tâm cụm >= THRESHOLD) hoặc mở cụm mới; gộp các cụm có tâm gần nhau;
   gán lại một lượt cho ổn định. Nhãn cụm = các cụm từ nặng nhất của tâm (giữ dấu theo cách khách hay viết).
4. Xu hướng: so số khiếu nại của cụm trong RECENT_DAYS ngày gần nhất với mức kỳ vọng từ BASELINE_DAYS ngày trước đó
   (z = (thực tế - kỳ vọng) / sqrt(kỳ vọng + 1)):
     new        chưa từng có trước kỳ gần nhất và có >= 2 khiếu nại
     rising     z >= 2 và >= 3 khiếu nại
     declining  giảm còn dưới một nửa mức kỳ vọng
     stable     còn lại
   Thêm "cụm từ bùng phát": từ khoá xuất hiện đột biến trong kỳ gần nhất, kể cả khi chưa đủ lớn để thành cụm.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import timedelta

from app.insights.snapshot import COMPLAINT_INTENTS, Snapshot, at

THRESHOLD = 0.3
MERGE_THRESHOLD = 0.45
RECENT_DAYS = 7
BASELINE_DAYS = 28
REASON_VI = {"defective": "máy lỗi nhà sản xuất", "wrong_item": "giao sai hàng", "damaged_in_shipping": "hàng hư hỏng khi vận chuyển",
             "change_of_mind": "đổi ý muốn trả hàng", "order_cancelled": "huỷ đơn"}
STOP = set("""a à ạ ah ai anh ba bao bên bởi các cái cần cho chị chiếc chứ có còn của cùng cũng đã đang đây để đến đi em gì
giúp hay hãy hơn họ khi là làm lúc mà mình một này nên nếu nhé nhưng những nó nữa ơi ở rằng rồi sao sẽ shop
tại thì thế tôi trong từ và vẫn vậy với vì xin ok oke dạ vâng ad bạn kia đó thôi luôn nha nhá ạh mà.""".split())


def strip_accents(s: str) -> str:
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


# so ở dạng bỏ dấu: khách gõ không dấu cũng được lọc ("cua" = "của"). "không", "vào", "lên", "bị"... giữ lại vì mang nghĩa
# trong khiếu nại ("sạc không vào", "không lên nguồn", "bị rơi").
STOP_PLAIN = {strip_accents(w) for w in STOP}
CODE = re.compile(r"^(dh|tk|rf|ar|cs|pa|kg|c)\d+$|^\d{6,}")  # mã đơn / phiếu / khách, số điện thoại: không phải nội dung khiếu nại


def tokenize(text: str) -> tuple[list[str], dict[str, str]]:
    """Âm tiết (bỏ dấu, bỏ từ dừng) + cặp âm tiết liền nhau. Trả kèm bảng dạng bỏ dấu -> dạng gốc để hiển thị nhãn."""
    words = re.findall(r"[0-9a-zA-ZÀ-ỹđĐ]+", (text or "").lower())
    words = [w for w in words if strip_accents(w) not in STOP_PLAIN and len(w) > 1 and not w.isdigit() and not CODE.match(w)]
    plain = [strip_accents(w) for w in words]
    surface = dict(zip(plain, words))
    toks = list(plain)
    for i in range(len(plain) - 1):
        bg = plain[i] + "_" + plain[i + 1]
        toks.append(bg)
        surface[bg] = words[i] + " " + words[i + 1]
    return toks, surface


def collect(snap: Snapshot, since) -> list[dict]:
    order_products: dict[str, list[str]] = {o["order_id"]: [it.get("name") or it.get("sku") for it in o.get("items") or []] for o in snap.orders}
    docs: list[dict] = []
    seen: set[tuple] = set()

    def add(source, rid, text, when, customer_id=None, user_id=None, order_id=None, intents=None):
        ts = at(when)
        text = (text or "").strip()
        if not ts or ts < since or len(text) < 6:
            return
        key = (user_id or customer_id or rid, strip_accents(text.lower())[:80])
        if key in seen:
            return
        seen.add(key)
        products = order_products.get(order_id or "", [])
        docs.append({"source": source, "id": rid, "text": text[:300], "at": ts, "customer_id": customer_id, "user_id": user_id,
                     "order_id": order_id, "intents": intents or [], "products": products,
                     "index_text": text + (" " + " ".join(products) if products else "")})

    for t in snap.turns:
        if set(t.get("intents") or []) & COMPLAINT_INTENTS and t.get("question"):
            add("chat", t["turn_id"], t["question"], t["created_at"], snap.turn_customer(t), t["user_id"], None, list(t.get("intents") or []))
    for t in snap.tickets:
        # phiếu chuyển nhân viên vì bot lỗi / khách chỉ hỏi thông tin không phải khiếu nại
        if t.get("type") not in ("exchange", "warranty", "tech_support") and not set((t.get("router") or {}).get("intents") or []) & COMPLAINT_INTENTS:
            continue
        ent = ((t.get("router") or {}).get("entities") or {})
        last_user = next((m["content"] for m in reversed(t.get("last_messages") or []) if m.get("role") == "user"), None)
        text = ent.get("issue_description") or t.get("issue") or t.get("description") or last_user
        add("ticket", t["ticket_id"], text, t.get("created_at"), t.get("customer_id"), t.get("channel_user_id"), t.get("order_id") or ent.get("order_id"),
            list((t.get("router") or {}).get("intents") or []))
    for r in snap.refunds:
        text = r.get("description") or r.get("note") or REASON_VI.get(r.get("reason") or "", r.get("reason") or "")
        add("refund", r["request_id"], f"Yêu cầu hoàn tiền: {text}", r.get("created_at"), r.get("customer_id"), None, r.get("order_id"), ["refund"])
    for c in snap.cases:
        if c.get("outcome") == "superseded":
            continue
        tags = c.get("tags") or {}
        text = c.get("summary") or c.get("issue") or REASON_VI.get(tags.get("reason") or "", "")
        if text:
            add("case", c["case_id"], f"{c.get('type')}: {text}", c.get("created_at"), c.get("customer_id"), c.get("user_id"), c.get("order_id"))
    turns = {t["turn_id"]: t for t in snap.turns}
    for f in snap.feedback.values():
        if f["rating"] == "down" and f.get("comment"):
            t = turns.get(f["turn_id"]) or {}
            add("feedback", f["turn_id"], f["comment"], f["created_at"], snap.turn_customer(t) if t else None, f.get("user_id"))
    return docs


def _vectors(docs: list[dict]) -> tuple[list[dict[str, float]], dict[str, str]]:
    toks, surfaces = [], defaultdict(Counter)
    for d in docs:
        t, surf = tokenize(d["index_text"])
        toks.append(Counter(t))
        for k, v in surf.items():
            surfaces[k][v] += 1
    df = Counter(k for c in toks for k in c)
    n = len(docs)
    vecs = []
    for c in toks:
        # IDF làm mượt (+1): từ chung của cả một cụm ("giao hàng trễ") vẫn giữ trọng số khi tập khiếu nại còn nhỏ
        v = {k: (1 + math.log(tf)) * (math.log((1 + n) / (1 + df[k])) + 1) for k, tf in c.items()}
        # cặp âm tiết mang nghĩa rõ hơn âm tiết đơn
        v = {k: w * (1.3 if "_" in k else 1.0) for k, w in v.items()}
        norm = math.sqrt(sum(w * w for w in v.values())) or 1.0
        vecs.append({k: w / norm for k, w in v.items()})
    return vecs, {k: c.most_common(1)[0][0] for k, c in surfaces.items()}


def _cos(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(k, 0.0) for k, w in a.items())


def _centroid(vecs: list[dict[str, float]]) -> dict[str, float]:
    c: dict[str, float] = defaultdict(float)
    for v in vecs:
        for k, w in v.items():
            c[k] += w
    norm = math.sqrt(sum(w * w for w in c.values())) or 1.0
    top = sorted(c.items(), key=lambda kv: -kv[1])[:60]  # giữ tâm gọn
    return {k: w / norm for k, w in top}


def cluster(vecs: list[dict[str, float]], threshold: float = THRESHOLD) -> list[list[int]]:
    groups: list[list[int]] = []
    cents: list[dict[str, float]] = []
    for i, v in enumerate(vecs):
        best, sim = -1, 0.0
        for gi, c in enumerate(cents):
            s = _cos(v, c)
            if s > sim:
                best, sim = gi, s
        if best >= 0 and sim >= threshold:
            groups[best].append(i)
            cents[best] = _centroid([vecs[j] for j in groups[best]])
        else:
            groups.append([i])
            cents.append(dict(v))
    # gộp cụm có tâm gần nhau. Cụm 1 khiếu nại (thường do thứ tự duyệt: khiếu nại đến trước khi cụm hình thành) dùng ngưỡng
    # gia nhập; hai cụm đã có nhiều thành viên cần gần nhau hơn (MERGE_THRESHOLD) mới gộp, tránh dồn mọi thứ vào một cụm.
    merged = True
    while merged and len(groups) > 1:
        merged = False
        best_pair, best_sim = None, 0.0
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                need = threshold if min(len(groups[a]), len(groups[b])) == 1 else MERGE_THRESHOLD
                s = _cos(cents[a], cents[b])
                if s >= need and s > best_sim:
                    best_pair, best_sim = (a, b), s
        if best_pair:
            a, b = best_pair
            groups[a] += groups.pop(b)
            cents.pop(b)
            cents[a] = _centroid([vecs[j] for j in groups[a]])
            merged = True
    # gán lại một lượt theo tâm cuối cùng (khiếu nại vào nhóm có tâm gần nhất)
    final: list[list[int]] = [[] for _ in groups]
    for i, v in enumerate(vecs):
        final[max(range(len(cents)), key=lambda g: _cos(v, cents[g]))].append(i)
    return [g for g in final if g]


def _label(cent: dict[str, float], surface: dict[str, str], k: int = 4) -> list[str]:
    terms, used = [], set()
    for key, _ in sorted(cent.items(), key=lambda kv: (-kv[1] * (1.4 if "_" in kv[0] else 1.0))):
        parts = set(key.split("_"))
        if parts <= used:
            continue
        terms.append(surface.get(key, key.replace("_", " ")))
        used |= parts
        if len(terms) >= k:
            break
    return terms


def _trend(recent: int, baseline: int) -> tuple[float, float, str]:
    expected = baseline * RECENT_DAYS / BASELINE_DAYS
    z = (recent - expected) / math.sqrt(expected + 1)
    if baseline == 0 and recent >= 2:
        status = "new"
    elif z >= 2 and recent >= 3:
        status = "rising"
    elif expected >= 2 and recent < expected * 0.5:
        status = "declining"
    else:
        status = "stable"
    return round(expected, 2), round(z, 2), status


def analyze(snap: Snapshot, days: int = 60, min_size: int = 2) -> dict:
    since = snap.now - timedelta(days=days)
    docs = collect(snap, since)
    docs.sort(key=lambda d: d["at"])
    if not docs:
        return {"days": days, "documents": 0, "clusters": [], "emerging_terms": [], "recent_days": RECENT_DAYS, "baseline_days": BASELINE_DAYS}
    vecs, surface = _vectors(docs)
    recent_from = snap.now - timedelta(days=RECENT_DAYS)
    base_from = recent_from - timedelta(days=BASELINE_DAYS)
    out = []
    for g in cluster(vecs):
        members = [docs[i] for i in g]
        cent = _centroid([vecs[i] for i in g])
        recent = sum(1 for d in members if d["at"] >= recent_from)
        baseline = sum(1 for d in members if base_from <= d["at"] < recent_from)
        expected, z, status = _trend(recent, baseline)
        if len(members) < min_size and status != "new":
            continue
        reps = sorted(g, key=lambda i: -_cos(vecs[i], cent))[:3]
        daily = Counter((d["at"].date() - since.date()).days for d in members)
        products = Counter(p for d in members for p in d["products"])
        intents = Counter(i for d in members for i in d["intents"] if i in COMPLAINT_INTENTS)
        out.append({
            "id": "CL-" + "-".join(_label(cent, surface, 2)).replace(" ", "_")[:40],
            "label": _label(cent, surface), "size": len(members),
            "customers": len({d["customer_id"] or d["user_id"] for d in members if d["customer_id"] or d["user_id"]}),
            "recent": recent, "baseline": baseline, "expected": expected, "z": z, "status": status,
            "first_seen": members[0]["at"].isoformat(timespec="minutes"), "last_seen": members[-1]["at"].isoformat(timespec="minutes"),
            "examples": [{"text": docs[i]["text"], "source": docs[i]["source"], "id": docs[i]["id"], "at": docs[i]["at"].isoformat(timespec="minutes")}
                         for i in reps],
            "products": [{"name": n, "count": c} for n, c in products.most_common(3)],
            "intents": dict(intents), "sources": dict(Counter(d["source"] for d in members)),
            "daily": [daily.get(i, 0) for i in range(days + 1)],
            "member_ids": [d["id"] for d in members][:50],
        })
    ids: Counter = Counter()
    for c in out:  # mã cụm theo nhãn (ổn định giữa các lần chạy), thêm hậu tố khi trùng
        ids[c["id"]] += 1
        if ids[c["id"]] > 1:
            c["id"] += f"-{ids[c['id']]}"
    rank = {"rising": 0, "new": 1, "stable": 2, "declining": 3}
    out.sort(key=lambda c: (rank[c["status"]], -c["z"], -c["size"]))
    return {"days": days, "documents": len(docs), "recent_days": RECENT_DAYS, "baseline_days": BASELINE_DAYS,
            "start": since.date().isoformat(),
            "status_count": dict(Counter(c["status"] for c in out)), "clusters": out,
            "emerging_terms": emerging_terms(docs, surface, recent_from, base_from)}


def emerging_terms(docs: list[dict], surface: dict[str, str], recent_from, base_from, top: int = 10) -> list[dict]:
    """Từ khoá bùng phát: số khiếu nại chứa từ trong kỳ gần nhất so với kỳ vọng từ kỳ nền."""
    rec, base = Counter(), Counter()
    for d in docs:
        toks = set(tokenize(d["index_text"])[0])
        if d["at"] >= recent_from:
            rec.update(toks)
        elif d["at"] >= base_from:
            base.update(toks)
    out = []
    for k, r in rec.items():
        if r < 2:
            continue
        expected, z, status = _trend(r, base.get(k, 0))
        if status in ("new", "rising"):
            out.append({"term": surface.get(k, k.replace("_", " ")), "recent": r, "baseline": base.get(k, 0), "z": z, "status": status,
                        "bigram": "_" in k})
    # ưu tiên cụm từ 2 âm tiết, bỏ âm tiết đơn đã nằm trong cụm từ được chọn
    out.sort(key=lambda t: (-t["z"], not t["bigram"], -t["recent"]))
    chosen, covered = [], set()
    for t in out:
        words = set(t["term"].split())
        if not t["bigram"] and words <= covered:
            continue
        chosen.append(t)
        covered |= words
        if len(chosen) >= top:
            break
    return chosen
