from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill


@dataclass
class RowItem:
    row: int
    title: str
    hint: str
    status: str
    content: str


class ExcelHandler:
    def __init__(self, filepath: str | Path):
        self.filepath = Path(filepath)
        if not self.filepath.exists():
            raise FileNotFoundError(f"엑셀 파일이 없습니다: {self.filepath}")

    def load_rows(self) -> list[dict[str, Any]]:
        try:
            wb = load_workbook(self.filepath)
            ws = wb.active
            items: list[dict[str, Any]] = []
            for r in range(2, ws.max_row + 1):
                title = (ws.cell(row=r, column=1).value or "").strip()
                if not title:
                    continue
                hint = (ws.cell(row=r, column=2).value or "").strip()
                status = (ws.cell(row=r, column=3).value or "").strip()
                content = (ws.cell(row=r, column=4).value or "").strip()
                items.append({"row": r, "title": title, "hint": hint, "status": status or "대기", "content": content})
            return items
        except Exception as e:
            raise RuntimeError(f"엑셀 로드 실패: {e}") from e

    def update_row(
        self,
        row_num: int,
        status: str | None = None,
        content: str | None = None,
        timestamp: str | None = None,
    ) -> None:
        try:
            wb = load_workbook(self.filepath)
            ws = wb.active
            if status is not None:
                ws.cell(row=row_num, column=3).value = status
            if content is not None:
                ws.cell(row=row_num, column=4).value = content
            if timestamp is not None:
                ws.cell(row=row_num, column=5).value = timestamp
            wb.save(self.filepath)
        except PermissionError as e:
            raise PermissionError(
                f"엑셀 파일이 열려 있어 저장할 수 없습니다. 파일을 닫고 다시 시도하세요: {self.filepath}"
            ) from e
        except Exception as e:
            raise RuntimeError(f"엑셀 업데이트 실패(row={row_num}): {e}") from e

    def mark_done(self, row_num: int) -> None:
        self.update_row(row_num, status="포스팅완료", timestamp=_now_str())

    def mark_error(self, row_num: int, error_msg: str) -> None:
        msg = (error_msg or "")[:30]
        self.update_row(row_num, status=f"오류: {msg}", timestamp=_now_str())

    def mark_generated(self, row_num: int, content: str) -> None:
        self.update_row(row_num, status="생성완료", content=content, timestamp=_now_str())

    def get_pending_rows(self) -> list[dict[str, Any]]:
        rows = self.load_rows()
        pending: list[dict[str, Any]] = []
        for r in rows:
            st = (r.get("status") or "").strip()
            if st in ("", "대기"):
                pending.append(r)
        return pending

    @staticmethod
    def create_sample(filepath: str | Path) -> Path:
        filepath = Path(filepath)
        wb = Workbook()
        ws = wb.active
        ws.title = "posting"

        headers = ["제목", "참고내용", "상태", "생성된 본문", "처리일시"]
        ws.append(headers)

        header_font = Font(bold=True)
        header_fill = PatternFill(start_color="EDEDED", end_color="EDEDED", fill_type="solid")
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col)
            cell.font = header_font
            cell.fill = header_fill

        sample_titles = [
            "아이폰 배터리 수명 늘리는 방법",
            "다이어트 식단 추천 (현실적으로 유지하는 법)",
            "2026년 재테크 초보 투자 전략",
            "ChatGPT 활용법 업무 자동화 팁",
            "국내 여행지 추천 (주말 1박2일)",
        ]
        for t in sample_titles:
            ws.append([t, "", "", "", ""])

        ws.column_dimensions["A"].width = 34
        ws.column_dimensions["B"].width = 60
        ws.column_dimensions["C"].width = 14
        ws.column_dimensions["D"].width = 80
        ws.column_dimensions["E"].width = 22

        filepath.parent.mkdir(parents=True, exist_ok=True)
        wb.save(filepath)
        return filepath

    def get_stats(self) -> dict[str, int]:
        rows = self.load_rows()
        total = len(rows)
        stats = {"total": total, "대기": 0, "생성완료": 0, "포스팅완료": 0, "오류": 0}
        for r in rows:
            st = (r.get("status") or "").strip()
            if st.startswith("오류"):
                stats["오류"] += 1
            elif st in stats:
                stats[st] += 1
            else:
                # 기타 상태는 무시
                pass
        return stats


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

