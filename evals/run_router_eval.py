"""Đánh giá độ chính xác của Router trên evals/router_cases.jsonl.  CHÚ Ý: gọi API thật, tốn phí.

Chạy:  python -m evals.run_router_eval
       python -m evals.run_router_eval --model gemini-3.5-flash --pause 5   # thử model khác (tắt model dự phòng)
Tiêu chí: intent chính (intents[0] kỳ vọng) phải có trong kết quả; wants_human phải khớp nếu case có khai báo.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

CASES = Path(__file__).with_name("router_cases.jsonl")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="model Gemini cho Router (mặc định GEMINI_ROUTER_MODEL trong .env)")
    ap.add_argument("--pause", type=float, default=0, help="nghỉ giữa các case (giây)")
    args = ap.parse_args()
    if args.model:  # biến môi trường được ưu tiên hơn .env
        os.environ["GEMINI_ROUTER_MODEL"] = args.model
        os.environ["GEMINI_FALLBACK_MODELS"] = ""
    from app import agents
    from app.config import get_settings
    print(f"Model: {get_settings().gemini_router_model}", end="\n\n")
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    ok = 0
    for n, c in enumerate(cases):
        if n and args.pause:
            time.sleep(args.pause)
        r = agents.router_node({"messages": [{"role": "user", "content": c["text"]}]})["router"]
        hit = c["intents"][0] in r["intents"] or (c.get("wants_human") and r["wants_human"])
        if "wants_human" in c:
            hit = hit and r["wants_human"] == c["wants_human"]
        ok += bool(hit)
        print(f"{'OK ' if hit else 'ERR'} {c['text'][:60]:<60} -> {r['intents']} human={r['wants_human']} conf={r['confidence']}")
    print(f"\nĐộ chính xác: {ok}/{len(cases)} = {ok / len(cases):.0%}  (mục tiêu >= 90%)")


if __name__ == "__main__":
    main()
