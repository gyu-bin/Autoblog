from __future__ import annotations

import os
import shutil
import traceback
from pathlib import Path


def _print_result(name: str, status: str, msg: str = "") -> None:
    line = f"[{status}] {name}"
    if msg:
        line += f" - {msg}"
    print(line)


def test_config() -> tuple[bool, str]:
    try:
        from config import AppConfig

        cfg = AppConfig()
        cfg.load()
        assert "ai_provider" in cfg.data
        missing = cfg.validate()
        assert isinstance(missing, list)
        # save/load roundtrip
        cfg.data["ai_provider"] = "gemini"
        cfg.save()
        cfg2 = AppConfig()
        cfg2.load()
        assert cfg2.data.get("ai_provider") == "gemini"
        return True, "load/save/validate OK"
    except Exception as e:
        return False, str(e)


def test_ai_writer() -> tuple[str, str]:
    try:
        from ai_writer import test_api_connection

        providers = ["gemini", "claude", "openai"]
        any_key = any(
            os.getenv(k)
            for k in [
                "GEMINI_API_KEY",
                "CLAUDE_API_KEY",
                "OPENAI_API_KEY",
            ]
        )
        if not any_key:
            return "SKIP", "API 키 없음(.env 설정 시 테스트)"

        # 설정된 키가 있는 provider만 테스트
        for p, k in [("gemini", "GEMINI_API_KEY"), ("claude", "CLAUDE_API_KEY"), ("openai", "OPENAI_API_KEY")]:
            if os.getenv(k):
                ok, msg = test_api_connection(p)
                if ok:
                    return "PASS", msg
                # 쿼터/레이트리밋은 환경 이슈라 FAIL 대신 SKIP 처리
                low = (msg or "").lower()
                if "quota" in low or "rate" in low or "429" in low or "exceeded your current quota" in low:
                    return "SKIP", msg
                return "FAIL", msg

        return "SKIP", "환경변수는 있지만 인식 실패"
    except Exception as e:
        return "FAIL", str(e)


def test_blog_analyzer() -> tuple[str, str]:
    try:
        from blog_analyzer import RSSFetchError, fetch_rss_posts, style_to_system_prompt

        try:
            posts = fetch_rss_posts("naver")
        except RSSFetchError as e:
            # 네트워크/프록시/차단 등 외부요인으로 실패할 수 있어 SKIP 처리
            return "SKIP", f"RSS 테스트 스킵: {e}"

        if not (isinstance(posts, list) and len(posts) > 0):
            return "SKIP", "RSS 글이 비어있어 스킵"

        sp = style_to_system_prompt(
            {
                "tone": "친근",
                "style": "구어체",
                "paragraph": "짧게",
                "emoji": "적당히",
                "vocabulary": "쉬움",
                "greeting": "안녕하세요",
                "closing": "감사합니다",
                "characteristics": ["예시", "체크리스트"],
            }
        )
        assert "어조" in sp and "문체" in sp
        return "PASS", f"rss {len(posts)} posts OK"
    except Exception as e:
        return "FAIL", str(e)


def test_excel_handler(tmp_dir: Path) -> tuple[bool, str]:
    try:
        from excel_handler import ExcelHandler

        xlsx = tmp_dir / "posting.xlsx"
        ExcelHandler.create_sample(xlsx)
        eh = ExcelHandler(xlsx)
        rows = eh.load_rows()
        assert len(rows) >= 1
        pending = eh.get_pending_rows()
        assert len(pending) >= 1
        r0 = pending[0]["row"]
        eh.update_row(r0, status="대기", content="테스트", timestamp="2000-01-01 00:00:00")
        rows2 = eh.load_rows()
        assert any(r["row"] == r0 for r in rows2)
        return True, "create/load/update/pending OK"
    except Exception as e:
        return False, str(e)


def test_naver_poster_dry() -> tuple[bool, str]:
    try:
        from naver_poster import NaverPoster

        poster = NaverPoster("dummy", "dummy", headless=True)
        d = poster.start_driver()
        # 최소한 webdriver 속성 제거 스크립트가 등록되었는지(완전 검증은 불가)
        d.get("https://example.com")
        poster.close()
        return True, "driver start/headless OK"
    except Exception as e:
        return False, str(e)


def main() -> None:
    results: list[tuple[str, str, str]] = []  # (name, status, msg)

    ok, msg = test_config()
    results.append(("test_config", "PASS" if ok else "FAIL", msg))

    st, msg = test_ai_writer()
    results.append(("test_ai_writer", st, msg))

    st, msg = test_blog_analyzer()
    results.append(("test_blog_analyzer", st, msg))

    tmp_dir = Path(__file__).with_name(".tmp_test")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    ok, msg = test_excel_handler(tmp_dir)
    results.append(("test_excel_handler", "PASS" if ok else "FAIL", msg))

    ok, msg = test_naver_poster_dry()
    results.append(("test_naver_poster_dry", "PASS" if ok else "FAIL", msg))

    # tmp 정리
    try:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception:
        pass

    print("\n=== 결과 ===")
    for name, st2, msg2 in results:
        _print_result(name, st2, msg2)

    total = len(results)
    pass_n = sum(1 for _, st2, _ in results if st2 == "PASS")
    fail_n = sum(1 for _, st2, _ in results if st2 == "FAIL")
    skip_n = sum(1 for _, st2, _ in results if st2 == "SKIP")
    print(f"\n요약: PASS {pass_n}/{total}, FAIL {fail_n}, SKIP {skip_n}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("[FAIL] test_all - 예외 발생")
        print(traceback.format_exc())

