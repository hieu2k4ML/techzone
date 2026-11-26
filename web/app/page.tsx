import { redirect } from "next/navigation";

// Trang mô phỏng (đóng vai khách mẫu) đã bỏ cùng dữ liệu giả lập; trang chủ là web chat cho khách thật
export default function Home() {
  redirect("/chat");
}
