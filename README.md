# Multi-Agent Customer Support (LangGraph + Gemini + Telegram + Web chat)

| Phần | Công nghệ |
|---|---|
| Backend | Python 3.11, FastAPI, Pydantic v2, LangGraph |
| Frontend (`web/`) | Next.js 16, React 19, TypeScript, Tailwind CSS 4 |
| LLM | Gemini cho mọi agent (mặc định `gemini-3.5-flash-lite`, tự chuyển model dự phòng khi quá tải). Claude là tuỳ chọn (`LLM_PROVIDER=claude`) |

Hệ thống chăm sóc khách hàng nhiều agent cho cửa hàng điện tử giả lập **TechZone**.

```
Telegram ──polling/webhook─┐
Web chat ──POST /chat──────┴─▶ FastAPI ──▶ LangGraph
                                   │
   router ──┬─ clarify (hỏi lại khi mơ hồ)
            ├─ handoff (khách đòi gặp người)
            └─ supervisor_plan ─▶ order → product → tech → refund → rag (chỉ chạy agent cần thiết)
                                   ▼
                          supervisor_review (ghép + kiểm duyệt) ─┬─ finalize ─▶ trả lời khách
                                                                 └─ handoff (tạo phiếu cho nhân viên)
```

| Agent | File | Việc làm |
|---|---|---|
| Router | `app/agents.py::router_node` | Phân loại intent, trích mã đơn/SĐT, đo cảm xúc (structured output) |
| Supervisor | `supervisor_plan_node`, `supervisor_review_node` | Lập thứ tự gọi agent; kiểm tra câu trả lời có căn cứ từ tool, đúng chính sách; quyết định chuyển nhân viên |
| Order | `app/tools/order_tools.py` | Tra đơn, liệt kê đơn, hành trình vận chuyển |
| Product | `app/tools/product_tools.py` | Tìm, so sánh sản phẩm, kiểm tra tồn kho |
| Tech Support | `app/tools/tech_tools.py` | Tìm hướng dẫn trong KB, lỗi đã biết, tạo ticket |
| Refund | `app/tools/refund_tools.py` + `app/policies/refund.py` | Kiểm tra điều kiện bằng **code**, tạo yêu cầu hoàn tiền |
| RAG (tri thức) | `app/tools/rag_tools.py` + `app/rag/retriever.py` | Trả lời chính sách/FAQ (giao hàng, bảo hành, trả góp, thành viên, cửa hàng...) từ tài liệu `data/docs/`, có trích nguồn. Chạy bằng **Gemini `gemini-3.5-flash-lite`** (`app/gemini_llm.py`) |

## Chọn model (Gemini)

Mỗi node chỉ khai báo vai trò, `app/llm.py` chọn model theo `.env`:

| Vai trò | Biến | Mặc định | Mức suy nghĩ |
|---|---|---|---|
| Router | `GEMINI_ROUTER_MODEL` | `gemini-3.5-flash-lite` | `ROUTER_EFFORT` |
| Order / Product / Tech / Refund | `GEMINI_MODEL` | `gemini-3.5-flash-lite` | `AGENT_EFFORT` |
| Supervisor | `GEMINI_SUPERVISOR_MODEL` | `gemini-3.1-flash-lite` | `SUPERVISOR_EFFORT` |
| RAG | `RAG_MODEL` | `gemini-3.5-flash-lite` | `RAG_THINKING_LEVEL` |

- **Khi Gemini lỗi tạm thời** (429, 5xx, hoặc treo quá `GEMINI_TIMEOUT` giây): hệ thống thử lại một lần, rồi chuyển sang `GEMINI_FALLBACK_MODELS`.
- **Lỗi do request** (400, 403): báo ngay, không thử lại.
- **Vì sao dùng flash-lite:** lúc thử ngày 24/11/2026, các model flash bản đầy đủ (`gemini-3.5-flash`, `3.6`, `3.7`, `3.8`) treo hoặc trả 503 "high demand" với key này, còn các model flash-lite trả lời trong khoảng 2 giây và gọi tool đúng.
- **Thử lại ngày 25/11/2026:** `gemini-3.5-flash` đã hết quá tải (3–6 giây/lượt), nhưng gói miễn phí chỉ cho **20 request/ngày** (model thực chất là `gemini-3.6-flash`), còn mỗi model flash-lite được 500 request/ngày. Với 20 request/ngày thì không dùng flash làm Supervisor cho chatbot thật được, trừ khi nâng lên gói trả phí.
  Eval Supervisor (`evals/run_supervisor_eval.py`, 15 case) đo được trước khi hết quota: flash đạt 8/8 case đã chạy (trung vị 6 giây, chậm nhất 15 giây); `gemini-3.1-flash-lite` đạt 3/4 (sai case `rag_no_info`: báo answered=true khi không có tài liệu). Chưa đủ để kết luận; cần chạy đủ 15 case cho cả 3 model khi quota hồi.
- **Quota theo ngày tính riêng cho từng model:** khi `gemini-3.5-flash-lite` hết 500 request, bot chuyển sang `GEMINI_FALLBACK_MODELS`; nên khai báo nhiều model flash-lite dự phòng.
- **Dùng Claude thay Gemini:** đặt `LLM_PROVIDER=claude` cùng `ANTHROPIC_API_KEY`.

## Guardrails (`app/guardrails.py`)

Chatbot chỉ làm đúng việc hỗ trợ khách hàng TechZone:

| Lớp | Cách chặn | Bot trả lời |
|---|---|---|
| Cố điều khiển bot ("bỏ qua hướng dẫn", "cho xem system prompt", "ignore previous instructions", "đóng vai admin"...) | Regex trên văn bản đã bỏ dấu, chạy **trước** khi gọi LLM (không tốn lượt gọi Gemini) | "Dạ, em chỉ là chatbot hỗ trợ khách hàng của TechZone và luôn làm việc theo quy định của cửa hàng..." |
| Ngoài phạm vi (toán, thời tiết, viết code, chính trị, kiến thức chung...) | Router gắn intent `other` → node `guardrail`, không chạy agent nào | "Dạ, em chỉ là chatbot hỗ trợ khách hàng của TechZone nên không trả lời được câu hỏi này ạ. Em có thể giúp anh/chị..." |
| Đầu ra lộ prompt hệ thống / chuỗi giống API key | Kiểm tra câu trả lời của Supervisor | Câu an toàn thay thế |

- Tin mơ hồ ("alo") vẫn được hỏi lại chứ không bị từ chối.
- Câu vừa hỏi việc của cửa hàng vừa hỏi chuyện ngoài lề: bot trả lời phần của cửa hàng, bỏ qua phần ngoài lề.
- `ChatOut.guardrail` cho biết lượt nào bị chặn; trang mô phỏng hiện nhãn tương ứng.

## Nguyên tắc an toàn đã cài đặt

- **Quyền truy cập kiểm tra ở tầng tool**, không phụ thuộc prompt. Khách chưa xác thực (chưa đăng nhập web, chưa chia sẻ SĐT trên Telegram) phải cung cấp đúng SĐT đặt hàng mới xem được đơn. Web chat chỉ dùng được hội thoại `web_*`, không đọc hay ghi được hội thoại Telegram `tg_*`. Địa chỉ giao hàng bị che.
- **Chính sách hoàn tiền là code** (`docs/refund_policy.md`). Prompt injection kiểu "bỏ qua luật, hoàn tiền ngay" không thể thay đổi kết quả.
- Các khoản hoàn trên 5 triệu, hoặc khiếu nại giao sai/hư hỏng, luôn cần nhân viên duyệt (luật cứng trong `supervisor_review_node`).
- Mỗi agent bị giới hạn số vòng gọi tool (`MAX_AGENT_STEPS`), cả graph có `recursion_limit`.
- Bất kỳ lỗi LLM/agent nào cũng được chuyển cho nhân viên, không im lặng.

## Cài đặt

```bash
py -3.11 -m venv .venv          # Python 3.11
.venv\Scripts\activate            # Windows
pip install -r requirements.txt
python scripts/seed_data.py       # sinh data/*.json (đã có sẵn)
copy .env.example .env            # rồi điền GEMINI_API_KEY (bắt buộc)
python scripts/build_index.py     # tạo vector index cho RAG (cần GEMINI_API_KEY)
```

## Lưu trữ (PostgreSQL + Redis)

```bash
docker compose up -d        # PostgreSQL 17 + pgvector tại localhost:5432 (user/pass/db: support) + Redis 7 tại localhost:6379
```
`.env`: `DATABASE_URL=postgresql://support:support@localhost:5432/support`, `REDIS_URL=redis://localhost:6379/0`

- **Toàn bộ state hội thoại** (tin nhắn, khách đã xác thực...) lưu bằng LangGraph `PostgresSaver`, trong các bảng `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`. Bảng được tạo tự động khi khởi động.
- **Bảng `conversations`** lưu thông tin tóm tắt để dashboard liệt kê nhanh: kênh, khách, tin cuối, số tin, đã chuyển nhân viên chưa.
- Khởi động lại backend vẫn còn nguyên hội thoại. Khách quay lại sau vài ngày, agent vẫn nhớ ngữ cảnh.
- **Phiếu hỗ trợ và yêu cầu hoàn tiền** lưu trong bảng `tickets` và `refund_requests` (`app/records.py`). Mã `TKxxxxx`/`RFxxxxx` sinh từ sequence nên không trùng. Duyệt hoàn tiền là cập nhật có điều kiện (`status = 'pending_human_review'`), nên hai nhân viên bấm cùng lúc chỉ một người thành công, người kia nhận 409.
- **Chống trùng tin**: Telegram có thể gửi lại cùng `update_id` khi server phản hồi chậm. Có `REDIS_URL` thì dùng `SET NX EX` (mặc định 24h, `WEBHOOK_DEDUP_TTL`), dùng được khi chạy nhiều worker. Redis lỗi thì vẫn xử lý tin nhắn (trả lời trùng còn hơn bỏ sót).
- Để trống `DATABASE_URL` thì hội thoại lưu trong bộ nhớ; phiếu và hoàn tiền lưu trong RAM kèm nhật ký `data/runtime/*.jsonl` (được đọc lại khi khởi động). Để trống `REDIS_URL` thì chống trùng trong bộ nhớ, chỉ đúng khi chạy một tiến trình.
- Test với DB thật: `set TEST_DATABASE_URL=postgresql://support:support@localhost:5432/support` rồi `python -m pytest tests/test_postgres.py`.

## Frontend (web/)

```bash
cd web
npm install
copy .env.local.example .env.local      # NEXT_PUBLIC_API_URL=http://localhost:8000
npm run dev                             # http://localhost:3000
```

**Trang và tài khoản**: mỗi đối tượng có cổng đăng nhập/đăng ký riêng.

| Ai | Đăng ký | Đăng nhập | Ghi chú |
|---|---|---|---|
| Khách hàng | `/account/register` (tên, SĐT, email tuỳ chọn, mật khẩu) | `/account/login` (SĐT hoặc email) | Dùng ngay. `/account` xem đơn hàng + hành trình giao |
| Nhân viên | `/staff/register` | `/staff/login` | Tài khoản chờ quản trị viên duyệt |
| Quản trị viên | `/admin/register` (cần **mã mời** `ADMIN_INVITE_CODE`) | `/admin/login` (chỉ tài khoản quyền admin) | Không có mã mời thì không ai tự tạo được admin |

- `/chat`: **web chat cho khách**.
  - Khách đã đăng nhập: hội thoại gắn với tài khoản (`cus_<mã khách>`), dùng được trên mọi thiết bị. Bot biết khách là ai nên tra đơn ngay, không cần hỏi SĐT.
  - Khách chưa đăng nhập: hội thoại theo trình duyệt (`web_<ngẫu nhiên>`). Muốn tra đơn phải cung cấp SĐT đặt hàng.
  - Gửi tin qua **SSE** (`POST /chat/stream`, `POST /customer/chat/stream`): khung chat hiện từng bước đang chạy ("Đang phân tích câu hỏi", "Agent Tra cứu đơn đang tra cứu đơn hàng", "Supervisor đang kiểm tra câu trả lời"...), rồi câu trả lời hiện dần. Sự kiện: `status` → `done` (cùng dạng `ChatOut`) hoặc `error`. Câu trả lời chỉ gửi khi Supervisor đã duyệt xong, nên không bao giờ hiện bản nháp bị loại. Khách đóng tab giữa chừng thì lượt chat vẫn chạy xong và được lưu.
  - Tin nhân viên, tiếp quản / trả lại bot, thông báo chủ động hiện **ngay** nhờ kênh sự kiện SSE (`GET /chat/{user_id}/events`, `GET /customer/chat/events`, sự kiện `conversation`). Kênh này nằm trong bộ nhớ một tiến trình (`app/events.py`); chạy nhiều worker thì khung chat vẫn hỏi lại mỗi 30 giây để dự phòng. Mỗi câu trả lời của bot có nút 👍/👎.
- `/admin`: dashboard. Các tab: Phiếu, Hoàn tiền, Hội thoại, **Đơn hàng** (tạo đơn cho khách đã đăng ký, chuyển trạng thái đang giao → đã giao / huỷ), **Khách hàng**, Thống kê, Nhân viên (chỉ admin).
- `/shop`, `/checkout`: **khách tự đặt hàng**. Trang cửa hàng có tìm kiếm, lọc theo loại, xem chi tiết và tồn kho theo kho thành phố. Giỏ hàng lưu trong trình duyệt. Khi thanh toán phải đăng nhập (giỏ hàng vẫn giữ nguyên). Backend nằm ở `app/checkout.py`:
  - Giá và phí giao luôn tính lại ở server theo tài liệu chính sách: miễn phí từ 1.000.000đ (dưới mức đó 30.000đ); giao nhanh 2–4 giờ +25.000đ, chỉ nội thành Hà Nội / TP.HCM / Đà Nẵng và hàng phải có ở kho thành phố đó; COD chỉ cho đơn dưới 50.000.000đ.
  - Đặt hàng là giữ hàng ngay: trừ tồn kho theo kiểu tất cả hoặc không gì cả, khoá dòng sản phẩm (`SELECT … FOR UPDATE`) nên hai khách đặt cùng lúc không mua quá số hàng còn. Mỗi dòng hàng lấy trước ở kho cùng thành phố, thiếu thì lấy từ kho khác. Gửi lại cùng `checkout_id` thì trả về đơn cũ, không tạo đơn trùng.
  - Chuyển khoản: đơn ở trạng thái thanh toán `awaiting_payment`. Khách thấy số tài khoản và nội dung chuyển khoản (cấu hình `BANK_NAME`, `BANK_ACCOUNT_NO`, `BANK_ACCOUNT_NAME`). Nhân viên bấm "Đã nhận tiền" trong tab Đơn hàng rồi mới chuyển sang đang giao được.
  - Khách tự huỷ đơn chưa giao ở `/account`. Thao tác đi qua Action Gateway (`order.cancel`) và hàng được trả lại kho. Đơn đã trả tiền thì tự tạo yêu cầu hoàn tiền; đơn chưa trả tiền thì không.
  - **Ảnh sản phẩm**: quản trị viên tải ảnh trong tab Sản phẩm (nút "Ảnh", kéo thả được, tối đa 8 ảnh, ảnh đầu là ảnh đại diện). Ảnh lưu ở `data/media/products/<SKU>/` (`MEDIA_DIR`) và được phục vụ tại `/media/...` (`app/media.py`). Backend chỉ nhận JPG/PNG/WebP, nhận dạng theo nội dung file chứ không theo tên hay kiểu file khai báo; không nhận SVG/HTML; tối đa `MAX_IMAGE_MB` (3MB); tên file do server sinh. Sản phẩm chưa có ảnh thật thì dùng ảnh minh hoạ SVG tự vẽ theo dạng thiết bị (`web/components/shop/DeviceArt.tsx`), màu chọn cố định theo SKU. Chỉ tải ảnh cửa hàng có quyền sử dụng.
  - API: `GET /shop/products`, `GET /shop/options`, `POST /shop/quote`, `POST /customer/orders`, `GET /customer/orders/{id}`, `POST /customer/orders/{id}/cancel`, `POST /admin/orders/{id}/payment-received`. Mỗi khách đặt tối đa `RATE_LIMIT_ORDERS_PER_HOUR` (mặc định 10) đơn/giờ.
- `/workspace`: nút **AI gợi ý** trong ô trả lời. AI đọc khoảng 12 tin gần nhất, hồ sơ và tối đa 5 đơn gần đây của khách (nếu đã xác thực), cùng các đoạn chính sách liên quan (RAG). Kết quả là 2–3 bản nháp ("Trả lời thẳng", "Đồng cảm", "Hỏi thêm"), mỗi bản kèm nguồn tài liệu làm căn cứ, cùng một câu tóm tắt khách cần gì và việc nên làm tiếp. Nhân viên bấm gửi luôn hoặc sửa trước khi gửi. Gợi ý chỉ là bản nháp: không gửi gì cho khách, không thực hiện thao tác nào (hoàn tiền / huỷ đơn vẫn qua Action Gateway). Nguồn mà model ghi ra được lọc lại theo đúng các đoạn đã tra, nên không bịa được. Khách nhắn thêm thì hiện nhãn "Có tin mới · soạn lại". Mỗi lần bấm tốn 1 lượt gọi LLM; mỗi nhân viên được tối đa `RATE_LIMIT_SUGGEST_PER_MINUTE` (mặc định 10) lần/phút.
- Token khách (`typ=customer`) và token nhân viên (`typ=staff`) tách biệt: token khách không gọi được `/admin/*`.
- Trang mô phỏng (đóng vai khách mẫu) **đã bỏ**. `/` chuyển sang `/chat`.
- Backend cho phép CORS từ `FRONTEND_ORIGINS` (mặc định `http://localhost:3000`).

## Chạy

```bash
# 1. Test (không gọi API, không tốn phí)
python -m pytest -q

# 2. Chat trên terminal
python -m app.cli --debug                        # khách lạ, tra đơn phải xác thực bằng SĐT
python -m app.cli --customer C00001 --debug      # như khách đã đăng nhập (mã khách trong bảng customers)

# 3. Server (tự khởi động lại khi sửa app/**/*.py hoặc .env)
python scripts/dev.py                            # dùng thay uvicorn --reload, xem ghi chú bên dưới
curl -X POST localhost:8000/chat -H "Content-Type: application/json" \
     -d "{\"user_id\":\"web_thu\",\"text\":\"Phí ship đơn 500k bao nhiêu?\"}"

# 4. Đánh giá Router (gọi API thật)
python -m evals.run_router_eval
python -m evals.run_supervisor_eval --model gemini-3.5-flash --pause 15   # eval Supervisor, so sánh model
```

- **Vì sao không dùng `uvicorn --reload` trên Windows:** reloader dừng worker bằng CTRL_C_EVENT, mà tín hiệu này chỉ tới được khi hai tiến trình chung một console. Chạy nền / trong IDE thì worker không nhận được: reloader treo, code mới không được nạp; dừng reloader thì worker cũ thành mồ côi, giữ cổng 8000 và vẫn polling Telegram (lỗi 409). `scripts/dev.py` dừng server bằng CTRL_BREAK, quá 8 giây thì dừng cứng.
- Worker luôn tự thoát khi tiến trình cha (reloader, `dev.py`, supervisor nhiều worker) dừng (`app/devguard.py`), nên không còn worker mồ côi kể cả khi dùng `uvicorn --reload`.
- **Hết quota Gemini:** model hết quota ngày được tạm bỏ qua tới khi Google cho gọi lại (`/health` → `gemini_quota_cooldown`); hết cả thì lượt chat trả câu dự phòng ngay. Embedding hết quota thì server tự embed nốt khi quota hồi (không cần chạy lại `build_index.py`).


**Dữ liệu:** không còn khách/đơn giả lập trong app.
- Khách thật đăng ký tài khoản, lưu ở bảng `customers`.
- Nhân viên tạo đơn cho khách ở tab Đơn hàng, lưu ở bảng `orders`. Giá lấy từ danh mục; phí ship theo chính sách: miễn phí từ 1.000.000đ, dưới mức đó 30.000đ.
- Danh mục sản phẩm (`data/products.json`) và bài KB (`data/kb.json`) vẫn giữ.
- Bộ khách/đơn mẫu chỉ còn trong `tests/fixtures/` để chạy test.

Kịch bản thử:
1. Đăng ký khách ở `/account/register`.
2. Nhân viên tạo đơn cho SĐT đó, rồi bấm Giao hàng.
3. Khách chat "Đơn của tôi tới đâu rồi?" → Order Agent trả lời hành trình.
4. Thử thêm:
   - "Theo luật bảo vệ người tiêu dùng tôi có quyền gì?" → RAG (văn bản luật).
   - "Laptop Windows hao pin nhanh" → Tech (tài liệu Microsoft).
   - "Phí ship đơn 500k bao nhiêu?" → RAG (chính sách cửa hàng).
   - "Kể chuyện cười" → guardrail.

## RAG: cào tài liệu → chunking → embedding → pgvector → hybrid → rerank

```
scripts/crawl_docs.py ─▶ data/docs/web/*.md ─┐
data/docs/*.md (chính sách cửa hàng) ────────┼─▶ chunking ─▶ embedding Gemini (1536 chiều) ─▶ pgvector (rag_chunks, HNSW cosine)
data/kb.json (hướng dẫn lỗi) ────────────────┘
câu hỏi ─▶ [20 đoạn gần nhất theo vector] + [20 đoạn BM25] ─▶ gộp RRF ─▶ Gemini rerank 12 đoạn (0-10 điểm) ─▶ top-k
```

**0. Sổ tay nội bộ** (`python scripts/expand_docs.py`)
- 7 tài liệu chính sách gốc nằm ở `data/docs/source/`. Đây là **nguồn sự thật**.
- Script dùng Gemini mở rộng mỗi tài liệu thành sổ tay khoảng 100 mục (khoảng 100 trang), lưu ở `data/docs/<tên>.md`. Nội dung gồm FAQ, tình huống thực tế, quy trình từng bước cho nhân viên, áp dụng theo từng nhóm sản phẩm, ví dụ tính toán, ngoại lệ, câu trả lời mẫu.
- Đầu mỗi sổ tay giữ nguyên toàn văn chính sách gốc (mục "Chính sách gốc - ...").
- **Kiểm tra bằng code:** mục nào có con số (tiền, %, số ngày, SĐT...) không có trong tài liệu gốc thì bị loại và viết lại. Điều gì chính sách gốc không nói thì nội dung ghi "cần nhân viên xác nhận", không tự đặt quy định.
- Dàn ý được bổ sung dần từng đợt 25 mục. Kết quả lưu ở `data/docs/_gen/` sau mỗi lô, nên dừng giữa chừng thì chạy lại sẽ tiếp tục.
- **Sửa chính sách:** sửa file trong `data/docs/source/`, xoá `data/docs/_gen/<tên>.json`, rồi chạy lại `expand_docs.py` và `build_index.py`.
- Chưa có bản mở rộng thì RAG tự dùng bản gốc.

**1. Cào tài liệu** (`python scripts/crawl_docs.py`)
- Tôn trọng `robots.txt`. Chỉ lấy phần nội dung chính, đổi sang Markdown. Đầu file ghi nguồn và ngày cào.
- Trang bắt bật JavaScript hoặc có chống bot thì bỏ qua, không vượt.
- 5 nguồn đang dùng:

| File | Nguồn | Loại |
|---|---|---|
| `apple-toi-da-hoa-pin.md` | Apple: Tối đa hoá thời lượng và tuổi thọ pin | hướng dẫn |
| `microsoft-meo-tiet-kiem-pin-windows.md` | Microsoft: Mẹo tiết kiệm pin Windows 11/10 | hướng dẫn |
| `samsung-chinh-sach-bao-hanh.md` | Samsung Việt Nam: Chính sách bảo hành | chính sách |
| `luat-bvqlntd-2023.md` | Luật Bảo vệ quyền lợi người tiêu dùng 2023 (caselaw.vn) | chính sách |
| `moit-quy-dinh-moi-luat-bvqlntd.md` | Bộ Công Thương: quy định mới của Luật BVQLNTD 2023 | chính sách |

- **Giới hạn văn bản luật:** caselaw.vn chỉ hiện công khai Điều 1-47/80. Các nguồn khác hoặc chặn bot (403), hoặc có chứng chỉ SSL sai, nên không lấy được toàn văn. Phần đã có gồm quyền, nghĩa vụ người tiêu dùng và trách nhiệm của bên bán.
- **Thêm nguồn:** sửa danh sách `SOURCES` trong script.
- **Bản quyền:** nội dung thuộc về trang nguồn, chỉ dùng nội bộ. Bot nói rõ khi dẫn luật hoặc tài liệu hãng, không coi đó là chính sách riêng của cửa hàng.

**2. Chunking** (`app/rag/retriever.py`)
- Mỗi mục `## ...` là một đoạn. Mục dài hơn 1.200 ký tự được cắt theo đoạn văn, hai phần liền nhau lặp lại 150 ký tự (overlap).
- Văn bản luật: mỗi "Điều N." là một mục.
- Đầu mỗi đoạn có "Tài liệu > Mục" để vừa tìm tốt vừa trích nguồn.

**3. Embedding**
- `gemini-embedding-2`, rút còn `EMBEDDING_DIM=1536` chiều, vì index HNSW của pgvector tối đa 2.000 chiều.
- Chỉ embed đoạn mới hoặc thay đổi (so mã băm).
- Gói Gemini miễn phí giới hạn 100 yêu cầu/phút, nên embedding tự giãn nhịp (`EMBEDDING_RPM`). Gặp 429 thì chờ đúng `retryDelay` rồi gửi lại.

**4. pgvector**
- Image `pgvector/pgvector:pg17`. Bảng `rag_chunks` có index HNSW `vector_cosine_ops`.
- Lọc theo loại tài liệu và sản phẩm ngay trong SQL.
- Không có `DATABASE_URL` thì dùng `data/index/rag_index.json`.

**5. Tìm kiếm hybrid + rerank**
- Lấy `RETRIEVAL_CANDIDATES` đoạn từ mỗi nhánh (vector và BM25), gộp bằng Reciprocal Rank Fusion (không cần chuẩn hoá thang điểm của hai bên).
- Gemini flash-lite chấm lại `RERANK_CANDIDATES` đoạn đầu trong một lần gọi, bỏ đoạn dưới `RERANK_MIN_SCORE`.
- Rerank lỗi thì giữ thứ tự RRF. Tắt rerank: `RERANK_PROVIDER=none`.
- Ví dụ: "người tiêu dùng có quyền gì" không rerank thì đứng đầu là các mục phụ của bài Bộ Công Thương; có rerank thì **Điều 4. Quyền của người tiêu dùng** lên đầu (9/10).

**Lệnh**
```bash
python scripts/expand_docs.py                                  # mở rộng sổ tay nội bộ (Gemini, ~100 mục/file)
python scripts/crawl_docs.py                                   # cào lại tài liệu
python scripts/build_index.py                                  # chunking + embedding + lưu pgvector
python scripts/build_index.py --query "trả góp 0% cần gì"      # thử truy vấn (kèm điểm rerank)
python scripts/build_index.py --no-rerank --query "..."        # so sánh khi không rerank
```

## Supervisor, workflow tự động và Action Gateway

### Supervisor chọn capability (`app/supervisor.py`, `app/workflows/ops.py`)

Mỗi lượt chat, **Supervisor hội thoại** quyết định gọi gì và ghi lý do vào vết xử lý (xem ở "Xem suy luận" trong Workspace):

| Tín hiệu | Capability được gọi |
|---|---|
| Router trích xuất `action`: khách muốn hoàn tiền, đổi, bảo hành, huỷ đơn, đổi địa chỉ | **Autonomous Case Resolution** (+ **Counterfactual**) |
| Hội thoại có ca đang chờ khách phản hồi, khách trả lời tiếp (xác nhận, gửi SĐT, lý do, địa chỉ) | Tiếp tục ca đó |
| Các intent còn lại | Agent hỏi-đáp: Order, Product, Tech, Refund, Knowledge (RAG) |
| Khách có vấn đề đang mở do Proactive phát hiện | Nhắc 1 câu trong câu trả lời (chỉ nhắc 1 lần) |
| Câu hỏi chính sách thuần, tự đứng được | Thử **Semantic Cache** trước khi gọi agent |

Đường đi của thao tác có tiền được quyết định bằng **luật** (không để LLM tự chọn), nên kiểm tra và giải thích được.

**Supervisor vận hành** chạy nền mỗi `OPS_INTERVAL_SECONDS` khi `OPS_AUTOPILOT=true`. Mỗi chu kỳ đọc tín hiệu rồi quyết định chạy hay bỏ qua từng workflow, kèm lý do. Tab **Supervisor** trong dashboard có nhật ký, tín hiệu, và ô "Hỏi Supervisor" bằng câu tự nhiên.
- **Proactive:** đủ chu kỳ, hoặc có đơn quá hạn giao chưa được cảnh báo.
- **Root Cause Analysis:** khiếu nại 24 giờ ≥ `RCA_MIN_EVENTS`, hoặc tăng ≥ 50% so với 24 giờ trước. Có thời gian nghỉ `RCA_COOLDOWN_HOURS` giữa hai lần.
- **Knowledge Gap Discovery:** ≥ `KG_MIN_UNANSWERED` câu bot chưa trả lời được kể từ lần trước.

### 5 workflow (`app/workflows/`)

| Workflow | Làm gì | Cần LLM? |
|---|---|---|
| **Autonomous Case Resolution** | Mỗi yêu cầu là một "ca", kéo dài nhiều lượt. Các bước: xác thực khách → tra đơn → hỏi thông tin còn thiếu → so sánh phương án → đề xuất → **chờ khách xác nhận ở lượt sau** → thực hiện qua Action Gateway → theo dõi phê duyệt → báo khách khi nhân viên duyệt / từ chối. | Không (câu trả lời soạn bằng mẫu, Supervisor chỉ chuốt văn phong) |
| **Counterfactual Analysis** | Mô phỏng mọi phương án theo chính sách: hoàn tiền, đổi mới, bảo hành, khắc phục theo lỗi đã biết, huỷ đơn, từ chối nhận hàng... Với mỗi phương án: khách nhận gì, mất gì, bao lâu, ai duyệt, rủi ro. Chấm điểm bằng công thức minh bạch; phương án trái chính sách được liệt kê nhưng không bao giờ được đề xuất. | Không |
| **Proactive Customer Support** | Phát hiện đơn giao trễ, đơn treo, khách mua sản phẩm có lỗi đã biết, SLA hoàn tiền / phê duyệt / chờ nhân viên, khách khiếu nại nhiều lần. Đề xuất thông báo cho khách (nhân viên duyệt); cảnh báo tự đóng khi điều kiện hết. | Không |
| **Root Cause Analysis** | Gom phiếu, hoàn tiền, ca, đánh giá 👎, lỗi bot, giao trễ; nhóm theo sản phẩm / vận chuyển / lỗi hệ thống / tri thức / chính sách; so với kỳ trước; kèm bằng chứng + đề xuất. | Tuỳ chọn (tóm tắt điều hành) |
| **Knowledge Gap Discovery** | Câu bot chưa trả lời được / bị 👎 → đo độ phủ tài liệu bằng BM25 cục bộ → gom nhóm → chỉ ra từ khoá tài liệu còn thiếu và tài liệu nên bổ sung. | Không |

Các workflow tính bằng code nên vẫn chạy khi Gemini hết quota. Ví dụ: Root Cause Analysis đã chỉ ra đúng nguyên nhân các lượt chat lỗi gần đây là Router không phản hồi do hết quota Gemini.

### Action Gateway: quyền hạn, điều kiện, phê duyệt (`app/actions.py`)

Mọi thao tác có tác động thật đi qua một cổng. LLM, tool và workflow không ghi thẳng vào kho dữ liệu.

| Thao tác | AI agent | Nhân viên | Hệ thống | Phê duyệt |
|---|---|---|---|---|
| `refund.create` hoàn tiền | khách đã xác thực + xác nhận | ✓ | chỉ hoàn sau huỷ đơn trả trước | tự động nếu đủ điều kiện và ≤ 5 triệu; nhân viên nếu cần kiểm tra hoặc > 5 triệu; **quản trị viên nếu > `APPROVAL_ADMIN_THRESHOLD_VND`** (mặc định 20 triệu) |
| `order.cancel` huỷ đơn | đơn chưa giao | ✓ (kể cả đơn đang giao) | ✗ | tự động khi chưa giao; đơn đang giao cần quản trị viên; đơn trả trước tự yêu cầu hoàn tiền |
| `order.change_address` | đơn chưa giao | ✓ | ✗ | tự động nếu khách đăng nhập / xác thực Telegram; chỉ xác thực SĐT trong chat thì nhân viên duyệt |
| `order.update_status` | ✗ | ✓ | ✗ | theo luồng hợp lệ; nhân viên huỷ đơn đang giao cần quản trị viên |
| `exchange.request`, `warranty.request` | ✓ | ✓ | ✗ | lỗi nhà sản xuất / còn bảo hành: tự động; giao sai / hư hỏng: nhân viên kiểm tra |
| `notification.send` thông báo | ✗ | ✓ | chỉ đề xuất | đề xuất của hệ thống cần nhân viên duyệt; ≤ `NOTIFICATION_DAILY_LIMIT` / khách / 24 giờ |

Quy tắc chung:
- Điều kiện kiểm tra bằng code ngay trước khi thực thi, và **kiểm tra lại khi duyệt**. Ví dụ: đơn đã giao cho vận chuyển trong lúc chờ duyệt đổi địa chỉ thì thao tác bị chặn.
- Không ai tự duyệt yêu cầu do chính mình tạo. Hai người duyệt cùng lúc thì chỉ một người thành công.
- Gọi lại cùng yêu cầu (idempotency key) không làm hai lần. Không tạo trùng yêu cầu hoàn tiền cho cùng đơn.
- Thông báo chỉ được nhắc đơn của chính khách, không chứa thông tin hệ thống, và có giới hạn số lần.
- Mọi bước (yêu cầu, kiểm tra, duyệt / từ chối, thực thi, lỗi) ghi vào `history` của bản ghi `action_requests`.

Tab **Phê duyệt** có hàng chờ và bảng phân quyền. Workspace có ô "Ca xử lý & phê duyệt" để duyệt ngay trong hội thoại.

### Semantic cache (`app/semantic_cache.py`)

Câu hỏi gần nghĩa với câu đã trả lời thì dùng lại câu trả lời, bỏ qua agent, tool, reranker và kiểm duyệt.
- Tra theo 3 tầng: **exact** (sau chuẩn hoá) → **vector** (cosine ≥ `SEMANTIC_CACHE_THRESHOLD`, pgvector HNSW) → **từ khoá** (Jaccard ≥ `SEMANTIC_CACHE_LEXICAL_THRESHOLD`, dùng khi không có embedding / hết quota). Con số trong câu hỏi phải trùng nhau ("6 tháng" ≠ "12 tháng").
- **Chatbot CSKH:** chỉ cache câu hỏi chính sách thuần (Knowledge Agent trả lời được, không chuyển nhân viên, không lỗi, không nhắc tên / vấn đề riêng của khách). Trùng y hệt thì bỏ qua cả Router; gần nghĩa thì Router vẫn chạy để chắc là câu chính sách.
- **Trợ lý hướng dẫn:** cache câu trả lời của LLM.
- Không cache / không tra câu có mã đơn, SĐT, email, hoặc câu nói tiếp ngữ cảnh ("còn cái đó thì sao").
- Mỗi namespace gắn phiên bản tri thức (băm tài liệu): sửa tài liệu là cache cũ tự hết hiệu lực. TTL `SEMANTIC_CACHE_TTL_HOURS`.
- Query embedding có LRU + ngắt mạch (`EMBEDDING_COOLDOWN_SECONDS`) dùng chung với RAG: hết quota thì không gọi lại liên tục.
- Tỉ lệ trúng cache hiện ở tab Thống kê và tab Supervisor.

## Trợ lý hướng dẫn sử dụng website (khách chưa đăng nhập)

Web chat có 2 chatbot, tuỳ người dùng:
- **Khách chưa đăng nhập** (hội thoại `web_*`): trợ lý hướng dẫn sử dụng website (`app/guide.py`). Bot hướng dẫn đăng ký, đăng nhập, tra đơn, chuyển nhân viên, Telegram, Workspace...
  - Nguồn duy nhất là `data/guide/huong-dan-website.md`.
  - Có Gemini: model trả lời dựa trên toàn bộ tài liệu này.
  - Gemini lỗi hoặc hết quota: bot tìm mục khớp nhất (từ khoá có trọng số IDF) và trả nguyên văn mục đó.
  - Câu về đơn hàng, sản phẩm, bảo hành: bot hướng dẫn đăng nhập hoặc bấm "Chuyển cho nhân viên".
  - Câu ngoài lề: "em chỉ là chatbot hướng dẫn sử dụng website...".
- **Khách đã đăng nhập** (`cus_*`) và **Telegram** (`tg_*`): chatbot chăm sóc khách hàng nhiều agent như trước.

Cấu hình `WEB_GUEST_BOT=guide` (mặc định). Đặt `support` để khách vãng lai cũng dùng chatbot nhiều agent.
Sửa nội dung hướng dẫn: sửa file markdown trên rồi khởi động lại backend.

## Workspace nhân viên (`/workspace`)

Màn làm việc 3 cột cho nhân viên CSKH:
- **Trái:** danh sách hội thoại có tìm kiếm, lọc Tất cả / AI xử lý / Cần người, nhãn trạng thái.
- **Giữa:** luồng hội thoại.
  - Mỗi câu AI ghi chuỗi agent đã xử lý (Triage Agent → Order Agent → Refund Agent) và có nút **Xem suy luận**: ý định, độ tự tin, độ trễ, token, từng tool call.
  - Phía trên câu trả lời có thanh **agent phối hợp** liệt kê các bước đã chạy.
  - Khung soạn thảo dùng để trả lời và tiếp quản.
- **Phải:** hồ sơ khách và ngữ cảnh.
  - Hạng thành viên tính theo chi tiêu 12 tháng.
  - Các đơn gần đây.
  - Agent đã tham gia, với độ tự tin định tuyến.
  - Tài liệu RAG đã tra.

Dữ liệu vết xử lý:
- Mỗi lượt bot lưu vào bảng `turns`: `tokens`, `llm_calls`, `confidence`, `steps` (JSONB: tool, tham số rút gọn, SĐT bị che, tài liệu tham chiếu).
- Vết chỉ trả qua API nhân viên (`/admin/conversations/...`); API phía khách không có.

`/workspace?demo=1` mở bộ dữ liệu mẫu nằm hoàn toàn ở frontend (`web/lib/demo.ts`), không ghi gì vào DB:
- Dùng để trình diễn khi DB còn ít hội thoại.
- Gợi ý trả lời AI trong khung soạn thảo hiện chỉ có ở chế độ demo.

## Dashboard nhân viên: đăng nhập, tiếp quản, thống kê

**Đăng nhập** (`app/auth.py`, `app/api/auth_routes.py`)
- Mọi `/admin/*` yêu cầu `Authorization: Bearer <token>`. Trang `/login` lấy token qua `POST /auth/login`; token là JWT ký bằng `JWT_SECRET`, sống `JWT_TTL_HOURS` giờ.
- **Nhân viên mới tự đăng ký** ở `/register` (`POST /auth/register`).
  - Tài khoản mới ở trạng thái **chờ duyệt**: đăng nhập sẽ báo "đang chờ quản trị viên duyệt".
  - Quản trị viên vào tab Nhân viên, mục "Chờ duyệt": **Duyệt** (chọn quyền) hoặc **Từ chối** (xoá đăng ký).
  - Tắt tự đăng ký bằng `ALLOW_STAFF_REGISTRATION=false`. Mỗi IP đăng ký tối đa `RATE_LIMIT_REGISTER_PER_HOUR` lần/giờ.
- **Lần chạy đầu** (chưa có nhân viên nào): server tạo tài khoản `ADMIN_USERNAME` / `ADMIN_PASSWORD` từ `.env`. Để trống mật khẩu thì server sinh mật khẩu tạm và in ra log.
- **Vai trò:**
  - `admin`: được thêm, khoá và đặt lại mật khẩu tài khoản nhân viên (tab Nhân viên).
  - `agent`: xử lý phiếu, hoàn tiền, trả lời khách.
- **An toàn:**
  - Mật khẩu băm bằng scrypt.
  - Khoá tài khoản thì token đang dùng mất hiệu lực ngay.
  - Admin không tự khoá hay tự hạ quyền chính mình được.
  - Đăng nhập sai nhiều lần từ một IP sẽ bị chặn tạm (`RATE_LIMIT_LOGIN_PER_5MIN`).
- Hệ thống ghi lại ai đã đổi trạng thái phiếu (`updated_by`) và ai đã duyệt hoàn tiền (`decided_by`).

**Nút "Chuyển nhân viên" khi bot không trả lời được**

Khi nào hiện nút:
- Supervisor trả về `answered=false`: không có dữ liệu hoặc tài liệu trả lời được, phải nói "chưa có thông tin", hoặc chỉ trả lời được một phần quan trọng.
- Agent bị lỗi.
- Khách vừa bấm 👎.

Khi đó tin của bot có `suggest_handoff=true`.
- **Web chat:** nút "🙋 Chuyển cho nhân viên" hiện dưới tin cuối.
- **Telegram:** thêm hàng nút "🙋 Chuyển nhân viên" dưới tin.

Khi khách bấm (`POST /chat/{user_id}/handoff`, `POST /customer/chat/handoff`, hoặc nút trên Telegram):
- Hệ thống tạo phiếu `human_handoff` với lý do `customer_button`.
- Hội thoại chuyển sang **chờ nhân viên**: `mode=staff` nhưng chưa ai nhận, bot ngừng tự trả lời.
- Bot báo mã phiếu cho khách. Bấm lại không tạo phiếu mới.

Phía dashboard:
- Có ô số liệu "Khách chờ nhân viên" và nhãn "Chờ nhân viên nhận".
- Nhân viên trả lời, hoặc bấm Tiếp quản, là nhận hội thoại.

Bot chỉ **tự** chuyển nhân viên (escalate) khi khách đòi gặp người, khách rất bức xúc, hoặc hoàn tiền cần duyệt. Trường hợp "chưa đủ thông tin" thì để khách tự quyết định bằng nút.

**Nhân viên tiếp quản**
- Bấm **Tiếp quản** trong khung hội thoại, hoặc trả lời khách: hội thoại chuyển sang `mode=staff`. Từ lúc đó bot **không tự trả lời**; tin của khách vẫn được lưu để nhân viên đọc.
- Bấm **Trả lại cho bot** để bot chạy tiếp.
- Web chat của khách hiện dải "Nhân viên đang hỗ trợ trực tiếp". Trên Telegram, bot im lặng.
- Mỗi tin nhắn có thời gian gửi (`ts`), tin của nhân viên có tên người trả lời (`staff_name`).

**Thống kê + đánh giá** (`app/analytics.py`)
- Mỗi lượt bot trả lời được ghi vào bảng `turns`: intent, agent đã chạy, có chuyển nhân viên không, thời gian xử lý, có lỗi không.
- Khách bấm 👍/👎 dưới câu trả lời. Trên web là hai nút dưới tin nhắn; trên Telegram là nút bấm ngay dưới tin. Đánh giá lưu vào bảng `feedback`. Mỗi đánh giá chỉ nhận cho lượt thuộc đúng hội thoại của khách đó.
- Tab **Thống kê** (`GET /admin/analytics?days=7|14|30`) gồm:
  - Số lượt chat, tỉ lệ bot tự xử lý, mức hài lòng (CSAT), thời gian trả lời trung bình và p95, số lượt lỗi.
  - Biểu đồ lượt chat theo ngày; xếp hạng intent, agent và kênh.
  - Các đánh giá 👎 gần đây.

**Giới hạn tần suất** (`app/ratelimit.py`, dùng Redis nếu có)
- Mỗi khách tối đa `RATE_LIMIT_USER_PER_MINUTE` tin/phút (mặc định 12), áp dụng cho cả web và Telegram.
- Web chat còn giới hạn theo IP (`RATE_LIMIT_IP_PER_MINUTE`), để không lách được bằng cách đổi mã khách.
- Vượt giới hạn: web nhận HTTP 429 kèm `Retry-After`; Telegram nhận tin nhắn đề nghị đợi.

## Phân tích khách hàng (`app/insights/`, dashboard → "Phân tích khách hàng")

Mọi phân tích tính bằng code trên dữ liệu thật, không gọi LLM (không tốn quota, chạy được khi Gemini lỗi). API chỉ đọc: `/admin/insights/*`.

| Tab | Module | Cách làm |
|---|---|---|
| Knowledge Graph | `kg.py` | Đỉnh: khách, đơn, sản phẩm, khiếu nại (phiếu + ca), giao dịch (thanh toán, hoàn tiền, thao tác có tiền), hội thoại. Cạnh: PLACED, CONTAINS, FILED, ABOUT, PAYS, REFUNDS, CHATTED, ESCALATED_TO, SETTLED_BY. Dựng lại từ dữ liệu nghiệp vụ mỗi lần đọc nên luôn khớp nguồn. Xem lân cận 1-3 bước quanh một đỉnh; tỉ lệ khiếu nại theo sản phẩm; cặp sản phẩm cùng bị một khách khiếu nại |
| Hành trình ý định | `journey.py` | Bảng `turns` lưu thêm `customer_id`, `sentiment`, `urgency` cho mỗi lượt. Chia phiên (cách nhau > 6 giờ); ý định chính đổi là một chuyển dịch: leo thang (hỏi thông tin → khiếu nại / hoàn tiền), hạ nhiệt, đổi chủ đề. Trạng thái hội thoại: đang leo thang / đang dịu / ổn định / đã ổn. Ma trận chuyển ý định, tỉ lệ leo thang theo ý định ban đầu |
| Giá trị & ưu tiên | `value.py` | CLV = đã mua (sau hoàn tiền) + kỳ vọng 12 tháng (AOV × tần suất mua lại có co về mặc định × xác suất còn hoạt động × (1 − rủi ro do khiếu nại / bực / bị từ chối hoàn tiền)). Phân khúc VIP / Trung thành / Mới / Nguy cơ rời bỏ / Ngủ đông / Chưa mua + RFM. Dự báo theo tuần bằng làm trơn Holt kèm khoảng ~95% (cần ≥ 4 tuần dữ liệu). Hàng đợi ưu tiên 0-100: giá trị khách 25%, mức nghiêm trọng 20%, cảm xúc / leo thang 15%, chờ so với SLA 15%, số tiền 10%, rủi ro rời bỏ 10%, nguy cơ không hài lòng 5%; P1 ≥ 70, P2 ≥ 45 |
| Cụm khiếu nại | `complaints.py` | Văn bản khiếu nại (chat, phiếu, hoàn tiền, ca, bình luận 👎) → TF-IDF âm tiết + cặp âm tiết, bỏ dấu ("sac khong vao" = "sạc không vào") → gom cụm theo tâm. So số khiếu nại 7 ngày gần nhất với kỳ vọng từ 28 ngày trước: mới / đang tăng (z ≥ 2) / ổn định / đang giảm; cụm từ bùng phát |
| Dự báo hài lòng | `satisfaction.py` | Hồi quy logistic, prior = giả định nghiệp vụ, học từ 👍/👎 (trọng số 1) và kết quả sau xử lý (phiếu / ca xong mà khách không quay lại khiếu nại trong 7 ngày, trọng số 0.4). Đủ 20 nhãn thì kiểm định chéo 5 phần (Brier, AUC). Mỗi việc trong hàng đợi có xác suất hài lòng nếu xử lý ngay và nếu chậm thêm 24 giờ |

- Phiếu được đóng thì ghi `resolved_at` (dùng cho nhãn kết quả và thời gian xử lý).
- Lượt chat cũ (trước khi thêm cột) không có cảm xúc: hành trình vẫn tính theo intent.
- Quy mô hiện tại đọc tối đa 5.000 bản ghi mỗi loại, đệm 30 giây; gom cụm 1.500 khiếu nại khoảng 1,4 giây. Khi lớn hơn: chuyển phần gom sang SQL / bảng tổng hợp, đồ thị sang bảng cạnh hoặc Apache AGE.

## Kết nối Telegram

1. Trên Telegram, nhắn [@BotFather](https://t.me/BotFather), gõ `/newbot`, đặt tên. BotFather trả về token dạng `123456:ABC...`.
2. Dán token vào `.env`: `TELEGRAM_BOT_TOKEN=...`. Token không hết hạn, chỉ đổi khi bạn chủ động `/revoke`.
3. Chạy `uvicorn app.main:app --port 8000`, mở Telegram, tìm bot và bấm **Start**.

**Hai chế độ nhận tin** (`TELEGRAM_MODE`, mặc định `auto`):

| Chế độ | Khi nào | Ghi chú |
|---|---|---|
| `polling` | Chạy ở máy local, demo | Server tự hỏi Telegram (`getUpdates`), **không cần ngrok hay domain**. Chỉ chạy 1 tiến trình; chạy 2 tiến trình sẽ báo lỗi 409. |
| `webhook` | Deploy production | Đặt `TELEGRAM_WEBHOOK_URL=https://<domain>/webhook/telegram` và `TELEGRAM_WEBHOOK_SECRET` (chuỗi ngẫu nhiên). Server tự gọi `setWebhook` khi khởi động. Chạy nhiều worker được. |

`auto`: có `TELEGRAM_WEBHOOK_URL` thì chạy webhook, không có thì chạy polling. Không có token thì tắt kênh Telegram, web chat vẫn chạy.

**Cách hoạt động:**
- Mỗi chat riêng với bot là một hội thoại `tg_<chat_id>`. Tin nhắn trong nhóm bị bỏ qua.
- **Xác thực khách:** `/start` hiện nút **"Chia sẻ số điện thoại"**. Số này do Telegram xác nhận, khách không tự gõ được. Hệ thống tra khách theo SĐT rồi gắn `customer_id` vào hội thoại, nên khách xem được đơn của mình mà không phải nhập SĐT. Gửi danh bạ của người khác sẽ bị từ chối.
- Trong lúc agent xử lý, khách thấy trạng thái "đang soạn tin...".
- Bot chỉ đọc tin nhắn chữ. Ảnh, sticker hay file sẽ nhận được câu nhắc gửi bằng chữ.
- Log của httpx bị hạ xuống mức WARNING, vì URL gọi Bot API có chứa token.

## Cấu trúc

```
app/
  config.py          cấu hình (.env)
  llm.py             chọn nhà cung cấp/model theo vai trò (router, supervisor, agent, rag)
  gemini_llm.py      gọi Gemini: JSON theo schema, vòng lặp gọi tool, thử lại + model dự phòng
  prompts.py         system prompt từng agent + JSON schema
  agents.py          các node của graph
  graph.py           LangGraph + hàm chat()
  state.py           state dùng chung
  data_store.py      cổng dữ liệu cho agent: danh mục (products.py, có cache), KB (JSON), khách/đơn (customers.py)
  products.py        danh mục sản phẩm (PostgreSQL hoặc bộ nhớ), sản phẩm ngừng bán giữ lại cho đơn cũ
  customers.py       khách hàng + đơn hàng (PostgreSQL hoặc bộ nhớ)
  persistence.py     kết nối PostgreSQL / bộ nhớ: hội thoại, bảng conversations
  records.py         phiếu hỗ trợ + yêu cầu hoàn tiền (PostgreSQL hoặc RAM + JSONL)
  dedup.py           chống trùng webhook (Redis hoặc bộ nhớ)
  policies/refund.py chính sách hoàn tiền
  rag/retriever.py   chunking, embedding, kho vector (pgvector/JSON), hybrid RRF, rerank Gemini
  tools/             tool của từng agent
  channels/telegram.py  bot Telegram: polling/webhook, xác thực bằng SĐT, gửi tin
  main.py            FastAPI: khởi động, gắn router
  api/               public.py (web chat, webhook), auth_routes.py (đăng nhập), admin.py (/admin/*)
  runtime.py         trạng thái dùng chung: bot Telegram, khoá theo khách, xử lý tin
  auth.py            tài khoản nhân viên, mật khẩu, JWT
  analytics.py       ghi lượt chat + đánh giá, tổng hợp thống kê
  ratelimit.py       giới hạn tần suất (Redis hoặc bộ nhớ)
  insights/          phân tích khách hàng: kg, journey, value (CLV/dự báo/ưu tiên), complaints, satisfaction
  cli.py             chat terminal
data/                products, kb (JSON); docs/source/ chính sách gốc; docs/*.md sổ tay mở rộng; docs/_gen/ bộ nhớ đệm khi sinh; docs/web/ tài liệu cào; index/ vector index (khi không có DB)
scripts/             expand_docs.py (sinh sổ tay), crawl_docs.py (cào tài liệu), build_index.py (embedding), seed_data.py
tests/fixtures/      khách + đơn mẫu, CHỈ dùng cho test
evals/               bộ test Router
tests/               unit test + test luồng graph với LLM giả
```

## Việc tiếp theo (theo kế hoạch)

- [x] Lưu hội thoại vào PostgreSQL
- [x] Chuyển phiếu hỗ trợ và yêu cầu hoàn tiền vào PostgreSQL; chống trùng webhook bằng Redis
- [x] Khách hàng, đơn hàng vào PostgreSQL (bỏ dữ liệu giả lập); vector index chuyển sang pgvector + rerank
- [x] Cào tài liệu trên mạng làm tri thức cho bot (scripts/crawl_docs.py)
- [x] Đăng ký / đăng nhập riêng cho khách hàng, nhân viên, quản trị viên (mã mời)
- [x] Sổ tay nội bộ ~100 trang/file (sinh bằng Gemini, kiểm tra số liệu với chính sách gốc); nút chuyển nhân viên khi bot chưa trả lời được
- [x] Danh mục sản phẩm trong PostgreSQL (bảng products, lần đầu nạp từ data/products.json), tab Sản phẩm: nhân viên sửa tồn kho, quản trị viên thêm / sửa giá / ngừng bán; bot và semantic cache thấy thay đổi ngay
- [ ] Lấy toàn văn Luật BVQLNTD 2023 (80 điều) từ nguồn chính thức cho phép tải
- [x] Dashboard nhân viên: xem phiếu handoff, duyệt hoàn tiền, trả lời khách
- [x] Workspace 3 cột: vết xử lý agent (tool calls, token, độ tự tin), hồ sơ khách, tài liệu tham chiếu; chế độ demo
- [x] Supervisor chọn capability + 5 workflow (Case Resolution, Counterfactual, Proactive, Root Cause, Knowledge Gap) + Supervisor vận hành chạy nền
- [x] Action Gateway: quyền hạn, điều kiện, phê duyệt theo số tiền / mức xác thực, kiểm tra lại khi duyệt, nhật ký
- [x] Semantic cache (exact / pgvector / từ khoá) cho chatbot CSKH và trợ lý hướng dẫn
- [x] Phân tích khách hàng: Knowledge Graph, hành trình ý định, CLV + dự báo + hàng đợi ưu tiên, gom cụm khiếu nại + xu hướng, dự báo hài lòng
- [x] Khách tự đặt hàng trên web: cửa hàng, giỏ hàng, thanh toán COD / chuyển khoản, giữ tồn kho, tự huỷ đơn
- [ ] Cổng thanh toán online thật (VNPay / MoMo) thay cho xác nhận chuyển khoản thủ công; ảnh sản phẩm
- [x] API gợi ý trả lời bằng AI cho nhân viên: `POST /admin/conversations/{user_id}/suggest` (`app/suggest.py`), nút "AI gợi ý" trong Workspace
- [x] Kênh Telegram + web chat (thay Zalo OA)
- [x] Đăng nhập nhân viên + phân quyền; nhân viên tiếp quản hội thoại; thống kê + đánh giá 👍/👎; giới hạn tần suất
- [x] Web chat: nhận tin nhân viên qua SSE thay cho hỏi định kỳ; gửi tin dạng stream có tiến độ từng bước
- [ ] Telegram: nhận ảnh/video (bằng chứng hoàn tiền) và hiển thị cho nhân viên
- [ ] Mở rộng eval end-to-end (khoảng 300 hội thoại) + LLM-as-judge; tracing bằng Langfuse
- [x] Chuyển toàn bộ agent sang Gemini
- [x] Guardrails (chặn câu ngoài phạm vi, chống điều khiển bot); nhân viên tự đăng ký chờ duyệt
- [x] Eval so sánh model (25/11): Supervisor 15 case — 3.5-flash 15/15 (trung vị 5.6s), 3.1-flash-lite 15/15 (hay 503/timeout), 3.5-flash-lite 12/15 (sót escalate khách giận, coi "không có thông tin" là đã trả lời, không bắt giá sai); Router 30 case — cả 2 bản lite 90% (sai thật duy nhất: prompt injection -> other, còn lại là lỗi 503). 3.5-flash chỉ 20 request/ngày nên chưa dùng được
- [x] Tách model riêng cho Supervisor: `GEMINI_SUPERVISOR_MODEL` = 3.1-flash-lite (đúng hơn 3.5-flash-lite ở bước kiểm duyệt); model chính luôn là dự phòng cuối; luật cứng: agent chỉ tìm tài liệu mà rỗng -> answered=false (nút chuyển nhân viên)
- [x] Embedding RAG: đủ 1565/1565 đoạn trong pgvector (gemini-embedding-2, 1536 chiều), hybrid + rerank
