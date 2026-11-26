import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Link copy kèm dấu chấm/phẩy cuối câu (vd. "/admin/login.") -> chuyển về đúng trang thay vì 404
export function proxy(request: NextRequest) {
  const url = request.nextUrl.clone();
  url.pathname = url.pathname.replace(/[.,]+$/, "") || "/";
  return NextResponse.redirect(url);
}

export const config = {
  // chỉ chạy cho đường dẫn kết thúc bằng dấu chấm/phẩy; bỏ qua file tĩnh và nội bộ Next
  matcher: ["/((?!_next/|api/).*[.,])"],
};
