"""Chat thử trên terminal:  python -m app.cli [--user web_cli] [--customer C00001]

--customer: chat như khách đã đăng nhập (mã khách trong bảng customers); không có thì là khách lạ, tra đơn phải xác thực SĐT.
"""
from __future__ import annotations

import argparse
import sys

from app.graph import chat


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default="web_cli")
    ap.add_argument("--customer", default=None, help="mã khách đã đăng ký, ví dụ C00001")
    ap.add_argument("--debug", action="store_true", help="in intent/agent đã chạy")
    args = ap.parse_args()
    print(f"Đang chat với vai trò user {args.user}. Gõ 'exit' để thoát.\n")
    while True:
        try:
            text = input("Bạn: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in {"exit", "quit"}:
            break
        if not text:
            continue
        r = chat(f"cus_{args.customer}" if args.customer else args.user, text, customer_id=args.customer)
        if args.debug:
            print(f"  [intents={r['intents']} agents={r['agents']} escalated={r['escalated']} ticket={r['ticket_id']}]")
        print(f"Bot: {r['reply']}\n")


if __name__ == "__main__":
    main()
