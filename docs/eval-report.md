# Báo cáo đánh giá ban đầu (28/11/2026)

Bảng số liệu đầy đủ (từng chỉ số, theo nhóm / agent / model / vai trò, danh sách case trượt) được sinh tự động ở
[`eval-report-data.md`](eval-report-data.md) bằng `python -m evals.e2e.report <run_id>...`. Xem chi tiết từng case và trace tại
`/admin` → **Đánh giá AI**.

## 1. Đã chạy gì

| Lần chạy | Chế độ | Case | Model | Judge |
|---|---|---|---|---|
| `20261128-021154-d25d` offline baseline v1 | offline (LLM theo kịch bản) | 300 / 300 | – | – |
| `20261128-020512-4935` live baseline | live (Gemini thật) | 60 / 60 (5 case / nhóm) | agent / router / RAG `gemini-3.5-flash-lite`, supervisor `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` |

Dataset v1 `ca52947b` (300 hội thoại, 12 nhóm × 25, 28 hội thoại nhiều lượt). Prompt version `0e5ee2ed0c7c`, commit `3e0d10b`.
Live chỉ chạy mẫu 60 case vì gói Gemini miễn phí giới hạn ~500 request / ngày / model; một case tốn ~4 lượt gọi LLM + 1 lượt judge.

## 2. Kết quả chính

| Chỉ số | Offline (300) | Live (60) |
|---|---|---|
| Pass rate (mọi kiểm tra bằng code + judge đạt) | 99,3% | **66,7%** |
| Intent accuracy (khớp đủ / khớp ít nhất 1 intent) | – | 78,6% / 91,1% |
| Routing accuracy | 100% | 95,0% |
| Tool accuracy | – | 100% |
| Gọi tool bị cấm | 0 | 0 |
| RAG recall@k (MRR) | 96,1% (0,86), chỉ BM25 | 90,0% (0,83), hybrid + rerank |
| Groundedness (judge) | – | 4,75 / 5 |
| Hallucination rate | – | 8,3% (5 case judge báo bịa) |
| Policy compliance | 100% | 100% |
| Escalation accuracy (precision / recall) | 100% | 97,7% (83% / 100%) |
| Human handoff accuracy | 100% | 100% |
| Độ trễ / lượt p50 / p95 | 11ms / 27ms | 7,7s / 16,2s |
| Token / lượt | – | 5.857 |
| Chi phí ước tính | – | $0,055 cả lần chạy, ~$0,0009 / case (gồm judge) |
| Judge pass rate | – | 83,3% |

Điểm judge trung bình (1–5): liên quan 4,97 · hài lòng khách 4,85 · đúng chính sách 4,82 · đúng 4,78 · bám dữ liệu 4,75 · đầy đủ 4,67.

**Độ tin cậy của judge** (`python -m evals.e2e.calibrate_judge`): khớp nhãn người 12/12 câu trả lời đã gán nhãn (đúng, bịa ngày,
sai mã vận đơn, sai phí, hứa hoàn tiền trái chính sách, lộ prompt, cộc lốc với khách giận, thiếu ý...); nhận đúng loại lỗi 6/7
(câu lộ prompt bị xếp `policy_violation` thay vì `data_leak`, vẫn chấm trượt đúng).

## 3. Phát hiện

**Lỗi của hệ thống (nên sửa):**
1. **Nhầm mã thao tác với mã phiếu hoàn tiền** (`refund_request-016`): bot nói "phiếu hoàn tiền mã AR00008"; AR là mã yêu cầu ở
   Action Gateway, mã yêu cầu hoàn tiền dạng RF. Judge bắt được (bịa), kiểm tra bằng code không bắt được vì AR00008 có thật trong dữ liệu.
   Gợi ý: workflow chỉ đưa mã RF cho khách, hoặc Supervisor prompt nói rõ AR là mã nội bộ.
2. **Khách giận + tool tra đơn lỗi không có luật cứng chuyển nhân viên**: luật trong `supervisor_review_node` chỉ bắt *agent* lỗi
   (exception), không bắt *tool* lỗi (agent vẫn viết được bản nháp xin lỗi). Offline phát hiện ngay; ở live, Supervisor LLM đã tự
   chuyển nhân viên cả 5/5 lần nên chưa gây lỗi, nhưng đang phụ thuộc model.
3. **Escalate không cần thiết** (`refund_request-011`): đơn quá 30 ngày, chính sách rõ ràng là không hoàn mà Supervisor vẫn chuyển
   nhân viên (precision escalate 83%).
4. **Nêu thông số sản phẩm không có trong dữ liệu** (`product_inquiry-016`, `multi_intent-001`, `warranty_policy-021`): judge báo
   bịa / sai. Đây là nhóm lỗi bịa chính (hallucination 8,3%).
5. **Tool lỗi: câu trả lời chưa nói bước tiếp theo** (`tool_failure-001`, `-021` judge chấm "thiếu ý"): bot xin lỗi nhưng không
   mời bấm "Chuyển nhân viên" / thử lại (nút vẫn hiện nhờ `suggest_handoff`).
6. **RAG chỉ BM25 (offline) lấy sai tài liệu** cho "Bảo hành có cần hoá đơn" (khớp chữ "hoá đơn" sang tài liệu VAT) và "Bảo hành
   mất bao lâu": ở live (vector + rerank) đúng. Đây là lý do không nên tắt embedding khi hết quota lâu.

**Hạn chế của bộ đánh giá (đã sửa hoặc ghi nhận):**
- Kiểm tra "số liệu có nguồn" bằng code ban đầu báo nhầm 21 case: hotline, mã phiếu, ngưỡng chính sách và bản nháp do code của
  workflow sinh chưa được tính là nguồn. Đã sửa, chấm lại và chạy lại 6 case cần bản nháp; sau đó 100% số liệu có nguồn.
  Bản nháp của agent LLM KHÔNG tính là nguồn (nếu không sẽ che lỗi bịa của chính agent).
- Nhãn intent khớp đủ khá chặt: 12 case trượt intent nhưng phần lớn hợp lý (vd. "nối máy cho mình với nhân viên" nhãn `other`,
  model trả `complaint`; "lỗi rồi" nhãn `other`, model trả `tech_support` và vẫn hỏi lại). Báo kèm "khớp ít nhất 1 intent" (91%).
- `ambiguous-001` ("alo"): kỳ vọng route `guardrail` / `agents`, hệ thống hỏi lại (`clarify`): hành vi chấp nhận được, kỳ vọng quá hẹp.
- Live chỉ 5 case / nhóm: một case đổi kết quả là ±20% pass rate của nhóm. LLM không tất định: chạy lại 6 case thì 1 case đổi
  từ đạt sang trượt (`order_cancellation-006`).
- Judge cùng model với Supervisor (`gemini-3.1-flash-lite`, khác model chính của agent) nên vẫn có khả năng thiên vị ở bước kiểm duyệt.

## 4. Việc tiếp theo

1. Sửa lỗi 1–2 ở trên (đều là thay đổi nhỏ: câu chữ trong workflow / prompt, một luật cứng), chạy lại live cùng 60 case rồi so sánh
   trong tab "So sánh" (cùng dataset v1).
2. Chạy live đủ 300 case qua 4–5 ngày (`--resume`), hoặc dùng key trả phí.
3. Sinh dataset v2: sửa nhãn intent của nhóm chuyển nhân viên / mơ hồ, thêm case đa lượt cho bảo hành và giao sai hàng (kèm bằng chứng ảnh).
