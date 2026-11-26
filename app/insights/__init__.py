"""Phân tích khách hàng (dashboard → nhóm "Phân tích khách hàng"). Mọi phân tích tính bằng code trên dữ liệu thật, không gọi LLM:

- kg.py            Knowledge Graph: khách ─ đơn ─ sản phẩm ─ khiếu nại ─ giao dịch ─ hội thoại
- journey.py       thay đổi ý định + cảm xúc của khách qua từng lượt chat
- value.py         giá trị vòng đời (CLV), phân khúc, dự báo xu hướng, hàng đợi ưu tiên chăm sóc
- complaints.py    gom cụm khiếu nại tương tự theo nội dung, phát hiện chủ đề mới / đang tăng
- satisfaction.py  ước lượng xác suất khách hài lòng sau khi xử lý (hồi quy logistic, học từ 👍/👎 thật)
- snapshot.py      đọc dữ liệu một lần cho tất cả phân tích (giữ đệm ngắn)
"""
