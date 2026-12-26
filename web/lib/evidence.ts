// Kiểu dữ liệu tab Bằng chứng (/admin/evidence/*, app/evidence)

export type EvidenceStatus = "verified" | "partially_verified" | "unverified" | "conflicting" | "needs_manual_review";
export type ReviewStatus = "pending" | "approved" | "rejected" | "more_info_requested";

export type EvidenceRow = {
  evidence_id: string;
  created_at: string;
  customer_id: string | null;
  customer_name: string | null;
  user_id: string;
  channel: "web" | "telegram";
  order_id: string | null;
  purpose: string;
  status: string;
  review_status: ReviewStatus;
  verification: EvidenceStatus | null;
  type: string | null;
  summary: string | null;
  kind: "image" | "video" | null;
  thumb_url: string | null;
  missing: number;
  conflicts: number;
};

export type EvidenceSource = { image_index: number; region: string; video_time_s?: number };

export type EvidenceField = {
  field: string;
  value: string;
  confidence: number;
  source: EvidenceSource;
  status: "verified" | "unverified" | "conflicting";
  reason: string;
  matched: string | null;
};

export type EvidenceDetail = {
  evidence_id: string;
  customer_id: string | null;
  user_id: string;
  channel: string;
  order_id: string | null;
  purpose: string;
  case_id: string | null;
  caption: string;
  status: string;
  error?: string | null;
  review_status: ReviewStatus;
  review?: { by: string; at: string; note: string };
  created_at: string;
  files: {
    kind: "image" | "video";
    content_type: string;
    size: number;
    metadata: Record<string, string | number | boolean | null>;
    url: string;
    thumb_url: string | null;
    frames: { t: number; url: string }[];
  }[];
  extraction: {
    evidence_type: string;
    summary: string;
    ocr_text: string;
    fields: { field: string; value: string; confidence: number; source: EvidenceSource }[];
    damage: { visible: boolean; description: string; severity: string; confidence: number; source: EvidenceSource };
    quality_issues: string[];
  } | null;
  verification: {
    status: EvidenceStatus;
    purpose: string;
    fields: EvidenceField[];
    signals: { type: string; severity: "low" | "medium" | "high"; detail: string }[];
    missing: { item: string; label: string }[];
    damage: { description: string; severity: string; confidence: number; status: string; reason: string } | null;
    order: {
      order_id: string;
      status: string;
      created_at: string;
      delivered_at: string | null;
      total: number;
      items: { sku: string; name: string; qty: number; unit_price: number }[];
      payment_method: string | null;
      payment_status: string | null;
      payment_txn: string | null;
      carrier: string | null;
      tracking_no: string | null;
    } | null;
    policy: {
      refund?: { reason: string; decision: string; amount: number; reasons: string[] };
      warranty?: { sku: string; months: number; until: string; in_warranty: boolean }[];
      note?: string;
    } | null;
    note: string;
    counts: Record<string, number>;
  } | null;
  audit: { at: string; event: string; by: string; detail?: unknown }[];
};

export const EVIDENCE_TYPE_VI: Record<string, string> = {
  product_defect: "Sản phẩm lỗi",
  invoice: "Hoá đơn",
  shipping_package: "Thùng hàng",
  serial_number: "Serial / IMEI",
  screenshot: "Ảnh màn hình",
  product_photo: "Ảnh sản phẩm",
  other: "Khác",
};

export const PURPOSE_VI: Record<string, string> = {
  refund: "Hoàn tiền",
  warranty: "Bảo hành",
  wrong_item: "Giao sai hàng",
  damaged_in_shipping: "Hư hỏng khi vận chuyển",
  support: "Hỗ trợ",
};

export const FIELD_VI: Record<string, string> = {
  product_name: "Sản phẩm",
  brand: "Hãng",
  model: "Model",
  serial_number: "Serial",
  imei: "IMEI",
  invoice_number: "Số hoá đơn",
  order_id: "Mã đơn",
  purchase_date: "Ngày mua",
  total_amount: "Số tiền",
  seller_name: "Bên bán",
  damage: "Hư hỏng",
  error_message: "Thông báo lỗi",
  package_condition: "Tình trạng thùng",
  shipping_label: "Tem vận chuyển",
  screen_text: "Chữ trên màn hình",
  other: "Khác",
};

export const VERIFY: Record<string, { label: string; tone: "green" | "amber" | "red" | "blue" | "slate" }> = {
  verified: { label: "Khớp dữ liệu", tone: "green" },
  partially_verified: { label: "Khớp một phần", tone: "blue" },
  unverified: { label: "Chưa đối chiếu được", tone: "slate" },
  conflicting: { label: "Mâu thuẫn", tone: "red" },
  needs_manual_review: { label: "Cần xem thủ công", tone: "amber" },
};

export const REVIEW: Record<ReviewStatus, { label: string; tone: "green" | "amber" | "red" | "slate" }> = {
  pending: { label: "Chờ duyệt", tone: "amber" },
  approved: { label: "Đã chấp nhận", tone: "green" },
  rejected: { label: "Từ chối", tone: "red" },
  more_info_requested: { label: "Cần bổ sung", tone: "slate" },
};

export const AUDIT_VI: Record<string, string> = {
  uploaded: "Khách tải lên",
  processed: "Xử lý file (metadata, ảnh thu nhỏ / frame)",
  extracted: "Trích xuất OCR + hiểu ảnh",
  extraction_unavailable: "Không phân tích tự động được",
  order_linked: "Tự gắn đơn theo chứng từ",
  verified: "Đối chiếu dữ liệu",
  file_viewed: "Nhân viên xem",
  review_approved: "Nhân viên chấp nhận",
  review_rejected: "Nhân viên từ chối",
  review_more_info_requested: "Nhân viên yêu cầu bổ sung",
  reprocessed: "Phân tích lại",
  relinked: "Gắn lại đơn / loại yêu cầu",
  file_rejected: "File bị từ chối",
};
