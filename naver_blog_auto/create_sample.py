from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


def create_posting_sample_xlsx(output_path: str | Path = "posting_sample.xlsx") -> Path:
    output_path = Path(output_path)

    wb = Workbook()
    ws = wb.active
    ws.title = "posting"

    headers = ["제목", "참고내용", "상태"]
    ws.append(headers)

    header_font = Font(bold=True)
    header_fill = PatternFill(start_color="EDEDED", end_color="EDEDED", fill_type="solid")
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill

    # 샘플 키워드 5개(검색량 높은 주제 예시)
    sample_titles = [
        "아이폰 배터리 수명 늘리는 방법",
        "다이어트 식단 추천 (현실적으로 유지하는 법)",
        "2026년 재테크 초보 투자 전략",
        "ChatGPT 활용법 업무 자동화 팁",
        "국내 여행지 추천 (주말 1박2일)",
    ]

    for title in sample_titles:
        ws.append([title, "", ""])

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 60
    ws.column_dimensions["C"].width = 14

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    path = create_posting_sample_xlsx("posting_sample.xlsx")
    print(f"샘플 엑셀 생성 완료: {path.resolve()}")
