"""Không để worker uvicorn thành tiến trình mồ côi.

Chạy `uvicorn --reload` (hoặc `--workers N`), server thật là tiến trình con của reloader / supervisor. Trên Windows reloader
dừng worker bằng CTRL_C_EVENT, mà tín hiệu này chỉ tới được khi hai tiến trình dùng chung một console: chạy nền (IDE, dịch vụ,
terminal không có console) thì worker không nhận được, reloader treo; dừng reloader thì worker cũ vẫn sống, giữ cổng 8000 và
vẫn polling Telegram (lỗi 409 khi chạy lại). Module này cho worker tự thoát ngay khi tiến trình cha không còn.

Chỉ bật khi tiến trình hiện tại là con do multiprocessing tạo (đúng trường hợp reload / nhiều worker); chạy `uvicorn app.main:app`
thường hay trong Docker thì không làm gì.
"""
from __future__ import annotations

import logging
import multiprocessing
import os
import sys
import threading
import time

log = logging.getLogger(__name__)


def _wait_windows(pid: int) -> bool:
    """Chờ tiến trình `pid` kết thúc (WaitForSingleObject). False nếu không mở được handle."""
    import ctypes
    from ctypes import wintypes

    SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    handle = k32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return False
    k32.WaitForSingleObject(handle, INFINITE)
    k32.CloseHandle(handle)
    return True


def _watch(pid: int) -> None:
    if sys.platform == "win32":
        if not _wait_windows(pid):
            return
    else:
        while os.getppid() == pid:
            time.sleep(1.0)
    log.warning("Tiến trình cha (pid %s) đã dừng: worker tự thoát để không giữ cổng và bot Telegram", pid)
    logging.shutdown()
    os._exit(0)


def watch_parent(pid: int | None = None) -> bool:
    """Bắt đầu theo dõi tiến trình cha (luồng nền). Trả về True nếu đã bật."""
    if pid is None:
        parent = multiprocessing.parent_process()
        if parent is None or parent.pid is None:
            return False
        pid = parent.pid
    threading.Thread(target=_watch, args=(pid,), name="parent-watchdog", daemon=True).start()
    return True
