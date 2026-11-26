"""Chạy backend khi phát triển, tự khởi động lại khi sửa code. Dùng thay `uvicorn --reload` (nhất là trên Windows).

    python scripts/dev.py                 # http://127.0.0.1:8000
    python scripts/dev.py --port 8011

Vì sao không dùng `uvicorn --reload`: trên Windows reloader dừng worker bằng CTRL_C_EVENT, chỉ tới được khi chung console.
Chạy nền / trong IDE thì worker không nhận được, reloader treo mãi ở bước chờ, code mới không bao giờ được nạp.
Script này:
  - theo dõi thay đổi app/**/*.py và .env (so mtime mỗi giây, không cần thư viện thêm);
  - dừng server cũ nhẹ nhàng (CTRL_BREAK trên Windows / SIGTERM), quá STOP_TIMEOUT giây thì dừng cứng, rồi mới chạy server mới;
  - truyền DEV_PARENT_PID để server tự thoát nếu script này bị tắt đột ngột (app/devguard.py) - không còn worker mồ côi.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCH = [ROOT / "app"]
EXTRA = [ROOT / ".env"]
STOP_TIMEOUT = 8.0


def snapshot() -> dict[Path, float]:
    out = {}
    for base in WATCH:
        for p in base.rglob("*.py"):
            try:
                out[p] = p.stat().st_mtime
            except OSError:
                pass
    for p in EXTRA:
        if p.exists():
            out[p] = p.stat().st_mtime
    return out


def start(port: int, host: str) -> subprocess.Popen:
    env = {**os.environ, "DEV_PARENT_PID": str(os.getpid()), "PYTHONUNBUFFERED": "1"}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", host, "--port", str(port)],
                            cwd=ROOT, env=env, creationflags=flags)


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        # uvicorn bắt SIGBREAK (Windows) / SIGTERM: tắt êm, đóng kết nối DB, dừng polling Telegram
        proc.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM)
    except (OSError, ValueError):
        pass
    try:
        proc.wait(STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        print(f"[dev] server chưa dừng sau {STOP_TIMEOUT:.0f}s, dừng cứng", flush=True)
        proc.kill()
        proc.wait()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # console Windows (cp1252) không in được tiếng Việt
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    seen = snapshot()
    proc = start(args.port, args.host)
    print(f"[dev] theo dõi {len(seen)} file, server pid {proc.pid}", flush=True)
    try:
        while True:
            time.sleep(1.0)
            now = snapshot()
            changed = [p for p in now.keys() | seen.keys() if now.get(p) != seen.get(p)]
            if changed:
                seen = now
                print(f"[dev] thay đổi: {', '.join(str(p.relative_to(ROOT)) for p in changed[:3])} - khởi động lại", flush=True)
                stop(proc)
                proc = start(args.port, args.host)
            elif proc.poll() is not None:
                # server thoát (thường do lỗi cú pháp / import): chờ sửa file rồi chạy lại
                print(f"[dev] server dừng (mã {proc.returncode}), chờ sửa code để chạy lại", flush=True)
                while snapshot() == seen:
                    time.sleep(1.0)
                seen = snapshot()
                proc = start(args.port, args.host)
    except KeyboardInterrupt:
        pass
    finally:
        stop(proc)


if __name__ == "__main__":
    main()
