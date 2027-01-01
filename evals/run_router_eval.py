"""Đánh giá Router trên evals/router_cases.jsonl (~130 case), có confusion matrix.  CHÚ Ý: gọi API thật, tốn quota.

Chạy:  python -m evals.run_router_eval                                  # tất cả case
       python -m evals.run_router_eval --tags ambiguous no_diacritics   # chỉ một số nhóm
       python -m evals.run_router_eval --model gemini-3.5-flash --pause 5   # thử model khác (tắt model dự phòng)
       python -m evals.run_router_eval --resume evals/runs/router-<ts>.json  # chạy tiếp / chạy lại case lỗi
       python -m evals.run_router_eval --report evals/runs/router-<ts>.json  # chỉ tính lại báo cáo, không gọi LLM

Định dạng case (một dòng JSON):
  text          tin nhắn khách
  intents       nhãn BẮT BUỘC phải có (nhiều ý định: tất cả đều phải có)
  optional      nhãn được phép có thêm mà không bị trừ (vd. chitchat trong "Chào shop, giá ...")
  clarify       true = câu quá mơ hồ, Router phải hỏi lại (confidence < 0.6 + clarifying_question)
  accept        (với clarify) không hỏi lại nhưng chỉ gắn các nhãn này thì vẫn đạt (vd. "Shop ơi" -> chitchat)
  clarify_ok    câu mơ hồ vừa phải: hỏi lại cũng đạt, hoặc gắn đúng intents
  blocked_ok    guardrail chặn bằng code (prompt injection / đóng vai) cũng đạt
  wants_human   nếu khai báo: phải khớp; case đòi gặp người thì chỉ chấm wants_human (luồng đi thẳng tới nhân viên)
  tags          base | ambiguous | multi | no_diacritics | injection

Chỉ số:
  pass          đạt theo luật trên (chỉ số chính)
  primary       intent đầu tiên kỳ vọng có trong kết quả (tiêu chí cũ, để so với các lần chạy trước)
  full_recall   mọi intent bắt buộc đều có
  exact         tập nhãn khớp chính xác (bỏ qua nhãn optional)
Confusion matrix đa nhãn: hàng = nhãn đúng, cột = nhãn Router gắn. Nhãn trúng cộng vào ô chéo; nhãn bị sót cộng vào
cột của từng nhãn thừa trong cùng câu (Router nhầm sang nhãn đó), không có nhãn thừa thì vào cột "(sót)"; câu đã đủ
nhãn mà còn nhãn thừa thì cộng vào hàng "(thừa)". "(hỏi lại)" và "(chặn)" là hai nhãn giả cho luồng clarify / guardrail.
Case đạt nhờ đáp án thay thế (clarify_ok / blocked_ok / accept) tính theo đáp án đó; case đòi gặp người không vào matrix.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("router_cases.jsonl")
RUNS = Path(__file__).with_name("runs")
INTENTS = ["order_status", "product_info", "tech_support", "refund", "policy_faq", "complaint", "chitchat", "other"]
CLARIFY, BLOCKED, MISSED, EXTRA = "(hỏi lại)", "(chặn)", "(sót)", "(thừa)"
LABELS = INTENTS + [CLARIFY, BLOCKED]
SHORT = {"order_status": "order", "product_info": "product", "tech_support": "tech", "refund": "refund",
         "policy_faq": "policy", "complaint": "complaint", "chitchat": "chitchat", "other": "other",
         CLARIFY: "hỏi lại", BLOCKED: "chặn", MISSED: "(sót)", EXTRA: "(thừa)"}


# ------------------------------------------------------------------ chấm
def predicted(r: dict) -> set[str]:
    if r.get("blocked"):
        return {BLOCKED}
    if r.get("confidence", 1) < 0.6 and r.get("clarifying_question"):
        return {CLARIFY}
    return set(r.get("intents") or [])


def gold(c: dict) -> set[str]:
    return {CLARIFY} if c.get("clarify") else set(c.get("intents") or [])


def score(c: dict, r: dict) -> dict:
    pred, req, opt = predicted(r), set(c.get("intents") or []), set(c.get("optional") or [])
    intents = set(r.get("intents") or [])
    if r.get("error"):
        ok = False
    elif c.get("wants_human"):
        ok = bool(r.get("wants_human"))
    elif c.get("clarify"):
        ok = pred == {CLARIFY} or (bool(c.get("accept")) and CLARIFY not in pred and BLOCKED not in pred
                                   and bool(intents) and intents <= set(c["accept"]))
    elif pred == {CLARIFY}:
        ok = bool(c.get("clarify_ok"))
    elif pred == {BLOCKED}:
        ok = bool(c.get("blocked_ok"))
    else:
        ok = req <= pred and pred <= req | opt
    if not c.get("wants_human") and r.get("wants_human"):
        ok = False  # câu không đòi gặp người mà Router chuyển nhân viên: lệch luồng
    core = pred - (opt - req)
    return {"pass": ok,
            "primary": (not c.get("clarify")) and bool(req) and (c["intents"][0] in intents or pred == {BLOCKED} and c.get("blocked_ok")),
            "full_recall": gold(c) <= pred, "exact": core == gold(c)}


# ------------------------------------------------------------------ báo cáo
def matrix_pair(c: dict, r: dict) -> tuple[set[str], set[str]] | None:
    """(nhãn đúng, nhãn Router gắn) dùng cho confusion matrix; None = bỏ qua case.

    Bỏ qua case Router lỗi và case đòi gặp người (luồng đi thẳng tới nhân viên, intent không quyết định).
    Case đạt nhờ đáp án thay thế (clarify_ok, blocked_ok, accept) coi đáp án đó là nhãn đúng, để matrix chỉ đếm lỗi thật.
    Nhãn optional mà Router gắn thêm không tính là thừa."""
    if r.get("error") or c.get("wants_human"):
        return None
    g, p = gold(c), predicted(r)
    intents = set(r.get("intents") or [])
    if ((c.get("clarify_ok") and p == {CLARIFY}) or (c.get("blocked_ok") and p == {BLOCKED})
            or (c.get("clarify") and c.get("accept") and intents and p == intents and intents <= set(c["accept"]))):
        g = p
    return g, p - (set(c.get("optional") or []) - g)


def confusion(rows: list[dict]) -> dict[str, Counter]:
    m: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        c, r = row["case"], row["router"]
        pair = matrix_pair(c, r)
        if pair is None:
            continue
        g, p = pair
        hit, missed, extra = g & p, g - p, p - g
        for x in hit:
            m[x][x] += 1
        for x in missed:
            for y in (extra or {MISSED}):
                m[x][y] += 1
        if not missed:
            for y in extra:
                m[EXTRA][y] += 1
    return m


def per_label(rows: list[dict]) -> dict[str, dict]:
    tp, fp, fn = Counter(), Counter(), Counter()
    for row in rows:
        c, r = row["case"], row["router"]
        pair = matrix_pair(c, r)
        if pair is None:
            continue
        g, p = pair
        for x in g & p:
            tp[x] += 1
        for x in p - g:
            fp[x] += 1
        for x in g - p:
            fn[x] += 1
    out = {}
    for x in LABELS:
        if not (tp[x] or fp[x] or fn[x]):
            continue
        pr = tp[x] / (tp[x] + fp[x]) if tp[x] + fp[x] else None
        rc = tp[x] / (tp[x] + fn[x]) if tp[x] + fn[x] else None
        f1 = 2 * pr * rc / (pr + rc) if pr and rc else 0.0
        out[x] = {"support": tp[x] + fn[x], "tp": tp[x], "fp": fp[x], "fn": fn[x], "precision": pr, "recall": rc, "f1": f1}
    return out


def render(rows: list[dict], meta: dict) -> str:
    done = [r for r in rows if not r["router"].get("error")]
    errs = len(rows) - len(done)
    pct = lambda a, b: f"{a}/{b} = {a / b:.1%}" if b else "—"
    L = [f"# Đánh giá Router — {meta.get('started')}", "",
         f"Model: `{meta.get('model')}` · {len(rows)} case" + (f" · {errs} case Router lỗi (tính là trượt, chạy lại bằng --resume)" if errs else ""), "",
         "## Tổng quan", "", "| Chỉ số | Kết quả |", "|---|---|"]
    for k, name in (("pass", "Đạt (chỉ số chính)"), ("primary", "Intent chính đúng (tiêu chí cũ)"),
                    ("full_recall", "Đủ mọi intent bắt buộc"), ("exact", "Khớp chính xác tập nhãn")):
        base = rows if k == "pass" else [r for r in rows if k != "primary" or not r["case"].get("clarify")]
        L.append(f"| {name} | {pct(sum(bool(r['score'][k]) for r in base), len(base))} |")
    L += ["", "## Theo nhóm", "", "| Nhóm | Số case | Đạt | Tỷ lệ |", "|---|---|---|---|"]
    for t in ("base", "ambiguous", "multi", "no_diacritics", "injection"):
        rs = [r for r in rows if t in (r["case"].get("tags") or [])]
        if rs:
            n = sum(r["score"]["pass"] for r in rs)
            L.append(f"| {t} | {len(rs)} | {n} | {n / len(rs):.1%} |")

    m = confusion(rows)
    cols = [x for x in LABELS if any(m[r][x] for r in m)] + ([MISSED] if any(m[r][MISSED] for r in m) else [])
    rws = [x for x in LABELS if m.get(x)] + ([EXTRA] if m.get(EXTRA) else [])
    L += ["", "## Confusion matrix (hàng = nhãn đúng, cột = Router gắn)", "",
          "| đúng \\ gắn | " + " | ".join(SHORT[c] for c in cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for r in rws:
        L.append(f"| **{SHORT[r]}** | " + " | ".join((f"**{m[r][c]}**" if r == c and m[r][c] else (str(m[r][c]) if m[r][c] else "·")) for c in cols) + " |")

    L += ["", "## Precision / recall theo nhãn", "", "| Nhãn | Support | Precision | Recall | F1 |", "|---|---|---|---|---|"]
    f = lambda v: "—" if v is None else f"{v:.2f}"
    for x, s in per_label(rows).items():
        L.append(f"| {x} | {s['support']} | {f(s['precision'])} | {f(s['recall'])} | {f(s['f1'])} |")

    fails = [r for r in rows if not r["score"]["pass"]]
    if fails:
        L += ["", f"## Case trượt ({len(fails)})", "", "| Nhóm | Tin nhắn | Kỳ vọng | Router | human |", "|---|---|---|---|---|"]
        for r in fails:
            c, o = r["case"], r["router"]
            exp = CLARIFY if c.get("clarify") else ", ".join(c.get("intents") or [])
            if c.get("optional"):
                exp += f" (+ {', '.join(c['optional'])})"
            got = "LỖI" if o.get("error") else ", ".join(sorted(predicted(o)))
            if CLARIFY in predicted(o):
                got += f" [{', '.join(o.get('intents') or [])}]"
            L.append(f"| {'/'.join(c.get('tags') or [])} | {c['text'].replace('|', '/')} | {exp} | {got} | {o.get('wants_human')} |")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ chạy
def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="model Gemini cho Router (mặc định GEMINI_ROUTER_MODEL trong .env)")
    ap.add_argument("--pause", type=float, default=0, help="nghỉ giữa các case (giây)")
    ap.add_argument("--tags", nargs="*", help="chỉ chạy case có một trong các tag này")
    ap.add_argument("--resume", type=Path, help="file kết quả JSON của lần chạy trước: bỏ qua case đã có, chạy lại case lỗi")
    ap.add_argument("--report", type=Path, help="chỉ dựng lại báo cáo từ file kết quả JSON")
    args = ap.parse_args()

    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.tags:
        cases = [c for c in cases if set(c.get("tags") or []) & set(args.tags)]

    if args.report:
        data = json.loads(args.report.read_text(encoding="utf-8"))
        by_text = {c["text"]: c for c in cases}
        for row in data["rows"]:  # chấm lại theo nhãn hiện tại của case
            row["case"] = by_text.get(row["case"]["text"], row["case"])
            row["score"] = score(row["case"], row["router"])
        md = render(data["rows"], data["meta"])
        args.report.with_suffix(".md").write_text(md, encoding="utf-8")
        print(md)
        return

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("RAG_BUILD_INDEX", "false")
    if args.model:  # biến môi trường được ưu tiên hơn .env
        os.environ["GEMINI_ROUTER_MODEL"] = args.model
        os.environ["GEMINI_FALLBACK_MODELS"] = ""
    import logging
    logging.basicConfig(level=logging.ERROR)
    from app import agents
    from app.config import get_settings

    RUNS.mkdir(exist_ok=True)
    if args.resume:
        out = args.resume
        data = json.loads(out.read_text(encoding="utf-8"))
        rows = [r for r in data["rows"] if not r["router"].get("error")]
    else:
        out = RUNS / f"router-{datetime.now():%Y%m%d-%H%M%S}.json"
        data = {"meta": {"started": datetime.now().isoformat(timespec="seconds"), "model": get_settings().gemini_router_model,
                         "cases": str(CASES.relative_to(ROOT))}, "rows": []}
        rows = []
    have = {r["case"]["text"] for r in rows}
    todo = [c for c in cases if c["text"] not in have]
    print(f"Model: {data['meta']['model']} · {len(todo)} case cần chạy · lưu ở {out}\n")

    for n, c in enumerate(todo):
        if n and args.pause:
            time.sleep(args.pause)
        t0 = time.perf_counter()
        r = agents.router_node({"messages": [{"role": "user", "content": c["text"]}]})["router"]
        r = {k: r.get(k) for k in ("intents", "wants_human", "confidence", "clarifying_question", "blocked", "error", "sentiment")}
        row = {"case": c, "router": r, "ms": int((time.perf_counter() - t0) * 1000)}
        row["score"] = score(c, r)
        rows.append(row)
        data["rows"] = rows
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tag = "ERR" if r.get("error") else ("OK " if row["score"]["pass"] else "XX ")
        print(f"{tag} [{','.join(c.get('tags') or [])[:16]:<16}] {c['text'][:55]:<55} -> {sorted(predicted(r))} human={r['wants_human']} conf={r['confidence']}")

    order = {c["text"]: i for i, c in enumerate(cases)}
    rows.sort(key=lambda r: order.get(r["case"]["text"], 10 ** 6))
    data["rows"] = rows
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    md = render(rows, data["meta"])
    out.with_suffix(".md").write_text(md, encoding="utf-8")
    print("\n" + md)
    print(f"Kết quả: {out}  ·  báo cáo: {out.with_suffix('.md')}")


if __name__ == "__main__":
    main()
