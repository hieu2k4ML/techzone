import type { Tone } from "@/components/Badge";

export const ORDER_STATUS: Record<string, { label: string; tone: Tone }> = {
  confirmed: { label: "Đã xác nhận", tone: "blue" },
  shipping: { label: "Đang giao", tone: "amber" },
  delivered: { label: "Đã giao", tone: "green" },
  cancelled: { label: "Đã huỷ", tone: "red" },
};

export const PAYMENT: Record<string, string> = {
  COD: "Thanh toán khi nhận hàng",
  bank_transfer: "Chuyển khoản",
  card: "Thẻ",
  installment: "Trả góp",
  vnpay: "VNPay",
  momo: "Ví MoMo",
};
