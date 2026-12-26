"""Ký và xác thực chữ ký của từng cổng thanh toán.

- VNPay (API 2.1.0): khách được chuyển sang URL thanh toán có chữ ký HMAC-SHA512; kết quả về qua return URL (trình duyệt
  khách) và IPN (VNPay gọi server). Cả hai mang cùng bộ tham số vnp_* có chữ ký nên xử lý chung một hàm.
- MoMo (API v2, captureWallet): server gọi API tạo giao dịch (HMAC-SHA256) để lấy payUrl; kết quả về qua redirectUrl
  (GET) và ipnUrl (POST JSON) với cùng bộ trường có chữ ký.
- Sandbox: cổng thử nghiệm nội bộ khi chưa có tài khoản VNPay / MoMo (PAYMENT_SANDBOX=true). Không trừ tiền thật.

Truy vấn trạng thái (đối soát, app/payments/reconcile.py): VNPay querydr và MoMo query hỏi thẳng cổng giao dịch đã trả tiền chưa,
cho trường hợp IPN không tới (server tắt, mạng lỗi, chạy ở localhost) hoặc cần đối chiếu lại giao dịch đã ghi nhận.

Chữ ký luôn so bằng hmac.compare_digest. Số tiền trong kết quả được so lại với giao dịch ở app/payments/service.py.
"""
from __future__ import annotations

import hashlib
import hmac
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import httpx

VN_TZ = timezone(timedelta(hours=7))  # Việt Nam không có giờ mùa hè; không cần tzdata trên Windows


class GatewayError(Exception):
    """Cổng thanh toán từ chối / không phản hồi khi tạo giao dịch."""


@dataclass
class Result:
    """Kết quả thanh toán đã xác thực chữ ký."""
    txn_ref: str
    amount: int                 # VND; -1 nếu số tiền không hợp lệ
    success: bool
    code: str                   # mã kết quả của cổng (VNPay vnp_ResponseCode, MoMo resultCode)
    message: str
    provider_txn_id: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class Status:
    """Kết quả truy vấn trạng thái giao dịch tại cổng.

    state: paid (cổng xác nhận đã trừ tiền) | failed (giao dịch kết thúc, không trừ tiền) | pending (chưa xong / đang xử lý)
    | not_found (cổng không có giao dịch: khách chưa mở link) | error (không hỏi được, thử lại sau)."""
    state: str
    detail: str
    result: Result | None = None


def ascii_text(s: str, limit: int = 200) -> str:
    """VNPay yêu cầu nội dung thanh toán tiếng Việt không dấu, không ký tự đặc biệt."""
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return "".join(c if c.isalnum() or c == " " else " " for c in s).strip()[:limit]


def _hmac(secret: str, data: str, algo) -> str:
    return hmac.new(secret.encode(), data.encode("utf-8"), algo).hexdigest()


# ------------------------------------------------------------------ VNPay
VNPAY_MESSAGES = {
    "00": "Giao dịch thành công",
    "07": "Trừ tiền thành công nhưng giao dịch bị nghi ngờ",
    "09": "Thẻ / tài khoản chưa đăng ký Internet Banking",
    "10": "Xác thực thông tin thẻ / tài khoản sai quá 3 lần",
    "11": "Hết hạn chờ thanh toán",
    "12": "Thẻ / tài khoản bị khoá",
    "13": "Nhập sai mật khẩu xác thực giao dịch (OTP)",
    "24": "Khách huỷ giao dịch",
    "51": "Tài khoản không đủ số dư",
    "65": "Tài khoản vượt hạn mức giao dịch trong ngày",
    "75": "Ngân hàng thanh toán đang bảo trì",
    "79": "Nhập sai mật khẩu thanh toán quá số lần quy định",
}


class VNPay:
    name = "vnpay"
    min_amount, max_amount = 5_000, 999_999_999
    sandbox = False

    def __init__(self, tmn_code: str, hash_secret: str, pay_url: str, api_url: str = "") -> None:
        self.tmn_code, self.secret, self.pay_url, self.api_url = tmn_code, hash_secret, pay_url, api_url

    @staticmethod
    def _query(params: dict) -> str:
        # Theo mã mẫu của VNPay: sắp xếp theo tên tham số, giá trị mã hoá kiểu quote_plus; chuỗi ký chính là query string
        # (giữ cả tham số rỗng như mã mẫu, vd. vnp_BankTranNo rỗng khi khách huỷ)
        return "&".join(f"{k}={quote_plus(str(v))}" for k, v in sorted(params.items()))

    def sign(self, params: dict) -> str:
        return _hmac(self.secret, self._query(params), hashlib.sha512)

    def create(self, txn: dict, *, return_url: str, ipn_url: str, client_ip: str, order_info: str) -> str:
        # vnp_CreateDate lưu ở giao dịch (gateway_created): querydr phải gửi lại đúng giá trị này (vnp_TransactionDate)
        created = txn.get("gateway_created") or datetime.now(VN_TZ).strftime("%Y%m%d%H%M%S")
        expires = datetime.fromisoformat(txn["expires_at"]).astimezone(VN_TZ)
        params = {
            "vnp_Version": "2.1.0", "vnp_Command": "pay", "vnp_TmnCode": self.tmn_code,
            "vnp_Amount": txn["amount"] * 100, "vnp_CurrCode": "VND", "vnp_TxnRef": txn["txn_ref"],
            "vnp_OrderInfo": ascii_text(order_info, 255), "vnp_OrderType": "other", "vnp_Locale": "vn",
            "vnp_ReturnUrl": return_url, "vnp_IpAddr": client_ip,
            "vnp_CreateDate": created, "vnp_ExpireDate": expires.strftime("%Y%m%d%H%M%S"),
        }
        # ipn_url của VNPay khai báo trong trang quản trị merchant, không gửi kèm request
        return f"{self.pay_url}?{self._query(params)}&vnp_SecureHash={self.sign(params)}"

    def verify(self, params: dict) -> Result | None:
        """Tham số return / IPN. None nếu sai chữ ký hoặc thiếu mã giao dịch."""
        got = str(params.get("vnp_SecureHash") or "")
        data = {k: v for k, v in params.items() if k.startswith("vnp_") and k not in ("vnp_SecureHash", "vnp_SecureHashType")}
        if not got or not data.get("vnp_TxnRef") or data.get("vnp_TmnCode") != self.tmn_code:
            return None
        if not hmac.compare_digest(self.sign(data).lower(), got.lower()):
            return None
        try:
            cents = int(data.get("vnp_Amount", ""))
            amount = cents // 100 if cents % 100 == 0 else -1
        except ValueError:
            amount = -1
        code = str(data.get("vnp_ResponseCode", ""))
        # Thành công khi cả mã phản hồi và trạng thái giao dịch là 00 (07 = nghi ngờ gian lận: không coi là đã trả)
        success = code == "00" and str(data.get("vnp_TransactionStatus", "")) == "00"
        return Result(data["vnp_TxnRef"], amount, success, code, VNPAY_MESSAGES.get(code, f"Giao dịch không thành công (mã {code})"),
                      str(data.get("vnp_TransactionNo") or "") or None, dict(data))


    # querydr: chuỗi ký là các trường nối bằng "|" theo đúng thứ tự tài liệu VNPay (API 2.1.0)
    QUERY_FIELDS = ("vnp_RequestId", "vnp_Version", "vnp_Command", "vnp_TmnCode", "vnp_TxnRef", "vnp_TransactionDate",
                    "vnp_CreateDate", "vnp_IpAddr", "vnp_OrderInfo")
    QUERY_RESPONSE_FIELDS = ("vnp_ResponseId", "vnp_Command", "vnp_ResponseCode", "vnp_Message", "vnp_TmnCode", "vnp_TxnRef",
                             "vnp_Amount", "vnp_BankCode", "vnp_PayDate", "vnp_TransactionNo", "vnp_TransactionType",
                             "vnp_TransactionStatus", "vnp_OrderInfo", "vnp_PromotionCode", "vnp_PromotionAmount")
    # vnp_TransactionStatus: 00 thành công, 01 chưa hoàn tất, 02 lỗi, 04 đảo (khách bị trừ tiền ở ngân hàng nhưng GD chưa thành công),
    # 05 đang hoàn tiền, 06 đã gửi hoàn tiền, 07 nghi ngờ gian lận, 09 hoàn tiền bị từ chối
    PAID_STATUSES, PENDING_STATUSES = ("00", "05", "06", "09"), ("01", "07")

    def query_body(self, txn: dict, *, request_id: str, client_ip: str = "127.0.0.1") -> dict:
        created = datetime.fromisoformat(txn["created_at"]).astimezone(VN_TZ).strftime("%Y%m%d%H%M%S")
        body = {"vnp_RequestId": request_id, "vnp_Version": "2.1.0", "vnp_Command": "querydr", "vnp_TmnCode": self.tmn_code,
                "vnp_TxnRef": txn["txn_ref"], "vnp_OrderInfo": ascii_text(f"Truy van giao dich {txn['txn_ref']}"),
                "vnp_TransactionDate": txn.get("gateway_created") or created,
                "vnp_CreateDate": datetime.now(VN_TZ).strftime("%Y%m%d%H%M%S"), "vnp_IpAddr": client_ip}
        body["vnp_SecureHash"] = _hmac(self.secret, "|".join(str(body[k]) for k in self.QUERY_FIELDS), hashlib.sha512)
        return body

    def verify_query(self, data: dict) -> bool:
        got = str(data.get("vnp_SecureHash") or "")
        raw = "|".join(str(data.get(k) if data.get(k) is not None else "") for k in self.QUERY_RESPONSE_FIELDS)
        return bool(got) and hmac.compare_digest(_hmac(self.secret, raw, hashlib.sha512), got.lower())

    def query(self, txn: dict, *, request_id: str, client_ip: str = "127.0.0.1") -> Status:
        try:
            r = httpx.post(self.api_url, json=self.query_body(txn, request_id=request_id, client_ip=client_ip), timeout=30)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            return Status("error", f"VNPay không phản hồi ({type(e).__name__})")
        return self.parse_query(txn, data if isinstance(data, dict) else {})

    def parse_query(self, txn: dict, data: dict) -> Status:
        code = str(data.get("vnp_ResponseCode", ""))
        if code == "91":
            return Status("not_found", "VNPay không có giao dịch này (khách chưa mở trang thanh toán)")
        if code != "00":
            return Status("error", f"VNPay từ chối truy vấn: {data.get('vnp_Message') or code} (mã {code})")
        if not self.verify_query(data) or str(data.get("vnp_TxnRef")) != txn["txn_ref"]:
            return Status("error", "Phản hồi truy vấn VNPay sai chữ ký")
        try:
            cents = int(data.get("vnp_Amount", ""))
            amount = cents // 100 if cents % 100 == 0 else -1
        except ValueError:
            amount = -1
        st = str(data.get("vnp_TransactionStatus", ""))
        state = "paid" if st in self.PAID_STATUSES else "pending" if st in self.PENDING_STATUSES else "failed"
        msg = {"00": "Giao dịch thành công", "01": "Giao dịch chưa hoàn tất", "02": "Giao dịch bị lỗi",
               "04": "Giao dịch đảo", "05": "VNPay đang hoàn tiền", "06": "VNPay đã gửi hoàn tiền",
               "07": "Giao dịch bị nghi ngờ gian lận", "09": "Hoàn tiền bị từ chối"}.get(st, f"Trạng thái {st}")
        res = Result(txn["txn_ref"], amount, state == "paid", st, msg, str(data.get("vnp_TransactionNo") or "") or None,
                     {k: data.get(k) for k in self.QUERY_RESPONSE_FIELDS if k in data} | {"source": "querydr"})
        return Status(state, msg, res)


# ------------------------------------------------------------------ MoMo
MOMO_RESULT_FIELDS = ("amount", "extraData", "message", "orderId", "orderInfo", "orderType", "partnerCode", "payType",
                      "requestId", "responseTime", "resultCode", "transId")


class MoMo:
    name = "momo"
    min_amount, max_amount = 1_000, 50_000_000
    sandbox = False

    def __init__(self, partner_code: str, access_key: str, secret_key: str, endpoint: str, query_endpoint: str = "") -> None:
        self.partner_code, self.access_key, self.secret, self.endpoint = partner_code, access_key, secret_key, endpoint
        self.query_endpoint = query_endpoint or endpoint.rsplit("/", 1)[0] + "/query"

    def create_body(self, txn: dict, *, return_url: str, ipn_url: str, order_info: str) -> dict:
        body = {"partnerCode": self.partner_code, "requestId": txn["txn_ref"], "amount": txn["amount"], "orderId": txn["txn_ref"],
                "orderInfo": order_info[:200], "redirectUrl": return_url, "ipnUrl": ipn_url, "requestType": "captureWallet",
                "extraData": "", "lang": "vi"}
        raw = (f"accessKey={self.access_key}&amount={body['amount']}&extraData={body['extraData']}&ipnUrl={ipn_url}"
               f"&orderId={body['orderId']}&orderInfo={body['orderInfo']}&partnerCode={self.partner_code}"
               f"&redirectUrl={return_url}&requestId={body['requestId']}&requestType={body['requestType']}")
        body["signature"] = _hmac(self.secret, raw, hashlib.sha256)
        return body

    def create(self, txn: dict, *, return_url: str, ipn_url: str, client_ip: str, order_info: str) -> str:
        body = self.create_body(txn, return_url=return_url, ipn_url=ipn_url, order_info=order_info)
        try:
            r = httpx.post(self.endpoint, json=body, timeout=30)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise GatewayError(f"MoMo không phản hồi ({type(e).__name__})") from e
        if data.get("resultCode") != 0 or not data.get("payUrl"):
            raise GatewayError(f"MoMo từ chối tạo giao dịch: {data.get('message') or data.get('resultCode')}")
        return data["payUrl"]

    def sign_result(self, params: dict) -> str:
        raw = f"accessKey={self.access_key}" + "".join(f"&{k}={params.get(k, '')}" for k in MOMO_RESULT_FIELDS)
        return _hmac(self.secret, raw, hashlib.sha256)

    def verify(self, params: dict) -> Result | None:
        """Tham số redirect (GET) hoặc IPN (POST JSON). None nếu sai chữ ký."""
        got = str(params.get("signature") or "")
        if not got or not params.get("orderId") or str(params.get("partnerCode")) != self.partner_code:
            return None
        if not hmac.compare_digest(self.sign_result(params), got.lower()):
            return None
        try:
            amount = int(params.get("amount"))
        except (TypeError, ValueError):
            amount = -1
        code = str(params.get("resultCode", ""))
        return Result(str(params["orderId"]), amount, code == "0", code, str(params.get("message") or ""),
                      str(params.get("transId") or "") or None, {k: params.get(k) for k in MOMO_RESULT_FIELDS})


    # resultCode của API query: 0 thành công; 1000 chờ khách xác nhận, 7000 / 7002 đang xử lý, 9000 đã cấp quyền chờ capture;
    # 42 không có giao dịch; lỗi hệ thống / tham số (< 1000) thì hỏi lại sau; còn lại (1001-1006, 1017, 1026, 1080, 4xxx...) là thất bại
    PENDING_CODES = (1000, 7000, 7002, 9000)

    def query_body(self, txn: dict, *, request_id: str) -> dict:
        body = {"partnerCode": self.partner_code, "requestId": request_id, "orderId": txn["txn_ref"], "lang": "vi"}
        raw = f"accessKey={self.access_key}&orderId={body['orderId']}&partnerCode={self.partner_code}&requestId={request_id}"
        body["signature"] = _hmac(self.secret, raw, hashlib.sha256)
        return body

    def query(self, txn: dict, *, request_id: str, client_ip: str = "") -> Status:
        try:
            r = httpx.post(self.query_endpoint, json=self.query_body(txn, request_id=request_id), timeout=30)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            return Status("error", f"MoMo không phản hồi ({type(e).__name__})")
        return self.parse_query(txn, data if isinstance(data, dict) else {})

    def parse_query(self, txn: dict, data: dict) -> Status:
        # Gọi thẳng tới MoMo qua HTTPS, ký bằng khoá của cửa hàng: tin được phản hồi (MoMo không công bố chuỗi ký của phản hồi query)
        try:
            code = int(data.get("resultCode"))
        except (TypeError, ValueError):
            return Status("error", "Phản hồi truy vấn MoMo không hợp lệ")
        msg = str(data.get("message") or f"resultCode {code}")
        if code == 42:
            return Status("not_found", "MoMo không có giao dịch này (khách chưa mở trang thanh toán)")
        if str(data.get("orderId") or txn["txn_ref"]) != txn["txn_ref"] or (code != 0 and code < 1000):
            return Status("error", f"MoMo từ chối truy vấn: {msg} (mã {code})")
        state = "paid" if code == 0 else "pending" if code in self.PENDING_CODES else "failed"
        try:
            amount = int(data.get("amount"))
        except (TypeError, ValueError):
            amount = -1
        res = Result(txn["txn_ref"], amount, code == 0, str(code), msg, str(data.get("transId") or "") or None,
                     {k: data.get(k) for k in ("amount", "message", "orderId", "payType", "resultCode", "transId", "lastUpdated")}
                     | {"source": "query"})
        return Status(state, msg, res)


# ------------------------------------------------------------------ cổng thử nghiệm
class Sandbox:
    """Thay cho VNPay / MoMo chưa cấu hình khi PAYMENT_SANDBOX=true: chuyển khách tới trang giả lập của chính cửa hàng."""
    min_amount, max_amount = 1_000, 999_999_999
    sandbox = True

    def __init__(self, name: str, frontend_url: str) -> None:
        self.name, self.frontend_url = name, frontend_url.rstrip("/")

    def create(self, txn: dict, *, return_url: str, ipn_url: str, client_ip: str, order_info: str) -> str:
        return f"{self.frontend_url}/checkout/sandbox?txn={txn['txn_ref']}"
