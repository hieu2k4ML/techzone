// Dữ liệu mẫu cho Workspace ở chế độ demo (/workspace?demo=1).
// Chỉ nằm ở frontend, KHÔNG ghi vào cơ sở dữ liệu. Sản phẩm, giá và chính sách khớp với dữ liệu thật của TechZone
// (đổi trả lỗi NSX 30 ngày, hoàn trên 5 triệu cần duyệt, tiền về 3-7 ngày làm việc...).
import type { Case } from "@/lib/ops";
import type { Conversation, ConversationSummary, Customer, Message, Order, TraceStep, TurnTrace } from "@/lib/types";

const ago = (min: number) => new Date(Date.now() - min * 60000).toISOString();
const daysAgo = (d: number) => ago(d * 1440);

function trace(agents: string[], steps: TraceStep[], extra: Partial<TurnTrace> = {}): TurnTrace {
  return {
    intents: [],
    agents,
    confidence: 0.94,
    latency_ms: 3200,
    tokens: 2400,
    llm_calls: 4,
    escalated: false,
    failed: false,
    steps,
    ...extra,
  };
}
const step = (agent: string, tool: string, input: TraceStep["input"], refs: TraceStep["refs"] = []): TraceStep => ({ agent, tool, input, ok: true, refs });

export interface DemoProfile {
  satisfaction: "happy" | "neutral" | "unhappy";
  note?: string;
}

export interface DemoData {
  list: ConversationSummary[];
  conversations: Record<string, Conversation>;
  customers: Customer[];
  orders: Order[];
  profiles: Record<string, DemoProfile>;
  suggestions: Record<string, string>;
  cases: Record<string, Case>;
}

function order(id: string, customer_id: string, days: number, items: [string, string, number, number][], status = "delivered"): Order {
  const lines = items.map(([sku, name, price, qty]) => ({ sku, name, price, qty }));
  const subtotal = lines.reduce((a, l) => a + l.price * l.qty, 0);
  const fee = subtotal >= 1_000_000 ? 0 : 30_000;
  return {
    order_id: id,
    customer_id,
    status,
    created_at: daysAgo(days),
    items: lines,
    subtotal,
    shipping_fee: fee,
    total: subtotal + fee,
    payment_method: "card",
    shipping_address: "",
    carrier: status === "shipping" ? "GHN" : null,
    tracking_no: status === "shipping" ? "GHN58201947" : null,
    delivered_at: status === "delivered" ? daysAgo(days - 1) : null,
    estimated_delivery: null,
  } as unknown as Order;
}

export function demoData(): DemoData {
  const customers: Customer[] = [
    { customer_id: "C01024", name: "Nguyễn Minh Anh", phone: "0912 345 918", email: "minhanh.ng@gmail.com", created_at: daysAgo(210) },
    { customer_id: "C01187", name: "Trần Quốc Bảo", phone: "0987 220 461", email: null, created_at: daysAgo(95) },
    { customer_id: "C00873", name: "Lê Thu Hà", phone: "0935 778 102", email: "thuha.le@outlook.com", created_at: daysAgo(400) },
    { customer_id: "C01302", name: "Phạm Gia Huy", phone: "0909 614 337", email: "giahuy.pham@student.hcmus.edu.vn", created_at: daysAgo(12) },
    { customer_id: "C00951", name: "Võ Ngọc Trâm", phone: "0778 903 255", email: null, created_at: daysAgo(160) },
    { customer_id: "C01215", name: "Đặng Hoàng Long", phone: "0868 140 726", email: "long.dang@techcorp.vn", created_at: daysAgo(70) },
  ];

  const orders: Order[] = [
    order("DH10482", "C01024", 6, [["LT-AS-VIVO15", "ASUS Vivobook 15 OLED", 15_990_000, 1]]),
    order("DH10311", "C01024", 48, [["AU-APP-PRO2", "AirPods Pro 2 USB-C", 5_990_000, 1], ["AC-ANK-65W", "Sạc nhanh Anker 65W GaN", 790_000, 1]]),
    order("DH10107", "C01024", 120, [["WT-XM-B9", "Xiaomi Smart Band 9", 890_000, 2]]),
    order("DH10517", "C01187", 2, [["PH-SS-S25", "Samsung Galaxy S25 256GB", 21_490_000, 1]], "shipping"),
    order("DH10398", "C00873", 21, [["AU-SONY-XM5", "Sony WH-1000XM5", 7_490_000, 1]]),
    order("DH09820", "C00873", 230, [["LT-MBA-M3", "MacBook Air 13 M3 16GB/256GB", 27_490_000, 1]]),
    order("DH10455", "C01215", 4, [["PH-IP16-128", "iPhone 16 128GB", 19_990_000, 1], ["AC-CASE-IP16", "Ốp lưng silicon iPhone 16", 1_190_000, 1]]),
    order("DH10290", "C00951", 60, [["TB-IPAD-A16", "iPad 11 inch A16 WiFi 128GB", 9_990_000, 1]]),
  ];

  const M = (role: Message["role"], content: string, min: number, extra: Partial<Message> = {}): Message => ({ role, content, ts: ago(min), ...extra });

  const conv: Record<string, Message[]> = {
    cus_C01024: [
      M("user", "Chào shop, mình mua laptop ASUS Vivobook 15 OLED đơn DH10482, mới dùng 5 ngày thì màn hình bị sọc ngang, bật lên là thấy luôn. Mình muốn trả máy và hoàn tiền được không ạ?", 26),
      M(
        "assistant",
        "Dạ em chào chị Minh Anh. Em đã kiểm tra đơn DH10482 (ASUS Vivobook 15 OLED, giao ngày " +
          new Date(Date.now() - 5 * 864e5).toLocaleDateString("vi-VN") +
          "), lý do lỗi nhà sản xuất. Các phương án theo chính sách:\n1. Hoàn tiền 15.990.000đ: hoàn về thẻ (khoảng 4-10 ngày, cần nhân viên duyệt vì trên 5.000.000đ).\n2. Đổi sản phẩm mới cùng mẫu: nhận máy mới (khoảng 3-7 ngày, tự động duyệt).\n3. Bảo hành sửa chữa miễn phí (khoảng 7-15 ngày).\nEm đề xuất: Hoàn tiền 15.990.000đ (đúng phương án chị mong muốn). Chị xác nhận đồng ý (hoặc chọn phương án khác) để em thực hiện ngay ạ.",
        25,
        {
          turn_id: "t1",
          trace: trace(
            ["case"],
            [
              step("supervisor", "supervisor.plan", {
                capabilities: "case_resolution, counterfactual",
                reason: "Khách yêu cầu hoàn tiền / trả hàng → Autonomous Case Resolution, thao tác qua Action Gateway; So sánh các phương án hợp chính sách trước khi đề xuất (Counterfactual)",
              }),
              step("case", "case.open", { type: "refund" }),
              step("case", "get_order", { order_id: "DH10482" }),
              step("case", "counterfactual.simulate", { order_id: "DH10482", situation: "defective", preference: "refund" }),
            ],
            { intents: ["refund"], confidence: 0.96, latency_ms: 2120, tokens: 1186, llm_calls: 2 },
          ),
        },
      ),
      M("user", "Ok mình chọn hoàn tiền nhé.", 18),
      M(
        "assistant",
        "Dạ em đã tạo yêu cầu hoàn 15.990.000đ cho đơn DH10482 (mã RF00213). Khoản này cần nhân viên duyệt (số tiền 15.990.000đ trên 5.000.000đ); kết quả sẽ báo ngay trong cuộc trò chuyện này. Sau khi duyệt và kho nhận lại hàng, tiền về phương thức thanh toán gốc trong 3-7 ngày làm việc ạ.",
        17,
        {
          turn_id: "t1b",
          trace: trace(
            ["case"],
            [
              step("supervisor", "supervisor.plan", { capabilities: "case_resolution, counterfactual", reason: "Tiếp tục ca CS00031 (hoàn tiền / trả hàng) đang chờ khách phản hồi" }),
              step("case", "case.resume", { case_id: "CS00031" }),
              step("case", "get_order", { order_id: "DH10482" }),
              step("case", "counterfactual.simulate", { order_id: "DH10482", situation: "defective", preference: "refund" }),
              step("case", "action.request", { action: "refund.create", order_id: "DH10482" }),
            ],
            { intents: ["refund"], confidence: 0.97, latency_ms: 1840, tokens: 920, llm_calls: 2 },
          ),
        },
      ),
      M("user", "Vậy khi nào mình nhận lại tiền? Mình thanh toán bằng thẻ tín dụng.", 9),
      M(
        "assistant",
        "Dạ, sau khi nhân viên duyệt và kho nhận lại máy, tiền sẽ hoàn về đúng thẻ tín dụng chị đã thanh toán trong 3-7 ngày làm việc ạ. Nhân viên TechZone sẽ nhắn chị ngay trong cuộc trò chuyện này để hẹn cách gửi máy.",
        8,
        {
          turn_id: "t2",
          trace: trace(
            ["rag"],
            [
              step("supervisor", "supervisor.plan", { capabilities: "agent.rag", reason: "Intent policy_faq → Knowledge Agent" }),
              step("rag", "search_knowledge", { query: "thời gian hoàn tiền thẻ tín dụng" }, [{ id: "doi-tra#6", source: "Chính sách đổi trả > Duyệt hoàn tiền và thời gian nhận tiền" }]),
            ],
            { intents: ["policy_faq"], confidence: 0.91, latency_ms: 2380, tokens: 1642, llm_calls: 3 },
          ),
        },
      ),
    ],
    cus_C01187: [
      M("user", "Đơn DH10517 của mình giao tới đâu rồi shop?", 14),
      M(
        "assistant",
        "Dạ đơn DH10517 (Samsung Galaxy S25 256GB) đang được GHN vận chuyển, mã vận đơn GHN58201947. Đơn đã rời kho TP. Hồ Chí Minh sáng nay và dự kiến giao trong 1-2 ngày tới anh nhé.",
        13,
        {
          turn_id: "t3",
          trace: trace(["order"], [step("order", "track_shipment", { order_id: "DH10517", phone: "•••461" })], {
            intents: ["order_status"],
            confidence: 0.98,
            latency_ms: 1840,
            tokens: 1210,
            llm_calls: 2,
          }),
        },
      ),
    ],
    cus_C00873: [
      M("user", "Tai nghe Sony XM5 mình mua 3 tuần trước giờ không kết nối Bluetooth với laptop được nữa, điện thoại thì vẫn được.", 41),
      M(
        "assistant",
        "Dạ chị thử giúp em: xoá WH-1000XM5 khỏi danh sách Bluetooth của laptop, reset tai nghe bằng cách giữ nút nguồn + nút ANC 7 giây, rồi ghép đôi lại. Nếu vẫn không được, em đã tạo phiếu kỹ thuật TK00061 để kỹ thuật viên hỗ trợ chị ạ.",
        40,
        {
          turn_id: "t4",
          trace: trace(
            ["tech"],
            [
              step("tech", "search_kb", { query: "tai nghe không kết nối bluetooth laptop", product_category: "audio" }, [
                { id: "KB005", source: "Tai nghe Bluetooth không kết nối được" },
              ]),
              step("tech", "create_support_ticket", { product_sku: "AU-SONY-XM5", priority: "normal" }),
            ],
            { intents: ["tech_support"], confidence: 0.88, latency_ms: 3650, tokens: 2870, llm_calls: 4, escalated: true },
          ),
        },
      ),
    ],
    cus_C01302: [
      M("user", "Em là sinh viên, cần laptop học lập trình tầm dưới 20 triệu, shop tư vấn giúp em với.", 75),
      M(
        "assistant",
        "Dạ trong tầm giá dưới 20 triệu, em gợi ý ASUS Vivobook 15 OLED (15.990.000đ): màn OLED đẹp, máy nhẹ, đủ mạnh cho lập trình và học tập, đang còn hàng ạ. Bạn có thẻ sinh viên thì xem thêm ưu đãi học sinh, sinh viên tại cửa hàng nhé.",
        74,
        {
          turn_id: "t5",
          trace: trace(
            ["product"],
            [
              step("product", "search_products", { query: "laptop lập trình", category: "laptop", max_price: 20000000 }),
              step("product", "check_inventory", { sku: "LT-AS-VIVO15" }),
            ],
            { intents: ["product_info"], confidence: 0.93, latency_ms: 2960, tokens: 2214, llm_calls: 3 },
          ),
        },
      ),
    ],
    cus_C00951: [
      M("user", "Mua iPad trả góp 0% thì cần giấy tờ gì vậy ạ?", 130),
      M(
        "assistant",
        "Dạ trả góp 0% qua thẻ tín dụng áp dụng cho đơn từ 3.000.000đ, kỳ hạn 3, 6, 9 hoặc 12 tháng ạ. Nếu trả góp qua Home Credit hoặc FE Credit thì chị chỉ cần CCCD gắn chip, hồ sơ duyệt trong khoảng 15 phút tại cửa hàng.",
        129,
        {
          turn_id: "t6",
          trace: trace(["rag"], [step("rag", "search_knowledge", { query: "trả góp 0% giấy tờ" }, [{ id: "tra-gop#1", source: "Thanh toán & trả góp > Trả góp 0%" }])], {
            intents: ["policy_faq"],
            confidence: 0.9,
            latency_ms: 2210,
            tokens: 1488,
            llm_calls: 3,
          }),
        },
      ),
    ],
    tg_5520193: [
      M("user", "Mình đặt iPhone 16 màu xanh mà nhận được màu đen, đơn DH10455. Mình muốn đổi đúng màu.", 52),
      M(
        "assistant",
        "Dạ em rất xin lỗi anh vì sự nhầm lẫn. Giao sai sản phẩm được xử lý trong 7 ngày kể từ ngày nhận, anh gửi giúp em ảnh hoặc video mở hộp nhé. Em đã chuyển nhân viên kiểm tra để giao lại đúng màu cho anh ạ.",
        51,
        {
          turn_id: "t7",
          trace: trace(
            ["order", "refund"],
            [
              step("order", "get_order", { order_id: "DH10455" }),
              step("refund", "search_knowledge", { query: "giao sai sản phẩm" }, [{ id: "doi-tra#3", source: "Chính sách đổi trả > Giao sai hoặc hư hỏng do vận chuyển" }]),
            ],
            { intents: ["complaint", "refund"], confidence: 0.92, latency_ms: 3380, tokens: 2650, llm_calls: 4, escalated: true },
          ),
        },
      ),
      M("staff", "Chào anh Long, em là Lan bên TechZone. Em đã nhận được video mở hộp, bên em sẽ giao máy màu xanh và thu lại máy màu đen trong ngày mai ạ.", 30, { staff_name: "Nguyễn Thị Lan" }),
    ],
  };

  const meta: Record<string, Pick<ConversationSummary, "channel" | "customer_id" | "customer_name" | "mode" | "assigned_to" | "escalated">> = {
    cus_C01024: { channel: "web", customer_id: "C01024", customer_name: "Nguyễn Minh Anh", mode: "staff", assigned_to: null, escalated: true },
    tg_5520193: { channel: "telegram", customer_id: "C01215", customer_name: "Đặng Hoàng Long", mode: "staff", assigned_to: "lan.nguyen", escalated: true },
    cus_C01187: { channel: "web", customer_id: "C01187", customer_name: "Trần Quốc Bảo", mode: "bot", assigned_to: null, escalated: false },
    cus_C00873: { channel: "web", customer_id: "C00873", customer_name: "Lê Thu Hà", mode: "bot", assigned_to: null, escalated: true },
    cus_C01302: { channel: "web", customer_id: "C01302", customer_name: "Phạm Gia Huy", mode: "bot", assigned_to: null, escalated: false },
    cus_C00951: { channel: "web", customer_id: "C00951", customer_name: "Võ Ngọc Trâm", mode: "bot", assigned_to: null, escalated: false },
  };

  const conversations: Record<string, Conversation> = {};
  const list: ConversationSummary[] = [];
  for (const [user_id, messages] of Object.entries(conv)) {
    const m = meta[user_id];
    conversations[user_id] = { user_id, customer_id: m.customer_id, customer_name: m.customer_name, mode: m.mode, assigned_to: m.assigned_to, messages };
    const last = messages[messages.length - 1];
    list.push({ user_id, ...m, last_message: last.content, last_role: last.role, message_count: messages.length, updated_at: last.ts! });
  }
  list.sort((a, b) => b.updated_at.localeCompare(a.updated_at));

  return {
    list,
    conversations,
    customers,
    orders,
    profiles: {
      C01024: { satisfaction: "neutral", note: "Đang chờ duyệt hoàn tiền" },
      C01187: { satisfaction: "happy" },
      C00873: { satisfaction: "unhappy", note: "Lỗi lặp lại, cần kỹ thuật gọi lại" },
      C01302: { satisfaction: "happy" },
      C00951: { satisfaction: "happy" },
      C01215: { satisfaction: "neutral", note: "Giao sai màu, đã hẹn đổi" },
    },
    cases: {
      cus_C01024: {
        case_id: "CS00031", type: "refund", status: "awaiting_approval", user_id: "cus_C01024", customer_id: "C01024", order_id: "DH10482",
        channel: "web", reason: "defective", proposed: "refund", chosen: "refund", created_at: ago(25), updated_at: ago(17),
        analysis: {
          recommended: "exchange",
          options: [
            { key: "exchange", title: "Đổi sản phẩm mới cùng mẫu", feasible: true, policy: "eligible", customer_gets: "Sản phẩm mới", refund_amount: null, days: [3, 7], approval: null, risk: "low", score: 74.5, notes: [] },
            { key: "refund", title: "Hoàn tiền 15.990.000đ", feasible: true, policy: "needs_review", customer_gets: "Hoàn 15.990.000đ", refund_amount: 15_990_000, days: [4, 10], approval: "agent", risk: "medium", score: 67, notes: [] },
            { key: "warranty_repair", title: "Bảo hành sửa chữa miễn phí", feasible: true, policy: "eligible", customer_gets: "Sửa / thay linh kiện miễn phí, giữ máy", refund_amount: null, days: [7, 15], approval: null, risk: "low", score: 37.5, notes: [] },
          ],
        },
        actions: [{ action_id: "AR00087", action: "refund.create", status: "pending_approval" }],
        timeline: [],
        action_records: [
          {
            action_id: "AR00087", action: "refund.create", title: "Hoàn tiền", summary: "Hoàn 15.990.000đ cho đơn DH10482 (defective)",
            status: "pending_approval", params: {}, facts: { amount: 15_990_000 }, checks: [], risk: "medium",
            approval: { mode: "required", role: "agent", reason: "Số tiền 15.990.000đ trên 5.000.000đ" },
            requested_by: { kind: "bot", id: "case_resolution", customer_id: "C01024", verification: "account" }, created_at: ago(17), history: [],
          },
        ],
      },
    },
    suggestions: {
      cus_C01024:
        "Chào chị Minh Anh, em là Lan bên TechZone. Em đã duyệt yêu cầu hoàn 100% (15.990.000đ) cho đơn DH10482. Chị có thể mang máy kèm hộp, sạc và hoá đơn đến cửa hàng TechZone gần nhất; tiền sẽ về thẻ tín dụng trong 3-7 ngày làm việc sau khi kho nhận máy ạ.",
      cus_C00873:
        "Chào chị Hà, em là kỹ thuật viên TechZone phụ trách phiếu TK00061. Chị cho em xin tên và hệ điều hành laptop để em hướng dẫn cập nhật driver Bluetooth nhé ạ.",
      tg_5520193: "Dạ anh Long, shipper sẽ liên hệ anh trước khi giao máy màu xanh. Anh vui lòng giữ nguyên hộp và phụ kiện máy màu đen giúp em ạ.",
    },
  };
}
