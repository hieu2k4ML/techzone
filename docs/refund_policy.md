# Chính sách hoàn tiền TechZone (giả lập)

Toàn bộ logic nằm trong `app/policies/refund.py`. LLM chỉ giải thích kết quả, không tự quyết định.

| Tình huống | Điều kiện | Kết quả | Số tiền hoàn |
|---|---|---|---|
| Đơn chờ xác nhận / đã xác nhận | Chưa bàn giao vận chuyển | Được huỷ | 100% tổng đơn |
| Đơn đang giao | — | Chưa hoàn | Khách từ chối nhận hàng, hàng về kho thì hoàn |
| Đơn đã huỷ / đã hoàn trước đó | — | Không hoàn | 0 |
| Lỗi nhà sản xuất | ≤ 30 ngày từ ngày giao | Được hoàn | 100% giá sản phẩm |
| Lỗi nhà sản xuất | > 30 ngày | Không hoàn | Chuyển bảo hành sửa chữa |
| Giao sai / hư hỏng do vận chuyển | ≤ 7 ngày, có ảnh/video | Cần nhân viên duyệt | 100% + phí ship |
| Đổi ý, còn seal | ≤ 7 ngày | Được hoàn | 100% giá sản phẩm (không hoàn phí ship) |
| Đổi ý, đã mở hộp | ≤ 7 ngày | Được hoàn | 85% (phí 15%) |
| Đổi ý | Phần mềm bản quyền, thẻ quà tặng | Không hoàn | 0 |
| Đổi ý | Tai nghe in-ear đã mở hộp | Không hoàn | 0 |

**Ngưỡng duyệt:** mọi khoản hoàn trên 5.000.000đ đều chuyển thành `needs_review` và cần nhân viên duyệt trước khi xử lý.

**Thời gian hoàn tiền:** 3-7 ngày làm việc về phương thức thanh toán gốc, sau khi kho nhận lại hàng.
