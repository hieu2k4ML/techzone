@echo off
rem Chạy tiếp lần đánh giá live đang dở (baseline 300 case) mỗi ngày khi quota Gemini hồi.
rem Mã lần chạy lấy từ evals\runs\current_live_run.txt. Xong hết case thì runner báo DONE, lần sau không còn gì để chạy.
rem Đăng ký: schtasks /Create /TN "TechZone eval live" /SC DAILY /ST 15:30 /TR "D:\multiagent\scripts\eval_daily.cmd"
cd /d %~dp0..
if not exist evals\runs\current_live_run.txt exit /b 0
set /p RUN_ID=<evals\runs\current_live_run.txt
set PYTHONIOENCODING=utf-8
rem Ngân sách 380 lần gọi / ngày: chừa quota cho chatbot thật (gói miễn phí ~500 request / ngày / model)
.venv\Scripts\python.exe -m evals.e2e.run --mode live --resume %RUN_ID% --max-llm-calls 380 >> evals\runs\%RUN_ID%.log 2>&1
