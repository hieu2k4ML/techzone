"""Các workflow / capability của hệ thống, được Supervisor gọi:

- case_resolution: Autonomous Case Resolution - tự giải quyết yêu cầu (hoàn tiền, đổi, bảo hành, huỷ đơn, đổi địa chỉ)
  từ đầu đến cuối qua Action Gateway.
- counterfactual: Counterfactual Analysis - mô phỏng và so sánh các phương án giải quyết.
- proactive: Proactive Customer Support - chủ động phát hiện vấn đề (giao trễ, đơn treo, SLA...) và đề xuất xử lý.
- root_cause: Root Cause Analysis - tìm nguyên nhân gốc rễ của nhiều khiếu nại.
- knowledge_gaps: Knowledge Gap Discovery - tìm lỗ hổng trong hệ thống tri thức.
- ops: Supervisor vận hành - quyết định khi nào chạy các workflow trên và ghi lại lý do.
"""
