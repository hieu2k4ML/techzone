"""Kênh Telegram Bot.

Token lấy từ @BotFather, không hết hạn (chỉ đổi khi bạn chủ động /revoke).
Hai chế độ nhận tin (TELEGRAM_MODE):
- polling: server tự gọi getUpdates (long polling). Chạy ở máy local được, KHÔNG cần ngrok/domain. Chỉ chạy 1 tiến trình.
- webhook: Telegram POST về {TELEGRAM_WEBHOOK_URL} (= https://<domain>/webhook/telegram). Dùng khi deploy, chạy nhiều worker được.
- auto (mặc định): có TELEGRAM_WEBHOOK_URL thì webhook, không thì polling; không có token thì tắt.

Định danh hội thoại: thread_id = "tg_<chat_id>" (chỉ nhận chat riêng 1-1 với bot, bỏ qua nhóm).
Xác thực khách: khách bấm nút "Chia sẻ số điện thoại" -> Telegram gửi contact (số do Telegram xác nhận, không gõ tay)
-> tra khách hàng theo SĐT -> gắn customer_id vào hội thoại.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

MAX_TEXT = 4096            # giới hạn ký tự mỗi tin nhắn Telegram
PREFIX = "tg_"
ALLOWED_UPDATES = ["message", "callback_query"]   # callback_query: khách bấm nút 👍/👎


HANDOFF_BUTTON = {"text": "🙋 Chuyển nhân viên", "callback_data": "handoff"}


def feedback_keyboard(turn_id: str, handoff: bool = False) -> dict:
    rows = [[{"text": "👍 Hữu ích", "callback_data": f"fb:{turn_id}:up"},
             {"text": "👎 Chưa ổn", "callback_data": f"fb:{turn_id}:down"}]]
    if handoff:  # bot chưa trả lời được: cho khách tự chuyển nhân viên
        rows.append([HANDOFF_BUTTON])
    return {"inline_keyboard": rows}


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"rate limited, retry after {retry_after}s")
        self.retry_after = retry_after

SHARE_PHONE_KEYBOARD = {
    "keyboard": [[{"text": "📱 Chia sẻ số điện thoại", "request_contact": True}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}
REMOVE_KEYBOARD = {"remove_keyboard": True}


class TelegramError(Exception):
    def __init__(self, method: str, code: int | None, description: str, retry_after: int | None = None) -> None:
        super().__init__(f"Telegram {method} lỗi {code}: {description}")
        self.code, self.retry_after = code, retry_after

    @property
    def permanent(self) -> bool:
        """401 sai token, 404 token không tồn tại: thử lại cũng vô ích."""
        return self.code in (401, 404)


def thread_id(chat_id: int | str) -> str:
    return f"{PREFIX}{chat_id}"


def chat_id_of(user_id: str) -> str | None:
    return user_id[len(PREFIX):] if user_id.startswith(PREFIX) else None


def split_message(text: str, limit: int = MAX_TEXT) -> list[str]:
    """Cắt tin dài theo dòng, chỉ cắt cứng khi một dòng dài hơn giới hạn."""
    chunks, current = [], ""
    for para in text.split("\n"):
        while len(para) > limit:
            if current.strip():
                chunks.append(current.rstrip())
                current = ""
            chunks.append(para[:limit])
            para = para[limit:]
        if len(current) + len(para) + 1 > limit:
            chunks.append(current.rstrip())
            current = ""
        current += para + "\n"
    if current.strip():
        chunks.append(current.rstrip())
    return chunks or [""]


def verify_secret(header: str | None) -> bool:
    """Webhook: Telegram gửi kèm header X-Telegram-Bot-Api-Secret-Token = secret_token đã đặt khi setWebhook."""
    secret = get_settings().telegram_webhook_secret
    if not secret:
        return True
    return bool(header) and hmac.compare_digest(header, secret)


@dataclass
class Incoming:
    update_id: int
    chat_id: int
    user_id: str               # thread_id = tg_<chat_id>
    text: str | None = None
    contact_phone: str | None = None
    own_contact: bool = False  # contact là số của chính người gửi (bấm nút chia sẻ), không phải danh bạ người khác
    first_name: str | None = None
    media: dict | None = None  # ảnh / video / file khách gửi: {file_id, kind, size, mime, name, duration}
    caption: str | None = None
    media_group: str | None = None  # album nhiều ảnh: mỗi ảnh là một update riêng, cùng media_group_id
    unsupported: bool = False  # sticker, voice, vị trí...: chưa xử lý


MEDIA_MIME = ("image/jpeg", "image/png", "image/webp", "video/mp4", "video/quicktime", "video/webm")


def _media_of(msg: dict) -> tuple[dict | None, bool]:
    if msg.get("photo"):  # nhiều kích thước: lấy bản lớn nhất
        p = max(msg["photo"], key=lambda x: x.get("file_size") or x.get("width", 0) * x.get("height", 0))
        return {"file_id": p["file_id"], "kind": "image", "size": p.get("file_size"), "mime": "image/jpeg", "name": None}, False
    if msg.get("video") or msg.get("video_note"):
        v = msg.get("video") or msg["video_note"]
        return {"file_id": v["file_id"], "kind": "video", "size": v.get("file_size"), "mime": v.get("mime_type") or "video/mp4",
                "name": v.get("file_name"), "duration": v.get("duration")}, False
    doc = msg.get("document")
    if doc:  # ảnh gửi dạng file (giữ nguyên chất lượng / EXIF); loại khác từ chối
        mime = doc.get("mime_type") or ""
        if mime in MEDIA_MIME:
            return {"file_id": doc["file_id"], "kind": "video" if mime.startswith("video") else "image", "size": doc.get("file_size"),
                    "mime": mime, "name": doc.get("file_name")}, False
        return None, True
    return None, any(k in msg for k in ("sticker", "voice", "audio", "animation", "location", "poll", "dice"))


def parse_update(update: dict) -> Incoming | None:
    msg = update.get("message")
    if not msg or (msg.get("chat") or {}).get("type") != "private":
        return None
    chat_id = msg["chat"]["id"]
    sender = msg.get("from") or {}
    contact = msg.get("contact")
    media, unsupported = _media_of(msg)
    return Incoming(
        update_id=update["update_id"], chat_id=chat_id, user_id=thread_id(chat_id),
        text=(msg.get("text") or "").strip() or None,
        contact_phone=contact.get("phone_number") if contact else None,
        own_contact=bool(contact) and contact.get("user_id") == sender.get("id"),
        first_name=sender.get("first_name"),
        media=media, caption=(msg.get("caption") or "").strip() or None, media_group=msg.get("media_group_id"),
        unsupported=unsupported,
    )


# ------------------------------------------------------------------ gọi Bot API
class TelegramClient:
    def __init__(self, token: str, api_base: str = "https://api.telegram.org", http: httpx.AsyncClient | None = None) -> None:
        self._base = f"{api_base.rstrip('/')}/bot{token}"
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(15, read=60))

    async def call(self, method: str, **params: Any) -> Any:
        try:
            resp = await self._http.post(f"{self._base}/{method}", json=params)
        except httpx.HTTPError as e:  # không đưa URL (chứa token) vào thông báo lỗi
            raise TelegramError(method, None, type(e).__name__) from None
        try:
            data = resp.json()
        except ValueError:
            raise TelegramError(method, resp.status_code, "phản hồi không phải JSON") from None
        if not data.get("ok"):
            raise TelegramError(method, data.get("error_code"), data.get("description", ""),
                                (data.get("parameters") or {}).get("retry_after"))
        return data.get("result")

    async def send_text(self, chat_id: int | str, text: str, reply_markup: dict | None = None) -> bool:
        chunks = split_message(text)
        try:
            for i, chunk in enumerate(chunks):
                params: dict[str, Any] = {"chat_id": chat_id, "text": chunk}
                if reply_markup and i == len(chunks) - 1:
                    params["reply_markup"] = reply_markup
                await self.call("sendMessage", **params)
            return True
        except TelegramError:
            log.exception("Gửi tin Telegram thất bại (chat %s)", chat_id)
            return False

    @contextlib.asynccontextmanager
    async def typing(self, chat_id: int | str):
        """Hiện 'đang soạn tin...' trong lúc agent xử lý (Telegram tắt sau 5 giây nên gửi lại mỗi 4 giây)."""
        async def send_action():
            with contextlib.suppress(TelegramError):
                await self.call("sendChatAction", chat_id=chat_id, action="typing")

        async def loop():
            while True:
                await asyncio.sleep(4)
                await send_action()
        await send_action()
        task = asyncio.create_task(loop())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def download(self, file_id: str, max_bytes: int) -> bytes:
        """Tải file khách gửi (getFile -> /file/bot<token>/<path>). Dừng ngay khi vượt max_bytes."""
        info = await self.call("getFile", file_id=file_id)
        if (info.get("file_size") or 0) > max_bytes:
            raise TelegramError("getFile", 413, "file quá lớn")
        url = self._base.replace("/bot", "/file/bot", 1) + "/" + info["file_path"]
        data = bytearray()
        try:
            async with self._http.stream("GET", url) as resp:
                if resp.status_code != 200:
                    raise TelegramError("downloadFile", resp.status_code, "tải file thất bại")
                async for chunk in resp.aiter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        raise TelegramError("downloadFile", 413, "file quá lớn")
        except httpx.HTTPError as e:  # không đưa URL (chứa token) vào thông báo lỗi
            raise TelegramError("downloadFile", None, type(e).__name__) from None
        return bytes(data)

    async def close(self) -> None:
        await self._http.aclose()


# ------------------------------------------------------------------ xử lý tin nhắn
WELCOME = ("Chào {name}, em là trợ lý chăm sóc khách hàng của {store}. Em có thể giúp tra đơn hàng, tư vấn sản phẩm, "
           "hỗ trợ kỹ thuật, đổi trả và giải đáp chính sách.\n\n"
           "Để em xem được đơn hàng của anh/chị, anh/chị bấm nút \"Chia sẻ số điện thoại\" bên dưới nhé. "
           "Hoặc cứ nhắn câu hỏi luôn ạ.")

ChatFn = Callable[[str, str, str], Awaitable[dict]]          # (user_id, text, channel) -> kết quả chat(); có thể raise RateLimited
LinkFn = Callable[[str, str], Awaitable[dict | None]]        # (user_id, phone) -> khách hàng hoặc None
FirstSeenFn = Callable[[str], Awaitable[bool]]
FeedbackFn = Callable[[str, str, str], Awaitable[bool]]      # (user_id, turn_id, "up"|"down") -> ghi được không
HandoffFn = Callable[[str, str], Awaitable[dict]]            # (user_id, channel) -> {"ticket_id", "already", "notice"?}
EvidenceFn = Callable[..., Awaitable[dict]]                  # runtime.ingest_evidence(user_id, data, channel, caption=..., source=...)


async def _no_feedback(user_id: str, turn_id: str, rating: str) -> bool:
    return False


async def _no_handoff(user_id: str, channel: str) -> dict:
    raise LookupError("handoff chưa cấu hình")


class TelegramBot:
    def __init__(self, client: TelegramClient, *, on_chat: ChatFn, on_link_phone: LinkFn, first_seen: FirstSeenFn,
                 on_feedback: FeedbackFn = _no_feedback, on_handoff: HandoffFn = _no_handoff,
                 on_evidence: EvidenceFn | None = None) -> None:
        self.client, self.on_chat, self.on_link_phone, self.first_seen = client, on_chat, on_link_phone, first_seen
        self.on_feedback, self.on_handoff, self.on_evidence = on_feedback, on_handoff, on_evidence
        self.username: str | None = None
        self.ready = False                  # đã kết nối Telegram và bắt đầu nhận tin
        self.last_error: str | None = None

    async def _handle_callback(self, cq: dict) -> None:
        """Khách bấm 👍/👎 dưới câu trả lời: ghi đánh giá, cảm ơn, gỡ nút để không bấm lại."""
        msg = cq.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        if cq.get("data") == "handoff" and chat_id is not None:
            await self._handle_handoff_button(cq, chat_id, msg.get("message_id"))
            return
        parts = (cq.get("data") or "").split(":")
        ok = False
        if chat_id is not None and len(parts) == 3 and parts[0] == "fb" and parts[2] in ("up", "down"):
            ok = await self.on_feedback(thread_id(chat_id), parts[1], parts[2])
        with contextlib.suppress(TelegramError):
            await self.client.call("answerCallbackQuery", callback_query_id=cq["id"],
                                   text="Cảm ơn anh/chị đã đánh giá!" if ok else "Không ghi nhận được đánh giá này")
        if ok:
            with contextlib.suppress(TelegramError):
                await self.client.call("editMessageReplyMarkup", chat_id=chat_id, message_id=msg.get("message_id"),
                                       reply_markup={"inline_keyboard": []})

    async def _handle_handoff_button(self, cq: dict, chat_id, message_id) -> None:
        try:
            r = await self.on_handoff(thread_id(chat_id), "telegram")
            text = "Đã chuyển cho nhân viên" if not r.get("already") else "Nhân viên đã nhận yêu cầu của anh/chị trước đó"
        except LookupError:
            r, text = {}, "Chưa chuyển được, anh/chị nhắn lại giúp em ạ"
        with contextlib.suppress(TelegramError):
            await self.client.call("answerCallbackQuery", callback_query_id=cq["id"], text=text)
        with contextlib.suppress(TelegramError):
            await self.client.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id, reply_markup={"inline_keyboard": []})
        if r.get("notice"):
            await self.client.send_text(chat_id, r["notice"])

    async def handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            if await self.first_seen(f"tg:{update['update_id']}"):
                try:
                    await self._handle_callback(update["callback_query"])
                except Exception:
                    log.exception("Xử lý nút bấm Telegram thất bại")
            return
        msg = parse_update(update)
        if not msg:
            return
        if not await self.first_seen(f"tg:{msg.update_id}"):
            return
        try:
            await self._handle(msg)
        except Exception:
            log.exception("Xử lý tin Telegram thất bại (chat %s)", msg.chat_id)
            await self.client.send_text(msg.chat_id, "Xin lỗi anh/chị, hệ thống đang gặp sự cố. Em đã ghi nhận, "
                                                     f"nhân viên sẽ liên hệ lại sớm. Gấp xin gọi hotline {get_settings().hotline} ạ.")

    async def _handle(self, msg: Incoming) -> None:
        s = get_settings()
        if msg.contact_phone is not None:
            if not msg.own_contact:
                await self.client.send_text(msg.chat_id, "Anh/chị vui lòng bấm nút \"Chia sẻ số điện thoại\" để gửi số của chính mình ạ.",
                                            SHARE_PHONE_KEYBOARD)
                return
            cust = await self.on_link_phone(msg.user_id, msg.contact_phone)
            text = (f"Em đã xác thực tài khoản của anh/chị {cust['name']}. Anh/chị cần em hỗ trợ gì ạ?" if cust else
                    "Số điện thoại này chưa có đơn hàng nào tại cửa hàng. Anh/chị vẫn có thể hỏi em về sản phẩm và chính sách, "
                    "hoặc gửi mã đơn kèm số điện thoại đặt hàng để tra cứu ạ.")
            await self.client.send_text(msg.chat_id, text, REMOVE_KEYBOARD)
            return
        if msg.media:
            if not await self._handle_media(msg):
                return
            # có chú thích, hoặc ảnh lẻ (không phải album): cho bot trả lời theo ngữ cảnh bằng chứng vừa nhận
            msg.text = msg.caption or ("Em gửi ảnh / video làm bằng chứng" if not msg.media_group else None)
            if not msg.text:
                return
        if not msg.text:
            await self.client.send_text(msg.chat_id, "Hiện em đọc được tin nhắn chữ, ảnh (JPG / PNG / WebP) và video ngắn. "
                                                     "Anh/chị gửi lại giúp em theo các dạng đó nhé ạ.")
            return
        if msg.text.split("@")[0] in ("/start", "/help"):
            await self.client.send_text(msg.chat_id, WELCOME.format(name=msg.first_name or "anh/chị", store=s.store_name),
                                        SHARE_PHONE_KEYBOARD)
            return
        try:
            async with self.client.typing(msg.chat_id):
                result = await self.on_chat(msg.user_id, msg.text[:2000], "telegram")
        except RateLimited as e:
            await self.client.send_text(msg.chat_id, f"Anh/chị nhắn hơi nhanh, em chưa kịp xử lý. Anh/chị đợi khoảng {e.retry_after} giây "
                                                     "rồi nhắn tiếp giúp em nhé ạ.")
            return
        if result.get("paused"):
            return  # nhân viên đang tiếp quản: tin đã lưu, nhân viên sẽ trả lời từ dashboard
        log.info("telegram user=%s intents=%s agents=%s escalated=%s", msg.user_id, result["intents"], result["agents"], result["escalated"])
        markup = feedback_keyboard(result["turn_id"], bool(result.get("suggest_handoff"))) if result.get("turn_id") else None
        await self.client.send_text(msg.chat_id, result["reply"], markup)

    async def _handle_media(self, msg: Incoming) -> bool:
        """Ảnh / video bằng chứng: kiểm tra dung lượng trước khi tải, tải, đưa vào pipeline dùng chung. True nếu nhận được."""
        s = get_settings()
        if self.on_evidence is None:
            await self.client.send_text(msg.chat_id, "Hiện em chưa nhận được ảnh / video qua Telegram. Anh/chị mô tả bằng chữ giúp em nhé ạ.")
            return False
        m = msg.media
        limit_mb = s.evidence_max_video_mb if m["kind"] == "video" else s.evidence_max_image_mb
        if (m.get("size") or 0) > limit_mb * 1024 * 1024:
            await self.client.send_text(msg.chat_id, f"File lớn quá ({'video' if m['kind'] == 'video' else 'ảnh'} tối đa {limit_mb}MB). "
                                                     "Anh/chị gửi file nhỏ hơn giúp em ạ.")
            return False
        if m["kind"] == "video" and (m.get("duration") or 0) > s.evidence_max_video_seconds:
            await self.client.send_text(msg.chat_id, f"Video tối đa {s.evidence_max_video_seconds} giây, anh/chị cắt ngắn giúp em ạ.")
            return False
        from app.runtime import EvidenceRejected  # import muộn: runtime import module này
        try:
            async with self.client.typing(msg.chat_id):
                data = await self.client.download(m["file_id"], limit_mb * 1024 * 1024)
                ev = await self.on_evidence(msg.user_id, data, "telegram", caption=msg.caption or "",
                                            source={"telegram_file": m["file_id"][-24:], "filename": m.get("name") or "", "mime": m.get("mime")})
        except TelegramError as e:
            log.warning("Không tải được file Telegram (chat %s): %s", msg.chat_id, e)
            await self.client.send_text(msg.chat_id, "Em chưa tải được file này, anh/chị gửi lại giúp em ạ.")
            return False
        except EvidenceRejected as e:  # sai loại / quá lớn / quá nhiều: thông điệp cho khách
            await self.client.send_text(msg.chat_id, f"Em chưa nhận được file: {e}")
            return False
        if ev.get("duplicate"):
            await self.client.send_text(msg.chat_id, f"File này anh/chị đã gửi trước đó (mã {ev['evidence_id']}) ạ.")
            return False
        await self.client.send_text(msg.chat_id, f"Em đã nhận {'video' if m['kind'] == 'video' else 'ảnh'} (mã {ev['evidence_id']}). "
                                                 "Nhân viên sẽ xem xét bằng chứng cùng yêu cầu của anh/chị ạ.")
        return True

    # ---- nhận tin
    async def _retry(self, what: str, fn: Callable[[], Awaitable[Any]]) -> Any:
        """Gọi fn đến khi thành công. Lỗi tạm thời (429, mạng) thì chờ rồi thử lại; sai token thì dừng hẳn."""
        delay = 2
        while True:
            try:
                return await fn()
            except TelegramError as e:
                self.last_error = str(e)
                if e.permanent:
                    log.error("Telegram %s: %s. Kiểm tra lại TELEGRAM_BOT_TOKEN; bot Telegram tắt", what, e)
                    raise
                wait = e.retry_after if e.retry_after is not None else delay
                log.warning("Telegram %s chưa được (%s), thử lại sau %ss", what, e, wait)
                await asyncio.sleep(wait)
                delay = min(delay * 2, 60)

    async def run(self, mode: str, *, webhook_url: str = "", webhook_secret: str = "", poll_timeout: int = 30) -> None:
        """Chạy nền khi server khởi động: kết nối (có thử lại), rồi đặt webhook hoặc bắt đầu polling. Không chặn server."""
        try:
            me = await self._retry("getMe", lambda: self.client.call("getMe"))
            self.username = me.get("username")
            if mode == "webhook":
                params: dict[str, Any] = {"url": webhook_url, "allowed_updates": ALLOWED_UPDATES}
                if webhook_secret:
                    params["secret_token"] = webhook_secret
                await self._retry("setWebhook", lambda: self.client.call("setWebhook", **params))
                self.ready, self.last_error = True, None
                log.info("Telegram webhook đã đặt: %s (@%s)", webhook_url, self.username)
                return
            # getUpdates không chạy được khi đang đặt webhook
            await self._retry("deleteWebhook", lambda: self.client.call("deleteWebhook"))
            await self.run_polling(poll_timeout)
        except TelegramError:
            return  # lỗi vĩnh viễn (sai token) đã được log

    async def run_polling(self, poll_timeout: int = 30) -> None:
        """Long polling: mỗi lần chờ tối đa poll_timeout giây. Tin của mỗi khách xử lý tuần tự (khoá ở on_chat)."""
        offset: int | None = None
        tasks: set[asyncio.Task] = set()
        self.ready, self.last_error = True, None
        log.info("Telegram polling bắt đầu: https://t.me/%s", self.username)
        while True:
            try:
                params: dict[str, Any] = {"timeout": poll_timeout, "allowed_updates": ALLOWED_UPDATES}
                if offset is not None:
                    params["offset"] = offset
                updates = await self.client.call("getUpdates", **params)
            except asyncio.CancelledError:
                raise
            except TelegramError as e:
                self.last_error = str(e)
                if e.permanent:
                    self.ready = False
                    log.error("Telegram: %s. Bot tắt", e)
                    return
                if e.code == 409:
                    log.error("Telegram 409: có tiến trình khác đang polling cùng bot (chạy nhiều worker?). Thử lại sau 10 giây")
                else:
                    log.warning("getUpdates lỗi: %s", e)
                await asyncio.sleep(e.retry_after or (10 if e.code == 409 else 3))
                continue
            if self.last_error:  # đã nhận được lại: xoá lỗi cũ để /health không báo lỗi đã qua
                log.info("Telegram polling hoạt động lại")
                self.last_error = None
            for u in updates:
                offset = u["update_id"] + 1
                t = asyncio.create_task(self.handle_update(u))  # khách khác nhau xử lý song song
                tasks.add(t)
                t.add_done_callback(tasks.discard)
