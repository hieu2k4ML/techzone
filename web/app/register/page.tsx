import { redirect } from "next/navigation";

// Đường dẫn cũ: đăng ký nhân viên đã chuyển sang /staff/register
export default function OldRegister() {
  redirect("/staff/register");
}
