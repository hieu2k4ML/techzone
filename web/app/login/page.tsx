import { redirect } from "next/navigation";

// Đường dẫn cũ: đăng nhập nhân viên đã chuyển sang /staff/login
export default function OldLogin() {
  redirect("/staff/login");
}
