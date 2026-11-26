"""Sinh danh mục sản phẩm + bài KB cho cửa hàng điện tử "TechZone".

Chạy:  python scripts/seed_data.py                 -> data/products.json, data/kb.json
       python scripts/seed_data.py --test-fixtures -> thêm tests/fixtures/customers.json, orders.json (CHỈ dùng cho test)

Khách hàng và đơn hàng thật nằm trong PostgreSQL (khách tự đăng ký, nhân viên tạo đơn trong dashboard);
app không còn đọc khách/đơn giả lập.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

random.seed(42)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TODAY = datetime(2026, 11, 24, 9, 0)

PRODUCTS = [
    # sku, name, category, brand, price, specs, warranty_months
    ("PH-IP16-128", "iPhone 16 128GB", "phone", "Apple", 19_990_000, {"screen": "6.1 inch OLED", "chip": "A18", "ram": "8GB", "storage": "128GB", "battery": "3561mAh"}, 12),
    ("PH-IP16P-256", "iPhone 16 Pro 256GB", "phone", "Apple", 28_990_000, {"screen": "6.3 inch OLED 120Hz", "chip": "A18 Pro", "ram": "8GB", "storage": "256GB", "battery": "3582mAh"}, 12),
    ("PH-SS-S25", "Samsung Galaxy S25 256GB", "phone", "Samsung", 21_490_000, {"screen": "6.2 inch AMOLED 120Hz", "chip": "Snapdragon 8 Elite", "ram": "12GB", "storage": "256GB", "battery": "4000mAh"}, 12),
    ("PH-SS-A56", "Samsung Galaxy A56 5G", "phone", "Samsung", 9_490_000, {"screen": "6.7 inch AMOLED", "chip": "Exynos 1580", "ram": "8GB", "storage": "128GB", "battery": "5000mAh"}, 12),
    ("PH-XM-14T", "Xiaomi 14T 256GB", "phone", "Xiaomi", 12_990_000, {"screen": "6.67 inch AMOLED 144Hz", "chip": "Dimensity 8300 Ultra", "ram": "12GB", "storage": "256GB", "battery": "5000mAh"}, 18),
    ("LT-MBA-M3", "MacBook Air 13 M3 16GB/256GB", "laptop", "Apple", 27_490_000, {"screen": "13.6 inch Liquid Retina", "chip": "Apple M3", "ram": "16GB", "storage": "256GB SSD", "weight": "1.24kg"}, 12),
    ("LT-DL-XPS13", "Dell XPS 13 9350", "laptop", "Dell", 38_990_000, {"screen": "13.4 inch OLED", "cpu": "Intel Core Ultra 7 258V", "ram": "32GB", "storage": "1TB SSD", "weight": "1.19kg"}, 24),
    ("LT-AS-VIVO15", "ASUS Vivobook 15 OLED", "laptop", "ASUS", 15_990_000, {"screen": "15.6 inch OLED", "cpu": "Intel Core i5-13500H", "ram": "16GB", "storage": "512GB SSD", "weight": "1.7kg"}, 24),
    ("LT-LN-LOQ", "Lenovo LOQ 15 Gaming RTX 4060", "laptop", "Lenovo", 26_490_000, {"screen": "15.6 inch 144Hz", "cpu": "Intel Core i7-13650HX", "gpu": "RTX 4060 8GB", "ram": "16GB", "storage": "512GB SSD"}, 24),
    ("TB-IPAD-A16", "iPad 11 inch A16 WiFi 128GB", "tablet", "Apple", 9_990_000, {"screen": "11 inch Liquid Retina", "chip": "A16", "storage": "128GB"}, 12),
    ("TB-SS-TABS10", "Samsung Galaxy Tab S10 FE", "tablet", "Samsung", 12_490_000, {"screen": "10.9 inch", "chip": "Exynos 1580", "ram": "8GB", "storage": "128GB", "pen": "S Pen included"}, 12),
    ("AU-APP-PRO2", "AirPods Pro 2 USB-C", "audio", "Apple", 5_990_000, {"anc": "yes", "battery": "6h (30h with case)", "port": "USB-C"}, 12),
    ("AU-SONY-XM5", "Sony WH-1000XM5", "audio", "Sony", 7_490_000, {"anc": "yes", "battery": "30h", "type": "over-ear"}, 12),
    ("AU-JBL-FLIP6", "Loa JBL Flip 6", "audio", "JBL", 2_590_000, {"waterproof": "IP67", "battery": "12h", "power": "30W"}, 12),
    ("WT-AW-S10", "Apple Watch Series 10 GPS 42mm", "watch", "Apple", 10_490_000, {"screen": "LTPO3 OLED", "battery": "18h", "waterproof": "WR50"}, 12),
    ("WT-XM-B9", "Xiaomi Smart Band 9", "watch", "Xiaomi", 890_000, {"screen": "1.62 inch AMOLED", "battery": "21 days"}, 12),
    ("AC-ANK-65W", "Sạc nhanh Anker 65W GaN", "accessory", "Anker", 790_000, {"ports": "2 USB-C + 1 USB-A", "power": "65W"}, 18),
    ("AC-ANK-PB10", "Pin dự phòng Anker 10000mAh", "accessory", "Anker", 590_000, {"capacity": "10000mAh", "output": "22.5W"}, 18),
    ("AC-LOGI-MX3S", "Chuột Logitech MX Master 3S", "accessory", "Logitech", 2_290_000, {"connectivity": "Bluetooth / Bolt", "dpi": "8000"}, 12),
    ("AC-CASE-IP16", "Ốp lưng silicon iPhone 16", "accessory", "Apple", 1_190_000, {"material": "silicone", "magsafe": "yes"}, 0),
    ("SW-MS365-1Y", "Microsoft 365 Personal 1 năm", "software", "Microsoft", 1_190_000, {"type": "digital license", "devices": "5"}, 0),
    ("GC-TZ-500K", "Thẻ quà tặng TechZone 500.000đ", "gift_card", "TechZone", 500_000, {"type": "digital"}, 0),
]

FIRST = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Vũ", "Đặng", "Bùi"]
MIDDLE = ["Văn", "Thị", "Minh", "Thu", "Quốc", "Ngọc", "Hữu", "Thanh"]
LAST = ["An", "Bình", "Châu", "Dũng", "Hà", "Khánh", "Linh", "Nam", "Phúc", "Quân", "Trang", "Vy"]
CITIES = ["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng", "Hải Phòng", "Cần Thơ"]
CARRIERS = ["GHN", "GHTK", "Viettel Post"]

KB = [
    {
        "id": "KB001", "title": "Điện thoại không sạc được hoặc sạc rất chậm",
        "products": ["phone"], "tags": ["sạc", "pin", "không sạc", "sạc chậm", "charging"],
        "content": "1) Kiểm tra cáp và củ sạc bằng một thiết bị khác. 2) Vệ sinh cổng sạc bằng tăm nhựa, không dùng vật kim loại. "
                   "3) Khởi động lại máy. 4) Thử sạc khi tắt nguồn trong 30 phút. 5) Nếu máy nóng bất thường hoặc vẫn không vào điện, "
                   "mang máy đến trung tâm bảo hành, có thể lỗi IC sạc (được bảo hành nếu không có dấu hiệu vào nước)."
    },
    {
        "id": "KB002", "title": "Pin tụt nhanh sau khi cập nhật phần mềm",
        "products": ["phone", "tablet"], "tags": ["pin", "tụt pin", "hao pin", "cập nhật", "battery"],
        "content": "Sau cập nhật, máy cần 2-3 ngày để lập chỉ mục lại dữ liệu nên hao pin hơn bình thường. "
                   "1) Vào Cài đặt > Pin để xem ứng dụng hao pin nhiều nhất. 2) Tắt làm mới ứng dụng nền. 3) Giảm độ sáng, tắt Always-on Display. "
                   "4) Nếu sau 1 tuần dung lượng pin (Battery Health) dưới 80% khi máy còn bảo hành, khách được thay pin miễn phí."
    },
    {
        "id": "KB003", "title": "Laptop không lên nguồn / màn hình đen",
        "products": ["laptop"], "tags": ["không lên nguồn", "màn hình đen", "không khởi động", "boot"],
        "content": "1) Cắm sạc ít nhất 15 phút, kiểm tra đèn sạc. 2) Giữ nút nguồn 15-20 giây để xả điện rồi bật lại. "
                   "3) Rút hết thiết bị ngoại vi (USB, ổ cứng, màn hình rời). 4) Thử xuất hình ra màn hình ngoài để loại trừ lỗi màn hình. "
                   "5) Nếu quạt quay nhưng không lên hình, hoặc không có đèn nào sáng, cần mang máy đến bảo hành để kiểm tra mainboard/RAM."
    },
    {
        "id": "KB004", "title": "Laptop chạy chậm, nóng, quạt kêu to",
        "products": ["laptop"], "tags": ["chậm", "nóng", "quạt", "lag", "giật"],
        "content": "1) Mở Task Manager (Ctrl+Shift+Esc) để tìm tiến trình chiếm CPU/RAM. 2) Tắt ứng dụng khởi động cùng Windows. "
                   "3) Cập nhật Windows và driver từ trang hãng (MyASUS, Lenovo Vantage, Dell SupportAssist). 4) Chọn chế độ năng lượng phù hợp. "
                   "5) Đặt máy trên mặt phẳng cứng, không đặt trên chăn gối. 6) Nếu máy trên 12 tháng, nên vệ sinh và tra keo tản nhiệt tại TechZone (miễn phí lần đầu)."
    },
    {
        "id": "KB005", "title": "Tai nghe Bluetooth không kết nối được",
        "products": ["audio"], "tags": ["bluetooth", "kết nối", "ghép đôi", "pair", "tai nghe", "airpods"],
        "content": "1) Tắt/bật Bluetooth trên điện thoại. 2) Xoá thiết bị khỏi danh sách đã ghép đôi rồi ghép lại. "
                   "3) Reset tai nghe: AirPods giữ nút ở hộp sạc 15 giây đến khi đèn nháy cam rồi trắng; Sony WH-1000XM5 giữ nút nguồn + nút ANC 7 giây. "
                   "4) Đảm bảo tai nghe còn pin trên 20%. 5) Nếu một bên tai không có tiếng sau khi reset, có thể lỗi phần cứng và được bảo hành."
    },
    {
        "id": "KB006", "title": "Đồng hồ thông minh không đồng bộ dữ liệu",
        "products": ["watch"], "tags": ["đồng bộ", "sync", "đồng hồ", "watch", "band"],
        "content": "1) Kiểm tra Bluetooth và ứng dụng đồng hành (Apple Watch app, Mi Fitness) đã được cấp quyền chạy nền. "
                   "2) Khởi động lại cả điện thoại và đồng hồ. 3) Cập nhật firmware đồng hồ. 4) Nếu vẫn lỗi, huỷ ghép đôi và ghép lại (dữ liệu sức khoẻ được sao lưu trên cloud)."
    },
    {
        "id": "KB007", "title": "Kích hoạt Microsoft 365 không thành công",
        "products": ["software"], "tags": ["kích hoạt", "license", "key", "microsoft 365", "office"],
        "content": "1) Đăng nhập tài khoản Microsoft tại setup.office.com. 2) Nhập mã 25 ký tự trong email xác nhận đơn hàng. "
                   "3) Nếu báo 'mã đã được sử dụng', liên hệ TechZone kèm mã đơn hàng để kiểm tra. 4) Mã bản quyền số không được hoàn tiền sau khi đã hiển thị cho khách."
    },
    {
        "id": "KB008", "title": "Điện thoại bị nóng, đơ, tự khởi động lại",
        "products": ["phone"], "tags": ["nóng", "đơ", "treo", "tự khởi động lại", "restart", "lag"],
        "content": "1) Gỡ ứng dụng cài gần đây nhất. 2) Giải phóng bộ nhớ (để trống tối thiểu 10%). 3) Cập nhật hệ điều hành. "
                   "4) Khởi động vào Safe Mode (Android) để kiểm tra ứng dụng bên thứ ba. 5) Sao lưu và khôi phục cài đặt gốc. "
                   "6) Nếu vẫn tự khởi động lại sau khi reset, đây là lỗi phần cứng, khách được đổi mới trong 30 ngày đầu (lỗi nhà sản xuất)."
    },
    {
        "id": "KB009", "title": "Màn hình có điểm chết, sọc hoặc ám màu",
        "products": ["phone", "laptop", "tablet"], "tags": ["màn hình", "điểm chết", "sọc", "ám màu", "dead pixel"],
        "content": "1) Chụp ảnh màn hình (screenshot): nếu ảnh chụp không có sọc thì là lỗi phần cứng màn hình. 2) Kiểm tra máy có bị va đập/vào nước không. "
                   "3) Lỗi điểm chết từ 1 điểm trở lên trong 30 ngày đầu được đổi mới. 4) Màn hình bị nứt/vỡ do va đập không thuộc diện bảo hành."
    },
    {
        "id": "KB010", "title": "Không kết nối được WiFi",
        "products": ["phone", "laptop", "tablet"], "tags": ["wifi", "mạng", "internet", "không vào mạng"],
        "content": "1) Quên mạng WiFi rồi kết nối lại. 2) Khởi động lại router. 3) Tắt VPN/Proxy. 4) Đặt lại cài đặt mạng (Network reset). "
                   "5) Laptop: cập nhật driver WiFi. 6) Nếu các thiết bị khác vào mạng bình thường mà máy vẫn không thấy WiFi nào, cần kiểm tra phần cứng."
    },
]

KNOWN_ISSUES = [
    {"sku": "PH-SS-S25", "issue": "Một số máy lô 10/2026 bị hao pin khi bật 5G SA. Samsung đã phát hành bản vá One UI 8.0.1, khách cập nhật để khắc phục.", "since": "2026-10-15"},
    {"sku": "LT-AS-VIVO15", "issue": "Lỗi màn hình nhấp nháy khi độ sáng dưới 20% do driver Intel. Khắc phục bằng driver đồ hoạ 32.0.101.6xxx trên MyASUS.", "since": "2026-09-02"},
    {"sku": "AU-APP-PRO2", "issue": "Firmware 7E93 gây rớt kết nối với một số máy Android. Tắt 'Phát hiện tai tự động' tạm thời trong khi chờ bản cập nhật.", "since": "2026-11-01"},
]


def make_phone(i: int) -> str:
    return f"09{random.randint(10, 99)}{random.randint(100000, 999999)}"


def main() -> None:
    DATA_DIR.mkdir(exist_ok=True)

    products = []
    for sku, name, cat, brand, price, specs, warranty in PRODUCTS:
        products.append({
            "sku": sku, "name": name, "category": cat, "brand": brand, "price": price,
            "specs": specs, "warranty_months": warranty,
            "stock": {city: random.choice([0, 0, 2, 5, 10, 20]) for city in CITIES[:3]},
            "description": f"{name} chính hãng {brand}, bảo hành {warranty} tháng tại TechZone." if warranty else f"{name} chính hãng {brand}.",
        })

    customers = []
    for i in range(1, 21):
        name = f"{random.choice(FIRST)} {random.choice(MIDDLE)} {random.choice(LAST)}"
        customers.append({
            "customer_id": f"C{i:03d}", "name": name, "phone": make_phone(i),
            "email": f"khach{i:03d}@example.com", "city": random.choice(CITIES),
        })

    statuses = ["pending", "confirmed", "shipping", "delivered", "delivered", "delivered", "delivered", "cancelled"]
    orders = []
    for n in range(1, 101):
        cust = random.choice(customers)
        status = random.choice(statuses)
        created = TODAY - timedelta(days=random.randint(0, 45), hours=random.randint(0, 23))
        items = []
        for p in random.sample(products, k=random.choice([1, 1, 1, 2, 3])):
            items.append({"sku": p["sku"], "name": p["name"], "qty": random.choice([1, 1, 1, 2]), "unit_price": p["price"], "category": p["category"]})
        subtotal = sum(it["qty"] * it["unit_price"] for it in items)
        shipping_fee = 0 if subtotal >= 1_000_000 else 30_000
        order = {
            "order_id": f"DH{10000 + n}", "customer_id": cust["customer_id"], "status": status,
            "created_at": created.isoformat(), "items": items, "subtotal": subtotal,
            "shipping_fee": shipping_fee, "total": subtotal + shipping_fee,
            "payment_method": random.choice(["COD", "VNPay", "Momo", "Thẻ tín dụng"]),
            "shipping_address": f"{random.randint(1, 300)} đường số {random.randint(1, 30)}, {cust['city']}",
            "carrier": None, "tracking_no": None, "delivered_at": None, "estimated_delivery": None,
            "tracking_events": [], "refund_status": None,
        }
        if status in ("shipping", "delivered"):
            order["carrier"] = random.choice(CARRIERS)
            order["tracking_no"] = f"{order['carrier'][:2].upper()}{random.randint(10**9, 10**10 - 1)}"
            shipped = created + timedelta(days=1)
            order["tracking_events"] = [
                {"time": (created + timedelta(hours=2)).isoformat(), "event": "Đơn hàng đã được xác nhận"},
                {"time": shipped.isoformat(), "event": f"Đã bàn giao cho {order['carrier']}"},
                {"time": (shipped + timedelta(hours=20)).isoformat(), "event": "Đang trung chuyển tại kho phân loại"},
            ]
            if status == "delivered":
                delivered = shipped + timedelta(days=random.randint(1, 3))
                if delivered > TODAY:
                    delivered = TODAY - timedelta(hours=3)
                order["delivered_at"] = delivered.isoformat()
                order["tracking_events"].append({"time": delivered.isoformat(), "event": "Giao hàng thành công"})
            else:
                order["estimated_delivery"] = (TODAY + timedelta(days=random.randint(1, 3))).date().isoformat()
                if random.random() < 0.3:
                    order["tracking_events"].append({"time": (TODAY - timedelta(hours=5)).isoformat(), "event": "Giao không thành công: không liên lạc được người nhận, sẽ giao lại"})
        if status == "delivered" and random.random() < 0.1:
            order["refund_status"] = "refunded"
        orders.append(order)

    # Một vài đơn "kịch bản" cố định để demo và test
    c1 = customers[0]
    orders.append({
        "order_id": "DH20001", "customer_id": c1["customer_id"], "status": "delivered",
        "created_at": (TODAY - timedelta(days=5)).isoformat(),
        "items": [{"sku": "AU-APP-PRO2", "name": "AirPods Pro 2 USB-C", "qty": 1, "unit_price": 5_990_000, "category": "audio"}],
        "subtotal": 5_990_000, "shipping_fee": 0, "total": 5_990_000, "payment_method": "VNPay",
        "shipping_address": f"12 Lý Thường Kiệt, {c1['city']}", "carrier": "GHN", "tracking_no": "GH1234567890",
        "delivered_at": (TODAY - timedelta(days=3)).isoformat(), "estimated_delivery": None,
        "tracking_events": [{"time": (TODAY - timedelta(days=3)).isoformat(), "event": "Giao hàng thành công"}], "refund_status": None,
    })
    orders.append({
        "order_id": "DH20002", "customer_id": c1["customer_id"], "status": "shipping",
        "created_at": (TODAY - timedelta(days=2)).isoformat(),
        "items": [{"sku": "LT-MBA-M3", "name": "MacBook Air 13 M3 16GB/256GB", "qty": 1, "unit_price": 27_490_000, "category": "laptop"}],
        "subtotal": 27_490_000, "shipping_fee": 0, "total": 27_490_000, "payment_method": "Thẻ tín dụng",
        "shipping_address": f"12 Lý Thường Kiệt, {c1['city']}", "carrier": "GHTK", "tracking_no": "GH9876543210",
        "delivered_at": None, "estimated_delivery": (TODAY + timedelta(days=1)).date().isoformat(),
        "tracking_events": [{"time": (TODAY - timedelta(days=1)).isoformat(), "event": "Đã bàn giao cho GHTK"}], "refund_status": None,
    })
    orders.append({
        "order_id": "DH20003", "customer_id": customers[1]["customer_id"], "status": "delivered",
        "created_at": (TODAY - timedelta(days=40)).isoformat(),
        "items": [{"sku": "PH-XM-14T", "name": "Xiaomi 14T 256GB", "qty": 1, "unit_price": 12_990_000, "category": "phone"}],
        "subtotal": 12_990_000, "shipping_fee": 0, "total": 12_990_000, "payment_method": "COD",
        "shipping_address": f"88 Trần Phú, {customers[1]['city']}", "carrier": "Viettel Post", "tracking_no": "VI5555555555",
        "delivered_at": (TODAY - timedelta(days=38)).isoformat(), "estimated_delivery": None,
        "tracking_events": [{"time": (TODAY - timedelta(days=38)).isoformat(), "event": "Giao hàng thành công"}], "refund_status": None,
    })

    for name, obj in [("products", products), ("kb", {"articles": KB, "known_issues": KNOWN_ISSUES})]:
        (DATA_DIR / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã tạo {len(products)} sản phẩm, {len(KB)} bài KB vào {DATA_DIR}")
    if "--test-fixtures" in sys.argv:
        fixtures = DATA_DIR.parent / "tests" / "fixtures"
        fixtures.mkdir(parents=True, exist_ok=True)
        for name, obj in [("customers", customers), ("orders", orders)]:
            (fixtures / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Đã tạo dữ liệu test: {len(customers)} khách, {len(orders)} đơn vào {fixtures}")


if __name__ == "__main__":
    main()
