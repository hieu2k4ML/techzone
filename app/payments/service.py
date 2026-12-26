"""Thanh toán online cho đơn đặt trên web: tạo giao dịch, nhận kết quả (return / IPN), cập nhật đơn đúng một lần.

Luồng: khách đặt đơn chọn VNPay / MoMo -> đơn ở payment_status "awaiting_payment" (đã giữ hàng như đơn chuyển khoản)
-> start() tạo giao dịch + URL thanh toán -> khách trả tiền -> cổng gửi kết quả có chữ ký về return URL và IPN
-> handle() kiểm tra chữ ký, mã giao dịch, số tiền -> giao dịch "paid" -> đơn "paid".

An toàn:
- Không tin trình duyệt: chỉ kết quả có chữ ký hợp lệ của cổng mới đổi trạng thái; số tiền phải đúng số tiền của giao dịch.
- Mỗi giao dịch chỉ được ghi nhận một lần (repo.settle có điều kiện); đơn chỉ chuyển sang "paid" một lần (orders.update_if).
- Tiền về sau khi đơn đã huỷ: ghi nhận đã trả rồi tự yêu cầu hoàn tiền qua Action Gateway.
- Khách trả hai lần cho một đơn (hai giao dịch): giao dịch sau được ghi nhận và tạo phiếu cho nhân viên hoàn lại.
- Giờ của giao dịch là giờ thật (không theo TODAY_OVERRIDE) vì cổng thanh toán kiểm tra hạn link theo giờ thật.
"""
from __future__ import annotations

import ipaddress
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from app.config import get_settings
from app.data_store import get_store
from app.payments.gateways import VN_TZ, GatewayError, MoMo, Result, Sandbox, VNPay
from app.payments.repo import MemoryPaymentRepo, PostgresPaymentRepo, now_utc
from app.persistence import get_persistence

log = logging.getLogger(__name__)

PROVIDERS = {"vnpay": "VNPay", "momo": "Ví MoMo"}


class PaymentError(Exception):
    """Không tạo được thanh toán: thông điệp hiển thị được cho khách."""


@lru_cache
def get_repo():
    pool = get_persistence().pool
    return PostgresPaymentRepo(pool) if pool else MemoryPaymentRepo()


def gateway(name: str):
    """Cổng thật nếu đã cấu hình, cổng thử nghiệm nếu PAYMENT_SANDBOX=true, None nếu tắt."""
    s = get_settings()
    if name == "vnpay" and s.vnpay_tmn_code and s.vnpay_hash_secret:
        return VNPay(s.vnpay_tmn_code, s.vnpay_hash_secret, s.vnpay_pay_url, s.vnpay_api_url)
    if name == "momo" and s.momo_partner_code and s.momo_access_key and s.momo_secret_key:
        return MoMo(s.momo_partner_code, s.momo_access_key, s.momo_secret_key, s.momo_endpoint, s.momo_query_endpoint)
    if name in PROVIDERS and s.payment_sandbox:
        return Sandbox(name, s.frontend_url)
    return None


def methods() -> dict[str, dict]:
    """Phương thức online đang bật (giao diện thanh toán dùng để hiện / ẩn lựa chọn)."""
    out = {}
    for name, label in PROVIDERS.items():
        g = gateway(name)
        out[name] = {"label": label, "available": g is not None, "sandbox": bool(g and g.sandbox),
                     "min_amount": g.min_amount if g else 0, "max_amount": g.max_amount if g else 0}
    return out


def unusable(provider: str, total: int) -> str | None:
    """Lý do không dùng được cổng cho số tiền này (None = dùng được)."""
    g = gateway(provider)
    if g is None:
        return f"{PROVIDERS.get(provider, provider)} hiện chưa được bật, vui lòng chọn phương thức khác"
    if not g.min_amount <= total <= g.max_amount:
        return f"{PROVIDERS[provider]} chỉ nhận đơn từ {g.min_amount:,}đ đến {g.max_amount:,}đ".replace(",", ".")
    return None


def is_online(method: str | None) -> bool:
    return method in PROVIDERS


# ------------------------------------------------------------------ tạo giao dịch
def start(order: dict, provider: str, client_ip: str) -> dict:
    if order.get("status") == "cancelled":
        raise PaymentError("Đơn đã huỷ")
    if order.get("payment_status") != "awaiting_payment":
        raise PaymentError("Đơn này đã thanh toán" if order.get("payment_status") == "paid" else "Đơn này không cần thanh toán online")
    if why := unusable(provider, order["total"]):
        raise PaymentError(why)
    g, s, repo = gateway(provider), get_settings(), get_repo()
    txn = repo.create({"txn_ref": f"{order['order_id']}P{secrets.token_hex(4).upper()}", "order_id": order["order_id"],
                       "customer_id": order["customer_id"], "provider": provider, "amount": int(order["total"]),
                       "status": "pending", "sandbox": g.sandbox, "created_at": (created := now_utc()),
                       "gateway_created": created.astimezone(VN_TZ).strftime("%Y%m%d%H%M%S"),
                       "expires_at": created + timedelta(minutes=s.payment_timeout_minutes)})
    base = s.public_api_url.rstrip("/")
    try:
        url = g.create(txn, return_url=f"{base}/payments/{provider}/return", ipn_url=f"{base}/payments/{provider}/ipn",
                       client_ip=_ip(client_ip), order_info=f"Thanh toan don hang {order['order_id']} tai {s.store_name}")
    except GatewayError as e:
        log.warning("Không tạo được giao dịch %s %s: %s", provider, txn["txn_ref"], e)
        repo.settle(txn["txn_ref"], "failed", {"result_code": "create_failed", "message": str(e)})
        raise PaymentError(f"Chưa kết nối được {PROVIDERS[provider]}, anh/chị thử lại hoặc chọn phương thức khác") from None
    return {"txn_ref": txn["txn_ref"], "provider": provider, "payment_url": url, "expires_at": txn["expires_at"], "sandbox": g.sandbox}


def _ip(ip: str) -> str:
    """VNPay bắt buộc vnp_IpAddr là IP; TestClient / proxy lạ trả tên máy thì dùng 127.0.0.1."""
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return "127.0.0.1"


# ------------------------------------------------------------------ nhận kết quả
@dataclass
class Outcome:
    status: str                 # paid | failed | already | not_found | amount_mismatch | invalid_signature
    order_id: str | None = None
    txn_ref: str | None = None


def handle(provider: str, params: dict) -> Outcome:
    """Kết quả từ return URL hoặc IPN của VNPay / MoMo."""
    g = gateway(provider)
    if g is None or g.sandbox:
        return Outcome("invalid_signature")
    res = g.verify(params)
    if res is None:
        log.warning("Kết quả %s sai chữ ký: %s", provider, {k: params.get(k) for k in ("vnp_TxnRef", "orderId")})
        return Outcome("invalid_signature")
    return apply(provider, res)


def sandbox_complete(txn_ref: str, success: bool) -> Outcome:
    """Trang cổng thử nghiệm bấm "Thanh toán thành công" / "Huỷ". Chỉ dùng được cho giao dịch tạo ở chế độ thử nghiệm."""
    txn = get_repo().get(txn_ref)
    if not get_settings().payment_sandbox or not txn or not txn.get("sandbox"):
        return Outcome("not_found")
    return apply(txn["provider"], Result(txn_ref, txn["amount"], success, "0" if success else "24",
                                         "Thanh toán thử nghiệm thành công" if success else "Khách huỷ giao dịch",
                                         f"SANDBOX-{secrets.token_hex(4).upper()}" if success else None, {"sandbox": True}))


def apply(provider: str, res: Result) -> Outcome:
    repo = get_repo()
    txn = repo.get(res.txn_ref)
    if not txn or txn["provider"] != provider:
        return Outcome("not_found", txn_ref=res.txn_ref)
    oid = txn["order_id"]
    if res.amount != txn["amount"]:
        log.error("Số tiền %s không khớp giao dịch %s (%s)", res.amount, res.txn_ref, txn["amount"])
        repo.settle(res.txn_ref, "failed", {"result_code": "amount_mismatch", "message": f"Số tiền {res.amount} không khớp", "raw": res.raw})
        return Outcome("amount_mismatch", oid, res.txn_ref)
    fields = {"provider_txn_id": res.provider_txn_id, "result_code": res.code, "message": res.message, "raw": res.raw}
    if not res.success:
        done = repo.settle(res.txn_ref, "failed", fields)
        return Outcome("failed" if done else "already", oid, res.txn_ref)
    if not repo.settle(res.txn_ref, "paid", fields):
        return Outcome("already", oid, res.txn_ref)
    _on_paid(txn, res)
    return Outcome("paid", oid, res.txn_ref)


def _on_paid(txn: dict, res: Result) -> None:
    p, s = get_persistence(), get_settings()
    oid, label = txn["order_id"], PROVIDERS[txn["provider"]] + (" (thử nghiệm)" if txn.get("sandbox") else "")
    now = s.now().isoformat(timespec="seconds")
    order = p.orders.get(oid)
    if not order:
        log.error("Giao dịch %s trả tiền cho đơn %s không tồn tại", txn["txn_ref"], oid)
        return
    event = {"time": now, "event": f"Đã thanh toán qua {label}" + (f" (mã GD {res.provider_txn_id})" if res.provider_txn_id else "")}
    updated = p.orders.update_if(oid, "payment_status", "awaiting_payment", {
        "payment_status": "paid", "paid_at": now, "payment_method": txn["provider"], "payment_txn": txn["txn_ref"],
        "payment_provider_txn": res.provider_txn_id, "tracking_events": [*order.get("tracking_events", []), event]})
    if updated is None:
        # Đơn đã được trả bằng giao dịch khác (khách thanh toán hai lần): giữ tiền đúng một lần, phần thừa nhân viên hoàn lại
        get_repo().note(txn["txn_ref"], "Thanh toán trùng: đơn đã được thanh toán trước đó, cần hoàn lại")
        get_store().add_ticket({
            "type": "payment_duplicate", "status": "open", "priority": "high", "order_id": oid, "customer_id": order["customer_id"],
            "summary": f"Khách thanh toán trùng đơn {oid} qua {label}: hoàn lại {txn['amount']:,}đ (giao dịch {txn['txn_ref']}, "
                       f"mã {res.provider_txn_id or '-'})".replace(",", "."),
            "created_at": now})
        return
    if updated.get("status") == "cancelled":
        _refund_cancelled(updated)


def _refund_cancelled(order: dict) -> None:
    """Tiền về khi đơn đã huỷ (khách huỷ trong lúc đang ở trang thanh toán): hoàn tiền như đơn trả trước bị huỷ."""
    from app import actions
    actions.request("refund.create", {"order_id": order["order_id"], "reason": "order_cancelled"}, actions.Actor.system("payment_gateway"),
                    idempotency_key=f"refund-after-cancel:{order['order_id']}")


# ------------------------------------------------------------------ hiển thị
def summary(order: dict) -> dict | None:
    """Giao dịch gần nhất của đơn, cho khách xem trạng thái / nút thanh toán lại."""
    if not is_online(order.get("payment_method")) and not order.get("payment_txn"):
        return None
    txns = get_repo().by_order(order["order_id"])
    if not txns:
        return {"status": "not_started", "provider": order.get("payment_method")}
    t = txns[0]
    status = t["status"]
    if status == "pending" and datetime.fromisoformat(t["expires_at"]) < now_utc():
        status = "expired"
    return {"status": status, "provider": t["provider"], "txn_ref": t["txn_ref"], "message": t.get("message"),
            "sandbox": bool(t.get("sandbox")), "expires_at": t["expires_at"], "attempts": len(txns)}


def get_txn(txn_ref: str) -> dict | None:
    return get_repo().get(txn_ref)
