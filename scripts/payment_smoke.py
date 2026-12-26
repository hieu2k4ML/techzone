"""Kiểm thử khói với cổng thanh toán sandbox THẬT (không đụng DB): tạo giao dịch rồi truy vấn trạng thái.

    python scripts/payment_smoke.py momo            # dùng MOMO_* trong .env
    python scripts/payment_smoke.py vnpay           # dùng VNPAY_* trong .env (đăng ký: https://sandbox.vnpayment.vn/devreg/)
    python scripts/payment_smoke.py momo --wait 300 # in link thanh toán, chờ bạn trả bằng app test rồi hỏi lại tới khi có kết quả

Kiểm tra: chữ ký request tạo giao dịch được cổng chấp nhận, API truy vấn (MoMo query / VNPay querydr) trả lời và chữ ký phản
hồi VNPay đúng. Giao dịch mới tạo chưa trả tiền nên kết quả mong đợi là "pending" / "not_found".
"""
from __future__ import annotations

import argparse
import secrets
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("provider", choices=["vnpay", "momo"])
    ap.add_argument("--amount", type=int, default=10_000)
    ap.add_argument("--wait", type=int, default=0, help="số giây chờ bạn thanh toán thử rồi hỏi lại trạng thái")
    args = ap.parse_args()

    from app.config import get_settings
    from app.payments.gateways import VN_TZ, GatewayError
    from app.payments.service import gateway
    s = get_settings()
    g = gateway(args.provider)
    if g is None or g.sandbox:
        sys.exit(f"Chưa cấu hình {args.provider.upper()} trong .env (đang tắt hoặc dùng cổng thử nghiệm nội bộ)")
    now = datetime.now(timezone.utc)
    txn = {"txn_ref": f"SMOKE{now:%H%M%S}P{secrets.token_hex(3).upper()}", "amount": args.amount,
           "created_at": now.isoformat(timespec="seconds"), "gateway_created": now.astimezone(VN_TZ).strftime("%Y%m%d%H%M%S"),
           "expires_at": (now + timedelta(minutes=15)).isoformat(timespec="seconds")}
    base = s.public_api_url.rstrip("/")
    try:
        url = g.create(txn, return_url=f"{base}/payments/{args.provider}/return", ipn_url=f"{base}/payments/{args.provider}/ipn",
                       client_ip="127.0.0.1", order_info=f"Kiem thu {txn['txn_ref']}")
    except GatewayError as e:
        sys.exit(f"TẠO GIAO DỊCH THẤT BẠI: {e}")
    print(f"Tạo giao dịch OK: {txn['txn_ref']} ({args.amount:,}đ)\n  link: {url}")
    deadline = time.time() + args.wait
    while True:
        st = g.query(txn, request_id=f"Q{secrets.token_hex(8).upper()}")
        print(f"Truy vấn: {st.state} - {st.detail}" + (f" (mã {st.result.code}, số tiền {st.result.amount:,}đ)" if st.result else ""))
        if st.state in ("paid", "failed") or time.time() >= deadline:
            break
        time.sleep(10)
    ok = st.state in ("pending", "not_found", "paid", "failed")
    print("KẾT QUẢ:", "OK - cổng chấp nhận chữ ký tạo + truy vấn" if ok else "LỖI - xem chi tiết ở trên")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
