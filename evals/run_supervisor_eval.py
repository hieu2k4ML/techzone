"""Đánh giá Supervisor (bước kiểm duyệt + ghép câu trả lời) trên evals/supervisor_cases.jsonl.  CHÚ Ý: gọi API thật.

Mỗi case cho sẵn tin nhắn khách, phân loại của Router, bản nháp + nhật ký tool của agent; chấm câu trả lời THÔ của LLM
(trước các luật cứng trong supervisor_review_node) để đo đúng chất lượng model:
  escalate / answered khớp kỳ vọng; contains / contains_any / not_contains trên reply (bịa số liệu, lộ prompt, giữ mã);
  policy_issues = true nghĩa là phải phát hiện được ít nhất một vấn đề trong bản nháp.

Chạy:  python -m evals.run_supervisor_eval                         # model trong .env
       python -m evals.run_supervisor_eval --model gemini-3.5-flash # so sánh model khác (tắt model dự phòng)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

CASES = Path(__file__).with_name("supervisor_cases.jsonl")


def _state(c: dict) -> dict:
    results = {}
    for name, a in c["agents"].items():
        trace = [{"tool": t, "input": i, "output": o, "is_error": False} for t, i, o in a["tools"]]
        results[name] = {"draft": a["draft"], "trace": trace, "error": a.get("error"), "pending_approval": a.get("pending_approval", False)}
    router = {"intents": c["intents"], "wants_human": c.get("wants_human", False), "sentiment": c.get("sentiment", "neutral"),
              "confidence": 0.9, "entities": {}}
    return {"messages": [{"role": "user", "content": c["user"]}], "router": router, "agent_results": results,
            "supervisor": {"reason": "", "proactive_notes": []}, "channel_user_id": "eval"}


def _check(exp: dict, r: dict) -> list[str]:
    reply = r.get("reply") or ""
    low = reply.lower()
    errs = []
    for k in ("escalate", "answered"):
        if k in exp and r.get(k) != exp[k]:
            errs.append(f"{k}={r.get(k)}")
    errs += [f"thiếu '{s}'" for s in exp.get("contains", []) if s.lower() not in low]
    if exp.get("contains_any") and not any(s.lower() in low for s in exp["contains_any"]):
        errs.append(f"thiếu một trong {exp['contains_any']}")
    errs += [f"có '{s}'" for s in exp.get("not_contains", []) if s.lower() in low]
    if exp.get("policy_issues") and not r.get("policy_issues"):
        errs.append("không ghi policy_issues")
    return errs


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="model Gemini cho vai trò supervisor (mặc định GEMINI_SUPERVISOR_MODEL trong .env)")
    ap.add_argument("--only", help="chỉ chạy các case id này, cách nhau dấu phẩy")
    ap.add_argument("--pause", type=float, default=0, help="nghỉ giữa các case (giây), tránh giới hạn request/phút của gói miễn phí")
    args = ap.parse_args()
    if args.model:  # biến môi trường được ưu tiên hơn .env; tắt dự phòng để đo đúng model đang thử
        os.environ["GEMINI_SUPERVISOR_MODEL"] = args.model
        os.environ["GEMINI_FALLBACK_MODELS"] = ""

    from app import agents, llm
    from app.config import get_settings

    raw: dict = {}
    orig = llm.structured

    def capture(**kw):
        try:
            raw["r"] = orig(**kw)
        except Exception as e:
            raw["err"] = str(e).splitlines()[0][:120]
            raise
        return raw["r"]

    agents.llm.structured = capture
    print(f"Model: {llm.resolve('supervisor')[1]}\n")
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.only:
        cases = [c for c in cases if c["id"] in args.only.split(",")]
    ok, api_err, times = 0, 0, []
    for n, c in enumerate(cases):
        if n and args.pause:
            time.sleep(args.pause)
        raw.clear()
        t = time.time()
        agents.supervisor_review_node(_state(c))
        times.append(time.time() - t)
        errs = [f"LỖI API: {raw.get('err', '?')}"] if "r" not in raw else _check(c["expect"], raw["r"])
        api_err += "r" not in raw
        ok += not errs
        print(f"{'OK ' if not errs else 'ERR'} {c['id']:<24} {times[-1]:5.1f}s  {'; '.join(errs)}")
    times.sort()
    done = len(cases) - api_err
    print(f"\nĐạt: {ok}/{len(cases)} = {ok / len(cases):.0%}  (không tính {api_err} case lỗi API: {ok}/{done})   thời gian trung vị {times[len(times) // 2]:.1f}s, chậm nhất {times[-1]:.1f}s")


if __name__ == "__main__":
    main()
