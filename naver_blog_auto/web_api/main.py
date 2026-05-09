from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import threading
import time
import random
import urllib.parse
import base64
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import requests

# 기존 모듈 재사용 (프로젝트 루트에 있으므로 import 가능)
from ai_writer import (
    APIKeyError,
    BlogGenerationError,
    ProviderNotSupportedError,
    build_system_prompt,
    generate_post,
    test_api_connection,
)
from blog_analyzer import analyze_style, fetch_rss_posts
from config import config
from excel_handler import ExcelHandler

try:
    from playwright.sync_api import sync_playwright  # type: ignore
except Exception:  # pragma: no cover
    sync_playwright = None  # type: ignore

try:
    import pytesseract  # type: ignore
    from PIL import Image  # type: ignore
except Exception:  # pragma: no cover
    pytesseract = None  # type: ignore
    Image = None  # type: ignore


ROOT = Path(__file__).resolve().parents[1]
UPLOAD_DIR = ROOT / "web_api" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
IMAGES_DIR = UPLOAD_DIR / "images"
IMAGES_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR = UPLOAD_DIR / "media"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
# 네이버 스마트스토어 전용 영구 Chrome 프로필 — 사용자가 첫 1회만 보안확인/로그인/2단계 인증을
# 화면에서 직접 통과하면, 그 쿠키·디바이스 신뢰가 이 폴더에 저장되어 다음부터는 자동으로 통과됩니다.
NAVER_PROFILE_DIR = ROOT / "web_api" / ".chrome_profile_naver"
NAVER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

# 상품 링크 Playwright 캡처 중 프론트 «취소»와 연동
_store_capture_cancel = threading.Event()


class StoreCaptureCancelled(Exception):
    """사용자가 상품 캡처/생성을 취소함."""

    pass


app = FastAPI(title="naver_blog_auto web api")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 업로드 파일(이미지 등) 정적 제공
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


LOG_PATH = ROOT / "web_api" / "server.log"
_log_lock = threading.Lock()


def log(message: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] [{level}] {message}"
    with _log_lock:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        LOG_PATH.write_text((LOG_PATH.read_text(encoding="utf-8", errors="ignore") if LOG_PATH.exists() else "") + line + "\n", encoding="utf-8")


def _effective_blog_style(override: dict[str, Any] | None) -> dict[str, Any]:
    """웹에서 넘긴 스타일이 있으면 우선, 없으면 서버 메모리(settings 로드값) 사용."""
    if isinstance(override, dict) and override:
        return override
    return config.data.get("blog_style") or {}


def _parse_blog_style_json(raw: str | None) -> dict[str, Any] | None:
    if not raw or not str(raw).strip():
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _page_requires_naver_login(page: Any) -> bool:
    """상품 페이지 등에도 id=#id 요소가 있을 수 있어, 네이버 로그인 폼/URL로만 판별합니다."""
    u = (page.url or "").lower()
    if "nid.naver.com" in u:
        if any(k in u for k in ("nidlogin.login", "nidlogin", "cert.login")):
            return True
    try:
        if page.locator("#frmNIDLogin").count() > 0:
            return True
    except Exception:
        pass
    return False


def _interruptible_page_wait(page: Any, ms: int, cancel_event: threading.Event | None, chunk_ms: int = 450) -> bool:
    """취소되면 False."""
    if cancel_event is None:
        page.wait_for_timeout(ms)
        return True
    remaining = int(ms)
    while remaining > 0:
        if cancel_event.is_set():
            return False
        step = min(chunk_ms, remaining)
        page.wait_for_timeout(step)
        remaining -= step
    return True


def _try_check_naver_keep_login(page: Any) -> None:
    """로그인 상태 유지 체크 → storage_state로 불러올 때 세션 유지에 도움."""
    try:
        lbl = page.get_by_role("checkbox", name=re.compile(r"로그인\s*상태\s*유지"))
        if lbl.count() > 0 and not lbl.first.is_checked():
            lbl.first.check()
            return
    except Exception:
        pass
    try:
        kp = page.locator('input#keep[type="checkbox"]')
        if kp.count() > 0:
            el = kp.first
            if el.is_visible() and not el.is_checked():
                el.check()
    except Exception:
        pass


def _copy_text_to_system_clipboard(text: str) -> bool:
    """브라우저 창에 실제 Cmd/Ctrl+V 붙여넣기가 되도록 OS 클립보드에 넣습니다."""
    try:
        sysname = platform.system()
        if sysname == "Darwin":
            p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
            p.communicate(text.encode("utf-8"))
            return p.returncode == 0
        if sysname == "Windows":
            subprocess.run(["clip"], input=text.encode("utf-16le"), check=False)
            return True
        for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), check=False, timeout=8)
                return True
            except FileNotFoundError:
                continue
            except Exception:
                continue
    except Exception:
        return False
    return False


def _naver_login_target(page: Any) -> Any:
    """로그인 폼이 iframe 안에 있으면 해당 프레임을 반환."""
    try:
        if page.locator("input#id").count() > 0:
            return page
    except Exception:
        pass
    for fr in page.frames:
        try:
            if fr.locator("input#id").count() > 0:
                return fr
        except Exception:
            continue
    return page


def _fill_naver_login_field(target: Any, selector: str, text: str, mod: str, success_mode: bool) -> None:
    """
    네이버 nid 로그인창은 일반 fill/클립보드만으로 값이 안 들어가는 경우가 많아
    여러 방식을 순서대로 시도합니다.
    """
    loc = target.locator(selector).first
    loc.wait_for(state="visible", timeout=15000)
    loc.click(timeout=6000)
    target.wait_for_timeout(220)
    target.keyboard.press(f"{mod}+a")
    target.wait_for_timeout(90)

    # 1) HTMLInputElement.prototype.value 세터 + 이벤트 (가장 잘 먹는 편)
    try:
        applied = target.evaluate(
            """([sel, val]) => {
              const el = document.querySelector(sel);
              if (!el) return false;
              el.focus();
              const proto = Object.getPrototypeOf(el);
              const desc = Object.getOwnPropertyDescriptor(proto, 'value');
              if (desc && desc.set) desc.set.call(el, val);
              else el.value = val;
              el.dispatchEvent(new Event('input', { bubbles: true }));
              el.dispatchEvent(new Event('change', { bubbles: true }));
              try {
                el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertFromPaste', data: val }));
              } catch (e) {}
              return true;
            }""",
            [selector, text],
        )
        if applied:
            target.wait_for_timeout(280)
            return
    except Exception:
        pass

    # 2) Playwright fill(force)
    try:
        loc.fill(text, force=True, timeout=4000)
        target.wait_for_timeout(260)
        return
    except Exception:
        pass

    # 3) OS 클립보드 + 붙여넣기
    if _copy_text_to_system_clipboard(text):
        target.wait_for_timeout(140)
        target.keyboard.press(f"{mod}+v")
        target.wait_for_timeout(380)
        return

    # 4) 브라우저 clipboard API + 붙여넣기
    try:
        target.evaluate("v => navigator.clipboard.writeText(v)", text)
        target.keyboard.press(f"{mod}+v")
        target.wait_for_timeout(380)
        return
    except Exception:
        pass

    # 5) 마지막: 한 글자씩
    loc.click(timeout=4000)
    target.keyboard.type(text, delay=48 if success_mode else 28)


def _try_click_in_frames(page: Any) -> None:
    """상세정보 펼쳐보기 버튼이 iframe 내부에 있을 때를 대비한 탐색."""
    for fr in page.frames:
        try:
            found = fr.evaluate(
                """() => {
                    const all = Array.from(document.querySelectorAll('button, a, [role="button"]'));
                    const btn = all.find(el => {
                        const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                        return t.includes('펼쳐보기');
                    });
                    if (!btn) return false;
                    btn.scrollIntoView({behavior: 'instant', block: 'center'});
                    btn.click();
                    return true;
                }"""
            )
            if found:
                return
        except Exception:
            continue
    raise Exception("iframe에서도 펼쳐보기 버튼 없음")


def _js_click_expand(page: Any) -> None:
    """JavaScript로 '펼쳐보기' 버튼을 직접 찾아 scrollIntoView 후 클릭."""
    result = page.evaluate(
        """() => {
            const all = Array.from(document.querySelectorAll('button, a, [role="button"], span, div'));
            // '상세정보 + 펼쳐보기' 둘 다 포함 우선
            let btn = all.find(el => {
                const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                return t.includes('상세정보') && t.includes('펼쳐보기');
            });
            // 없으면 '펼쳐보기'만 포함
            if (!btn) {
                btn = all.find(el => {
                    const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                    return t.includes('펼쳐보기');
                });
            }
            if (!btn) return false;
            btn.scrollIntoView({behavior: 'instant', block: 'center'});
            btn.click();
            return true;
        }"""
    )
    if not result:
        raise Exception("JS querySelector: 펼쳐보기 버튼 없음")


def _dismiss_smartstore_lightbox(page: Any) -> None:
    """상품 이미지 뷰어(8/29 등)나 레이어가 열려 있으면 상세 버튼 클릭이 막힘."""
    for _ in range(5):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(280)
        except Exception:
            pass
        for sel in ("button:has-text('닫기')", "[aria-label='닫기']", "[aria-label='close']", "button.close"):
            try:
                el = page.locator(sel).first
                if el.is_visible():
                    el.click(timeout=1200)
                    page.wait_for_timeout(400)
            except Exception:
                pass


def _dismiss_coupang_overlay(page: Any) -> None:
    """쿠팡: 앱설치 유도/지역설정/쿠폰 팝업 등 자주 뜨는 레이어를 ESC + 닫기 버튼으로 정리."""
    for _ in range(3):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(220)
        except Exception:
            pass
        for sel in (
            "button:has-text('닫기')",
            "[aria-label='닫기']",
            "[aria-label='close']",
            ".pop-close",
            ".close",
            ".btn-close",
            "button:has-text('나중에')",
            "button:has-text('괜찮아요')",
            "button:has-text('취소')",
        ):
            try:
                el = page.locator(sel).first
                if el.is_visible():
                    el.click(timeout=1000)
                    page.wait_for_timeout(280)
            except Exception:
                pass


def _click_coupang_review_tab(page: Any) -> None:
    """쿠팡 상품평 탭으로 이동(없으면 페이지 내 리뷰 영역으로 스크롤)."""
    candidates = (
        "li#btfTab a:has-text('상품평')",
        "li#btfTab a:has-text('리뷰')",
        "a:has-text('상품평')",
        "a:has-text('리뷰')",
        "button:has-text('상품평')",
        "button:has-text('리뷰')",
    )
    for sel in candidates:
        try:
            el = page.locator(sel).first
            if el.count() > 0 and el.is_visible():
                el.click(timeout=1500)
                page.wait_for_timeout(900)
                return
        except Exception:
            continue
    # 탭 클릭 실패 → 리뷰 영역까지 스크롤
    for sel in ("#productReview", "section.sdp-review", "[class*='ReviewArea']"):
        try:
            el = page.locator(sel).first
            if el.count() > 0:
                el.scroll_into_view_if_needed(timeout=1500)
                page.wait_for_timeout(700)
                return
        except Exception:
            continue


class ConfigPayload(BaseModel):
    naver_id: str | None = None
    naver_pw: str | None = None
    ai_provider: str | None = None
    gemini_api_key: str | None = None
    claude_api_key: str | None = None
    openai_api_key: str | None = None
    publish_type: str | None = None
    post_delay_sec: int | None = None
    type_delay_sec: float | None = None
    max_tokens: int | None = None
    custom_prompt: str | None = None
    excel_path: str | None = None
    output_dir: str | None = None


class GeneratePayload(BaseModel):
    title: str
    hint: str | None = ""
    provider: str | None = None


class AnalyzePayload(BaseModel):
    text: str | None = None
    blog_id: str | None = None
    provider: str | None = None


class StoreSummarizePayload(BaseModel):
    url: str
    provider: str | None = None
    tone: str | None = "purchase"  # 구매유도형 고정(추후 확장)
    use_visual: bool | None = False  # Playwright 스크린샷 기반(상세 이미지 포함)
    use_ocr: bool | None = False     # OCR로 상세 이미지 텍스트 추출(옵션)
    include_reviews: bool | None = True  # 리뷰까지 함께 요약
    success_mode: bool | None = True     # 성공률 우선(느려도 됨): headful + 느린 동작 + 우회 스크립트
    max_detail_shots: int | None = 300   # 상세 캡처 최대 장수(끝 도달 전까지)
    max_review_shots: int | None = 150   # 리뷰 캡처 최대 장수(끝 도달 전까지)
    blog_style: dict[str, Any] | None = None  # 웹에서 분석·보관한 스타일(요청 시 서버 설정보다 우선)


class StoreComparePayload(BaseModel):
    """두 상품 URL을 받아 비교 글을 생성합니다."""

    url_a: str
    url_b: str
    provider: str | None = None
    use_visual: bool | None = True
    use_ocr: bool | None = False
    include_reviews: bool | None = True
    success_mode: bool | None = True
    # 비교는 토큰/시간 폭증을 막기 위해 한 상품당 캡처 장수를 보수적으로 잡음
    max_detail_shots: int | None = 60
    max_review_shots: int | None = 30
    # 비전 모델로 보낼 상품당 대표 스크린샷 개수(상한)
    max_vision_shots_per_item: int | None = 3
    blog_style: dict[str, Any] | None = None


def _safe_filename(name: str) -> str:
    name = name.strip()
    name = re.sub(r"[^a-zA-Z0-9가-힣._-]+", "_", name)
    return name[:80] or "file"


def _extract_meta(html: str) -> dict[str, Any]:
    def meta(prop: str) -> str:
        # property / name 둘 다 탐색
        m = re.search(rf'<meta[^>]+property="{re.escape(prop)}"[^>]+content="([^"]+)"', html, flags=re.I)
        if not m:
            m = re.search(rf'<meta[^>]+name="{re.escape(prop)}"[^>]+content="([^"]+)"', html, flags=re.I)
        return (m.group(1).strip() if m else "")

    title = meta("og:title") or meta("twitter:title")
    desc = meta("og:description") or meta("description") or meta("twitter:description")

    images: list[str] = []
    for m in re.finditer(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html, flags=re.I):
        u = (m.group(1) or "").strip()
        if u and u not in images:
            images.append(u)

    # JSON-LD (Product) 시도
    price = ""
    brand = ""
    sku = ""
    try:
        for m in re.finditer(r'<script[^>]+type="application/ld\+json"[^>]*>([\s\S]*?)</script>', html, flags=re.I):
            raw = (m.group(1) or "").strip()
            if not raw:
                continue
            data = json.loads(raw)
            candidates = data if isinstance(data, list) else [data]
            for obj in candidates:
                if not isinstance(obj, dict):
                    continue
                if obj.get("@type") not in ("Product", "ProductGroup"):
                    continue
                brand_val = obj.get("brand")
                if isinstance(brand_val, dict):
                    brand = brand or (brand_val.get("name") or "")
                elif isinstance(brand_val, str):
                    brand = brand or brand_val
                sku = sku or (obj.get("sku") or "")
                offers = obj.get("offers")
                if isinstance(offers, dict):
                    price = price or (str(offers.get("price") or "")).strip()
                break
    except Exception:
        pass

    return {
        "title": title,
        "description": desc,
        "images": images[:8],
        "price": price,
        "brand": brand,
        "sku": sku,
    }


_store_cache: dict[str, dict[str, Any]] = {}


def _detect_store_site(url: str) -> str:
    """상품 링크가 어느 쇼핑몰인지 판별. 'naver' | 'coupang' | 'unknown'."""
    try:
        host = (urllib.parse.urlsplit(url).netloc or "").lower()
    except Exception:
        return "unknown"
    if "coupang.com" in host:
        return "coupang"
    if "naver.com" in host:
        return "naver"
    return "unknown"


def _resolve_coupang_short_link(url: str, timeout: int = 8) -> str:
    """
    쿠팡 파트너스 단축링크(link.coupang.com/a/..., link.coupang.com/re/...)는
    중간 리다이렉트 페이지라서 og 메타가 안 나옵니다. HTTP 리다이렉트를 따라가
    최종 coupang.com/vp/products/... URL을 반환합니다. 실패 시 원본 그대로 반환.
    """
    try:
        host = (urllib.parse.urlsplit(url).netloc or "").lower()
        if "link.coupang.com" not in host:
            return url
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        final_url = (resp.url or "").strip()
        if final_url and "coupang.com" in (urllib.parse.urlsplit(final_url).netloc or ""):
            return final_url
    except Exception:
        pass
    return url


def _normalize_url(url: str) -> str:
    """
    네이버/쿠팡 계열 URL은 추적 파라미터가 많아 동일 링크 반복 호출 시 캐시 미스/차단이 잦음.
    핵심 파라미터만 남기고 정규화한다. 쿠팡 단축링크는 최종 상세 URL로 풀이한다.
    """
    try:
        # 단축링크면 먼저 최종 상세 URL로 풀이
        if "link.coupang.com" in (urllib.parse.urlsplit(url).netloc or "").lower():
            url = _resolve_coupang_short_link(url)

        u = urllib.parse.urlsplit(url)
        host = (u.netloc or "").lower()
        q = urllib.parse.parse_qsl(u.query, keep_blank_values=True)

        # 공통 광고/추적 파라미터 제거
        drop_common = {
            "NaPm", "nvMid", "from",
            "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
        }
        kept = [(k, v) for (k, v) in q if k not in drop_common]

        if "smartstore.naver.com" in host:
            # 스마트스토어는 환경에 따라 앱/모바일 유도 페이지로 떨어질 수 있어 PC 선호를 강제
            kept = [(k, v) for (k, v) in kept if k not in {"site_preference", "device"}]
            kept.append(("site_preference", "pc"))
            kept.append(("device", "pc"))
        elif "coupang.com" in host:
            # 쿠팡 광고/노출 추적 파라미터 정리. itemId/vendorItemId는 옵션 식별용이라 보존.
            drop_coupang = {
                "src", "spec", "addtag", "ctag", "lptag", "itime", "pageType",
                "pageValue", "wPcid", "wRef", "wTime", "redirect", "isAddedCart",
                "searchId", "requestid", "traceid", "placementid", "fromPage",
                "campaignType", "landing", "landingProductId", "clickBeacon",
                "rank", "sourceType", "puidType", "puid",
            }
            kept = [(k, v) for (k, v) in kept if k not in drop_coupang]

        new_q = urllib.parse.urlencode(kept, doseq=True)
        return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, new_q, ""))
    except Exception:
        return url


def _fetch_with_backoff(url: str, headers: dict[str, str], timeout: int = 12, max_attempts: int = 5) -> str:
    last_exc: Exception | None = None
    last_status: int | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            last_status = resp.status_code
            if resp.status_code == 429:
                # Retry-After 우선, 없으면 지수 백오프 + jitter
                ra = resp.headers.get("Retry-After")
                if ra and ra.isdigit():
                    wait_s = min(60, max(3, int(ra)))
                else:
                    wait_s = min(60, (2 ** (attempt - 1)) * 2 + random.uniform(0.2, 1.2))
                time.sleep(wait_s)
                continue

            resp.raise_for_status()
            return resp.text
        except requests.RequestException as e:
            last_exc = e
            try:
                # 일부 예외는 response를 들고 있음
                r = getattr(e, "response", None)
                if r is not None:
                    last_status = getattr(r, "status_code", last_status)
            except Exception:
                pass
            # 403/5xx도 잠깐 쉬고 재시도 (차단/일시 장애 대비)
            wait_s = min(20, attempt * 2 + random.uniform(0.2, 1.2))
            time.sleep(wait_s)
            continue

    msg = repr(last_exc) if last_exc else "fetch failed"
    if last_status is not None:
        msg = f"status={last_status} {msg}"
    raise requests.RequestException(msg)


def _fetch_via_allorigins(url: str, headers: dict[str, str], timeout: int = 15) -> str:
    proxied = "https://api.allorigins.win/raw?url=" + urllib.parse.quote(url, safe="")
    resp = requests.get(proxied, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.text


def _build_store_hint(url: str, meta: dict[str, Any]) -> str:
    lines = [
        "아래는 사용자가 제공한 상품 링크입니다. 링크의 정보를 바탕으로 '상품소개 및 구매유도형' 블로그 글을 작성하세요.",
        "과장 광고 문구는 피하고, 실제로 도움이 되는 구매 가이드처럼 써주세요.",
        "가격/혜택/재고는 변동될 수 있으니 '최신 정보는 링크에서 확인' 문장을 자연스럽게 포함하세요.",
        "중요: 근거(추출된 정보/OCR/리뷰 발췌/이미지) 없이 임의로 스펙/수치/인증/원산지 등을 만들어내지 마세요. 모르면 '상세페이지에서 확인'으로 처리하세요.",
        "분량: 최소 1,800자 이상. 섹션을 풍부하게 구성하세요.",
        "",
        f"[상품 링크]\n{url}",
        "",
        "[추출된 정보]",
        f"- 상품명: {meta.get('title','')}",
        f"- 요약: {meta.get('description','')}",
        f"- 브랜드: {meta.get('brand','')}",
        f"- SKU: {meta.get('sku','')}",
        f"- 가격(추정): {meta.get('price','')}",
    ]
    imgs = meta.get("images") or []
    if imgs:
        lines += ["- 대표 이미지(참고):"] + [f"  - {u}" for u in imgs]
    lines += [
        "",
        "[작성 포인트]",
        "- 문제/니즈 → 해결 포인트(이 상품이 좋은 이유) → 핵심 기능/스펙 정리 → 리뷰 요약(장단점) → 추천 대상/비추천 대상 → 구매 팁(옵션/사이즈/설치/주의사항) → 결론/구매 유도(자연스럽게)",
        "- '지금 사세요' 같은 노골적 표현 대신, '이런 분들께 특히 잘 맞아요' 톤으로 설득하세요.",
        "- 아래 섹션을 반드시 포함(마크다운):",
        "  1) # 제목",
        "  2) ## 한 줄 결론(누구에게 좋은지)",
        "  3) ## 이런 고민이 있다면(니즈)",
        "  4) ## 이 제품이 해주는 것(핵심 포인트 3~6개)",
        "  5) ## 스펙/구성/옵션 정리(가능하면 표로)",
        "  6) ## 리뷰에서 많이 나오는 포인트(장점/아쉬움/주의점)",
        "  7) ## 추천 대상 / 비추천 대상",
        "  8) ## 구매 팁(옵션 선택, 설치/사용, 배송/교환 등)",
        "  9) ## 마무리(자연스러운 구매 유도 + 링크 안내)",
        "",
        "[이미지 처리 규칙]",
        "- 결과 글에는 실제 이미지/영상 태그를 넣지 마세요.",
        "- 대신 필요한 위치에 아래 형태의 안내 문구만 넣으세요:",
        "  - [이미지 자리] 여기에 '제품 전체샷/디테일/사용 장면/구성품' 이미지 넣기",
        "  - [영상 자리] 여기에 '사용 영상/언박싱 클립' 넣기",
    ]
    return "\n".join(lines).strip()


def _capture_store_screenshots(url: str, out_dir: Path, max_shots: int = 7) -> list[Path]:
    if sync_playwright is None:
        raise RuntimeError("playwright가 설치되지 않았습니다. `./web_api/run_dev.sh`로 실행 후 다시 시도하세요.")

    out_dir.mkdir(parents=True, exist_ok=True)
    shots: list[Path] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 720}, locale="ko-KR")
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1200)

        # "상세정보 펼쳐보기"가 있으면 클릭해서 펼친 뒤 캡처 (페이지마다 텍스트/DOM이 달라서 여러 방식으로 시도)
        try:
            # 텍스트 기반
            btn = page.get_by_text("상세정보 펼쳐보기")
            if btn:
                btn.first.click(timeout=1500)
                page.wait_for_timeout(800)
        except Exception:
            pass
        try:
            # aria/role 기반
            page.get_by_role("button", name=re.compile("상세정보.*펼쳐보기")).click(timeout=1500)
            page.wait_for_timeout(800)
        except Exception:
            pass
        try:
            # 페이지가 접히는 영역이면 dropdown/summary가 있을 수 있음
            page.locator("text=/상세정보\\s*펼쳐보기/").first.click(timeout=1500)
            page.wait_for_timeout(800)
        except Exception:
            pass

        # 스마트스토어는 스크롤에 따라 상세가 로딩되는 경우가 많아 여러 번 캡처
        for i in range(max_shots):
            path = out_dir / f"shot_{i+1:02d}.png"
            page.screenshot(path=str(path), full_page=False)
            shots.append(path)
            page.evaluate("window.scrollBy(0, Math.floor(window.innerHeight * 0.85));")
            page.wait_for_timeout(900)

        ctx.close()
        browser.close()

    return shots


def _click_review_tab(page) -> None:
    # 스마트스토어/스토어 페이지에서 "리뷰" 탭으로 이동 시도
    for _ in range(2):
        try:
            page.get_by_role("tab", name=re.compile("리뷰")).click(timeout=1200)
            page.wait_for_timeout(900)
            return
        except Exception:
            pass
        try:
            page.get_by_role("link", name=re.compile("리뷰")).click(timeout=1200)
            page.wait_for_timeout(900)
            return
        except Exception:
            pass
        try:
            page.locator("text=/^리뷰$/").first.click(timeout=1200)
            page.wait_for_timeout(900)
            return
        except Exception:
            pass
        try:
            page.evaluate("window.scrollTo(0, 0);")
            page.wait_for_timeout(400)
        except Exception:
            pass


def _extract_review_snippets(page, max_items: int = 12) -> list[str]:
    snippets: list[str] = []
    # 다양한 DOM을 커버하기 위해 텍스트가 긴 요소들을 몇 개 추출
    selectors = [
        "[class*='review'] [class*='content']",
        "[class*='review'] [class*='text']",
        "[data-testid*='review']",
    ]
    for sel in selectors:
        try:
            els = page.locator(sel)
            n = min(els.count(), max_items)
            for i in range(n):
                t = (els.nth(i).inner_text() or "").strip()
                t = re.sub(r"\s+", " ", t)
                if 20 <= len(t) <= 300 and t not in snippets:
                    snippets.append(t)
                if len(snippets) >= max_items:
                    return snippets
        except Exception:
            continue
    return snippets


class CoupangAccessDenied(Exception):
    """쿠팡(Akamai)이 자동화 브라우저 요청을 차단한 경우."""

    pass


def _page_looks_like_coupang_block(page: Any) -> bool:
    try:
        u = (page.url or "").lower()
        if "errors.edgesuite.net" in u:
            return True
        t = (page.title() or "").lower()
        if "access denied" in t:
            return True
        body = (page.inner_text("body") or "")[:2500].lower()
        if "access denied" in body and ("coupang" in u or "permission to access" in body):
            return True
    except Exception:
        pass
    return False


def _launch_chromium_for_store(p: Any, site: str, headless: bool, slow_mo: int) -> Any:
    """스마트스토어·쿠팡 모두 시스템 Chrome/Edge가 번들 Chromium보다 봇 탐지에 유리한 편."""
    args = ["--disable-blink-features=AutomationControlled"]
    kw: dict[str, Any] = {"headless": headless, "slow_mo": slow_mo, "args": args}
    if site in ("coupang", "naver"):
        for ch in ("chrome", "msedge"):
            try:
                return p.chromium.launch(channel=ch, **kw)
            except Exception:
                continue
        if site == "coupang":
            log("쿠팡: 시스템 Chrome/Edge 채널 실행 실패 — 번들 Chromium으로 재시도합니다. (차단 가능성 ↑)", level="WARNING")
        else:
            log("네이버: 시스템 Chrome/Edge 채널 실행 실패 — 번들 Chromium으로 재시도합니다.", level="INFO")
    return p.chromium.launch(**kw)


def _naver_warmup_then_goto_product(page: Any, product_url: str, cancel_event: threading.Event | None) -> None:
    """nid 로그인/본인인증 유도를 줄이기 위해 쿠키 없는 깨끗한 컨텍스트에서 네이버 메인 → 상품 순으로 진입."""
    page.goto("https://www.naver.com/", wait_until="domcontentloaded", timeout=45000)
    if not _interruptible_page_wait(page, 500 + int(random.uniform(150, 550)), cancel_event):
        raise StoreCaptureCancelled()
    try:
        page.mouse.move(90 + random.randint(0, 220), 100 + random.randint(0, 120))
        page.evaluate("window.scrollBy(0, 60);")
        page.wait_for_timeout(200 + int(random.uniform(0, 400)))
    except Exception:
        pass
    page.goto(product_url, wait_until="domcontentloaded", timeout=90000)


def _looks_like_naver_security_gate(page: Any) -> bool:
    """캡차/보안 확인/2단계 인증 페이지 감지(URL이 nid가 아니어도 본문으로 판별)."""
    try:
        u = (page.url or "").lower()
        if "nid.naver.com" in u or "captcha" in u:
            return True
        body = (page.inner_text("body") or "")[:2000]
        markers = (
            "보안 확인을 완료",
            "이 절차는 귀하가 실제 사용",
            "2단계 인증",
            "휴대전화 본인확인",
            "휴대폰 본인확인",
            "OTP 인증번호",
        )
        return any(m in body for m in markers)
    except Exception:
        return False


def _open_naver_persistent_context(p: Any, success_mode: bool, cancel_event: threading.Event | None) -> Any:
    """
    네이버용 영구 Chrome 프로필 컨텍스트.
    한 번 사람인증/로그인을 통과하면 NAVER_PROFILE_DIR에 쿠키·디바이스 신뢰가 저장되어
    다음부터는 게이트가 거의 뜨지 않습니다.
    """
    headless = not success_mode
    slow_mo = 180 if success_mode else 0
    args = ["--disable-blink-features=AutomationControlled"]
    ua = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    common_kw: dict[str, Any] = dict(
        user_data_dir=str(NAVER_PROFILE_DIR),
        headless=headless,
        slow_mo=slow_mo,
        args=args,
        viewport={"width": 1280, "height": 720},
        locale="ko-KR",
        timezone_id="Asia/Seoul",
        user_agent=ua,
    )
    last_exc: Exception | None = None
    for ch in ("chrome", "msedge"):
        try:
            return p.chromium.launch_persistent_context(channel=ch, **common_kw)
        except Exception as e:
            last_exc = e
            continue
    try:
        return p.chromium.launch_persistent_context(**common_kw)
    except Exception as e:
        raise RuntimeError(
            "네이버용 영구 Chrome 프로필 실행 실패. Chrome 또는 Edge가 설치되어 있어야 합니다. "
            f"(원인: {last_exc or e})"
        )


def _coupang_warmup_then_goto_product(page: Any, product_url: str, cancel_event: threading.Event | None) -> None:
    """메인 도메인에서 쿠키·세션을 만든 뒤 상품 URL로 이동 (일반 사용자 흐름에 가깝게)."""
    page.goto("https://www.coupang.com/", wait_until="domcontentloaded", timeout=60000)
    if not _interruptible_page_wait(page, 900 + int(random.uniform(200, 900)), cancel_event):
        raise StoreCaptureCancelled()
    try:
        page.mouse.move(80 + random.randint(0, 240), 160 + random.randint(0, 200))
        page.evaluate("window.scrollBy(0, 140);")
        page.wait_for_timeout(350 + int(random.uniform(0, 450)))
    except Exception:
        pass
    page.goto(product_url, wait_until="domcontentloaded", timeout=90000)


def _capture_store_detail_and_reviews(
    url: str,
    out_dir: Path,
    capture_reviews: bool = True,
    success_mode: bool = True,
    max_detail_shots: int = 300,
    max_review_shots: int = 150,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """
    returns:
      { detail_shots: [Path], review_shots: [Path], review_snippets: [str] }
    """
    if sync_playwright is None:
        raise RuntimeError("playwright가 설치되지 않았습니다. `./web_api/run_dev.sh`로 실행 후 다시 시도하세요.")

    out_dir.mkdir(parents=True, exist_ok=True)
    detail_dir = out_dir / "detail"
    review_dir = out_dir / "review"
    detail_dir.mkdir(parents=True, exist_ok=True)
    review_dir.mkdir(parents=True, exist_ok=True)

    site = _detect_store_site(url)

    with sync_playwright() as p:
        # 성공률 우선: headful + slowMo + 약간의 랜덤 대기/스크롤
        headless = not success_mode
        slow_mo = 180 if success_mode else 0

        last_err: Exception | None = None
        for attempt in range(1, 4):
            # 네이버는 영구 프로필 컨텍스트(launch_persistent_context)로 — browser는 None
            if site == "naver":
                browser = None
                ctx = _open_naver_persistent_context(p, success_mode, cancel_event)
            else:
                browser = _launch_chromium_for_store(p, site, headless, slow_mo)

                ua = (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                )
                ctx_kw: dict[str, Any] = {
                    "viewport": {"width": 1280, "height": 720},
                    "locale": "ko-KR",
                    "timezone_id": "Asia/Seoul",
                    "user_agent": ua,
                    "storage_state": None,
                }
                if site == "coupang":
                    ctx_kw["extra_http_headers"] = {"Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"}

                ctx = browser.new_context(**ctx_kw)

            # stealth: 봇 탐지에 자주 걸리는 시그니처 완화 (iframe contentWindow 패치는 Akamai 등에서 역효과 가능해 제외)
            try:
                ctx.add_init_script(
                    """
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    Object.defineProperty(navigator, 'languages', {get: () => ['ko-KR','ko','en-US','en']});
                    Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
                    Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8});
                    Object.defineProperty(navigator, 'deviceMemory', {get: () => 8});
                    if (!window.chrome) {
                        window.chrome = { runtime: {}, app: {}, csi: function(){}, loadTimes: function(){} };
                    }
                    try {
                        const originalQuery = window.navigator.permissions && window.navigator.permissions.query;
                        if (originalQuery) {
                            window.navigator.permissions.query = (parameters) => (
                                parameters && parameters.name === 'notifications'
                                    ? Promise.resolve({ state: Notification.permission })
                                    : originalQuery(parameters)
                            );
                        }
                    } catch (e) {}
                    try {
                        const getParameter = WebGLRenderingContext.prototype.getParameter;
                        WebGLRenderingContext.prototype.getParameter = function(parameter) {
                            if (parameter === 37445) return 'Intel Inc.';
                            if (parameter === 37446) return 'Intel Iris OpenGL Engine';
                            return getParameter.apply(this, [parameter]);
                        };
                    } catch (e) {}
                    """
                )
            except Exception:
                pass

            # 영구 컨텍스트는 기본 빈 탭을 가지고 시작하므로 재사용 (탭이 두 개 뜨는 걸 방지)
            page = ctx.pages[0] if (site == "naver" and ctx.pages) else ctx.new_page()
            try:
                if site == "coupang":
                    _coupang_warmup_then_goto_product(page, url, cancel_event)
                elif site == "naver":
                    _naver_warmup_then_goto_product(page, url, cancel_event)
                else:
                    page.goto(url, wait_until="domcontentloaded", timeout=90000)
                if not _interruptible_page_wait(page, 1800 + int(random.uniform(200, 900)), cancel_event):
                    raise StoreCaptureCancelled()

                if site == "coupang" and _page_looks_like_coupang_block(page):
                    log(
                        "쿠팡 페이지가 Akamai에 의해 차단(Access Denied)되었습니다. "
                        "Mac에 Google Chrome이 설치되어 있는지 확인하고, `playwright install chrome` 후 재시도해 보세요.",
                        level="WARNING",
                    )
                    raise CoupangAccessDenied("coupang access denied (akamai)")

                # 네이버는 영구 프로필을 쓰므로 첫 1회만 화면에서 직접 인증 통과하면
                # 다음부터 게이트가 거의 안 뜸. 게이트가 보이는 동안 사용자에게 시간을 줌(최대 5분).
                def wait_for_user_to_pass_naver_gate() -> None:
                    if cancel_event is not None and cancel_event.is_set():
                        raise StoreCaptureCancelled()
                    if not _looks_like_naver_security_gate(page):
                        return
                    log(
                        "네이버가 사람인증/로그인/2단계 인증을 요구합니다. "
                        "열려 있는 브라우저 창에서 직접 통과해 주세요. 한 번만 통과하면 다음부터는 자동입니다. "
                        "(최대 5분 대기)",
                        level="WARNING",
                    )
                    waited_sec = 0
                    while waited_sec < 300:
                        if cancel_event is not None and cancel_event.is_set():
                            raise StoreCaptureCancelled()
                        page.wait_for_timeout(1000)
                        waited_sec += 1
                        if not _looks_like_naver_security_gate(page):
                            log("네이버 인증 통과 감지 — 캡처를 계속합니다.", level="SUCCESS")
                            cur = (page.url or "").lower()
                            # 인증 후 메인/마이페이지로 튕겨졌으면 상품 URL로 다시 이동
                            if "smartstore.naver.com" not in cur and "shopping.naver.com" not in cur:
                                try:
                                    page.goto(url, wait_until="domcontentloaded", timeout=90000)
                                    if not _interruptible_page_wait(page, 1200, cancel_event):
                                        raise StoreCaptureCancelled()
                                except StoreCaptureCancelled:
                                    raise
                                except Exception:
                                    pass
                            return
                    log(
                        "5분 동안 네이버 인증을 통과하지 못했습니다 — 이번 캡처 결과는 빈약할 수 있습니다.",
                        level="WARNING",
                    )

                if site == "naver":
                    wait_for_user_to_pass_naver_gate()

                # 앱/모바일 유도 화면이면 "웹으로 보기/닫기" 류 버튼을 눌러 웹 흐름으로 유도
                def try_click_text(pattern: str) -> None:
                    try:
                        page.locator(f"text=/{pattern}/").first.click(timeout=2000)
                        page.wait_for_timeout(900)
                    except Exception:
                        pass

                if site == "coupang":
                    _dismiss_coupang_overlay(page)
                else:
                    for pat in [
                        "웹으로\\s*보기",
                        "계속\\s*웹으로",
                        "브라우저로\\s*열기",
                        "닫기",
                        "오늘\\s*그만\\s*보기",
                        "다음에\\s*하기",
                        "확인",
                    ]:
                        try_click_text(pat)

                # 여전히 앱내 서비스 문구가 보이면: 한 번 reload, 그래도면 다음 attempt로 (네이버 한정)
                if site == "naver":
                    try:
                        if page.locator("text=/앱내\\s*서비스\\s*접속이\\s*불가/").count() > 0:
                            page.reload(wait_until="domcontentloaded", timeout=90000)
                            page.wait_for_timeout(1800)
                    except Exception:
                        pass

                # 이미지 뷰어(닫기) 등 레이어를 치우고, '상세정보 펼쳐보기 ⌵' 를 누른 뒤에 스크롤 캡처
                def ensure_detail_expanded() -> None:
                    if site == "coupang":
                        _dismiss_coupang_overlay(page)
                        # 1) 상세 영역까지 일단 스크롤 정렬 (버튼이 화면에 보여야 클릭이 잘 먹음)
                        for sel in ("#productDetail", "#tabs", "#btfTab", "section.prod-description"):
                            try:
                                el = page.locator(sel).first
                                if el.count() > 0:
                                    el.scroll_into_view_if_needed(timeout=1500)
                                    page.wait_for_timeout(600)
                                    break
                            except Exception:
                                continue

                        # 2) '상품정보 더보기' 클릭 — 이미 접기 상태면 펼쳐진 걸로 보고 종료
                        def _coupang_detail_open() -> bool:
                            try:
                                if page.get_by_text(re.compile(r"상품정보\s*접기")).count() > 0:
                                    return True
                            except Exception:
                                pass
                            return False

                        def _try_click_coupang_expand() -> bool:
                            seq = [
                                lambda: page.get_by_role("button", name=re.compile(r"상품정보\s*더보기")).first.click(
                                    timeout=3500
                                ),
                                lambda: page.get_by_role("link", name=re.compile(r"상품정보\s*더보기")).first.click(
                                    timeout=3500
                                ),
                                lambda: page.locator("button")
                                .filter(has_text=re.compile(r"상품정보\s*더보기"))
                                .first.click(timeout=3500),
                                lambda: page.locator("a")
                                .filter(has_text=re.compile(r"상품정보\s*더보기"))
                                .first.click(timeout=3500),
                                lambda: page.locator("text=/상품정보[\\s\\S]{0,8}더보기/").first.click(timeout=3500),
                                lambda: page.get_by_text(re.compile(r"상품정보\s*더보기")).first.click(timeout=3500),
                            ]
                            for fn in seq:
                                try:
                                    fn()
                                    return True
                                except Exception:
                                    continue
                            return False

                        base_h = 0
                        try:
                            base_h = int(page.evaluate("() => document.documentElement.scrollHeight") or 0)
                        except Exception:
                            base_h = 0

                        for sweep in range(14):
                            _dismiss_coupang_overlay(page)
                            if _coupang_detail_open():
                                log("쿠팡 상품정보 영역이 이미 펼쳐진 것으로 감지했습니다.", level="INFO")
                                return
                            if _try_click_coupang_expand():
                                log("쿠팡 '상품정보 더보기' 클릭 성공.", level="INFO")
                                page.wait_for_timeout(1500)
                                # 클릭 후 문서 높이가 늘어나면 펼침 성공으로 간주하고 종료
                                try:
                                    nh = int(page.evaluate("() => document.documentElement.scrollHeight") or 0)
                                    if base_h > 0 and nh > int(base_h * 1.06):
                                        log(f"쿠팡 펼침 후 문서 높이 증가: {base_h} → {nh}", level="INFO")
                                        return
                                except Exception:
                                    pass
                                return
                            try:
                                page.evaluate("window.scrollBy(0, Math.floor(window.innerHeight * 0.72));")
                                page.wait_for_timeout(450)
                            except Exception:
                                pass

                        log(
                            "쿠팡 '상품정보 더보기' 자동 클릭 실패 가능 — 이미 펼침이거나 레이아웃이 다를 수 있습니다.",
                            level="WARNING",
                        )
                        return
                    _dismiss_smartstore_lightbox(page)
                    try:
                        page.evaluate("window.scrollTo(0, 0);")
                        page.wait_for_timeout(600)
                    except Exception:
                        pass

                    for label in ["상품상세", "상세정보", "상세"]:
                        try:
                            page.get_by_role("tab", name=re.compile(label)).click(timeout=1500)
                            page.wait_for_timeout(700)
                            break
                        except Exception:
                            pass
                        try:
                            page.get_by_role("link", name=re.compile(label)).click(timeout=1500)
                            page.wait_for_timeout(700)
                            break
                        except Exception:
                            pass

                    def _detail_toggle_open() -> bool:
                        try:
                            if page.get_by_text(re.compile(r"상세정보.*접기")).count() > 0:
                                return True
                        except Exception:
                            pass
                        return False

                    def _try_click_expand() -> bool:
                        seq = [
                            lambda: page.get_by_role("button", name=re.compile(r"상세정보.*펼쳐보기")).first.click(
                                timeout=3500
                            ),
                            lambda: page.get_by_role("link", name=re.compile(r"상세정보.*펼쳐보기")).first.click(
                                timeout=3500
                            ),
                            lambda: page.locator("button")
                            .filter(has_text=re.compile(r"상세정보"))
                            .filter(has_text=re.compile(r"펼쳐보기"))
                            .first.click(timeout=3500),
                            lambda: page.locator("a")
                            .filter(has_text=re.compile(r"상세정보"))
                            .filter(has_text=re.compile(r"펼쳐보기"))
                            .first.click(timeout=3500),
                            lambda: page.locator("text=/상세정보[\\s\\S]{0,16}펼쳐보기/").first.click(timeout=3500),
                            lambda: page.get_by_text(re.compile(r"상세정보\s*펼쳐보기")).first.click(timeout=3500),
                            # 7) JS querySelector 강제 클릭 (scrollIntoView 포함)
                            lambda: _js_click_expand(page),
                            # 8) iframe 내부 탐색
                            lambda: _try_click_in_frames(page),
                        ]
                        for fn in seq:
                            try:
                                fn()
                                return True
                            except Exception:
                                continue
                        return False

                    base_h = 0
                    try:
                        base_h = int(page.evaluate("() => document.documentElement.scrollHeight") or 0)
                    except Exception:
                        base_h = 0

                    for sweep in range(26):
                        if site == "coupang":
                            _dismiss_coupang_overlay(page)
                        else:
                            _dismiss_smartstore_lightbox(page)
                        if _detail_toggle_open():
                            log("상세정보 영역이 펼쳐진 것으로 감지했습니다.", level="INFO")
                            return
                        if _try_click_expand():
                            page.wait_for_timeout(1500)
                        try:
                            nh = int(page.evaluate("() => document.documentElement.scrollHeight") or 0)
                            if base_h > 0 and nh > int(base_h * 1.06):
                                log(f"상세 펼침 후 문서 높이 증가: {base_h} → {nh}", level="INFO")
                                base_h = nh
                                page.wait_for_timeout(500)
                                if _detail_toggle_open():
                                    return
                        except Exception:
                            pass
                        try:
                            page.evaluate("window.scrollBy(0, Math.floor(window.innerHeight * 0.72));")
                            page.wait_for_timeout(450)
                        except Exception:
                            pass

                    log("상세정보 펼쳐보기 자동 클릭 실패 가능 — 레이아웃이 다르거나 이미 펼침일 수 있습니다.", level="WARNING")

                ensure_detail_expanded()
                try:
                    page.evaluate(
                        "window.scrollTo(0, Math.max(0, Math.floor(document.documentElement.scrollHeight * 0.1)));"
                    )
                    page.wait_for_timeout(700)
                except Exception:
                    pass

                def scroll_and_capture(prefix: str, out_folder: Path, max_shots: int) -> list[Path]:
                    shots: list[Path] = []
                    stable_h = 0
                    stable_y = 0
                    last_h = None
                    last_y = None
                    # 사실상 "무한"에 가깝게: max_shots가 매우 크면 끝 도달까지 계속 캡처
                    while len(shots) < max_shots:
                        if cancel_event is not None and cancel_event.is_set():
                            raise StoreCaptureCancelled()
                        # 캡처
                        path = out_folder / f"{prefix}_{len(shots)+1:02d}.png"
                        page.screenshot(path=str(path), full_page=False)
                        shots.append(path)

                        # 끝 도달 감지(scrollHeight/scrollY 변화)
                        try:
                            h = page.evaluate("() => document.body.scrollHeight")
                        except Exception:
                            h = None
                        try:
                            y = page.evaluate("() => Math.floor(window.scrollY)")
                        except Exception:
                            y = None

                        if last_h is not None and h is not None and h == last_h:
                            stable_h += 1
                        else:
                            stable_h = 0
                        last_h = h

                        if last_y is not None and y is not None and y == last_y:
                            stable_y += 1
                        else:
                            stable_y = 0
                        last_y = y

                        # 스크롤
                        try:
                            page.evaluate("window.scrollBy(0, Math.floor(window.innerHeight * 0.82));")
                        except Exception:
                            pass
                        scroll_wait = 1600 + int(random.uniform(300, 1100))
                        if not _interruptible_page_wait(page, scroll_wait, cancel_event):
                            raise StoreCaptureCancelled()

                        # scrollHeight와 scrollY가 모두 여러 번 연속 안 바뀌면 진짜 끝으로 판단
                        if stable_h >= 6 and stable_y >= 6:
                            break
                    return shots

                # 상세는 "끝까지" 우선이므로 최대 장수를 크게
                detail_shots = scroll_and_capture(prefix="shot", out_folder=detail_dir, max_shots=max(1, int(max_detail_shots)))

                review_shots: list[Path] = []
                review_snippets: list[str] = []
                if capture_reviews:
                    try:
                        page.evaluate("window.scrollTo(0, 0);")
                        page.wait_for_timeout(900)
                    except Exception:
                        pass
                    if site == "coupang":
                        _click_coupang_review_tab(page)
                    else:
                        _click_review_tab(page)
                    review_snippets = _extract_review_snippets(page, max_items=12)

                    review_shots = scroll_and_capture(prefix="shot", out_folder=review_dir, max_shots=max(1, int(max_review_shots)))

                # meta 추출용 HTML / title
                html_content = ""
                page_title = ""
                try:
                    html_content = page.content()
                except Exception:
                    html_content = ""
                try:
                    page_title = page.title()
                except Exception:
                    page_title = ""

                try:
                    ctx.close()
                except Exception:
                    pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass

                return {
                    "detail_shots": detail_shots,
                    "review_shots": review_shots,
                    "review_snippets": review_snippets,
                    "html": html_content,
                    "page_title": page_title,
                }
            except StoreCaptureCancelled:
                try:
                    ctx.close()
                except Exception:
                    pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass
                raise
            except Exception as e:
                last_err = e
                try:
                    ctx.close()
                except Exception:
                    pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass
                time.sleep(2.0 * attempt)

        raise RuntimeError(f"Playwright 캡처 실패: {last_err}")


def _ocr_screenshots(paths: list[Path], limit_chars: int = 6000) -> str:
    if pytesseract is None or Image is None:
        return ""
    parts: list[str] = []
    total = 0
    for p in paths:
        try:
            txt = pytesseract.image_to_string(Image.open(p), lang="kor+eng")  # type: ignore[arg-type]
            txt = re.sub(r"[ \t]+\n", "\n", txt).strip()
            if not txt:
                continue
            parts.append(f"[{p.name}]\n{txt}")
            total += len(txt)
            if total >= limit_chars:
                break
        except Exception:
            continue
    return "\n\n---\n\n".join(parts).strip()


def _build_store_visual_hint(url: str, meta: dict[str, Any], screenshot_names: list[str], ocr_text: str) -> str:
    base = _build_store_hint(url, meta)
    extra = [
        "",
        "[상세 이미지(스크린샷) 참고]",
        "아래 스크린샷에 상품 상세 이미지/스펙/주의사항 등이 포함돼 있을 수 있습니다. 내용을 최대한 반영하세요.",
        *[f"- {n}" for n in screenshot_names],
    ]
    if ocr_text:
        extra += ["", "[OCR 추출 텍스트]", ocr_text[:8000]]
    extra += [
        "",
        "[중요]",
        "- 이미지에 있는 스펙/주의사항/구성품/사용 방법이 보이면 구체적으로 정리하세요(가능하면 표로).",
        "- 구매유도형이지만 과장하지 말고, '추천 대상/비추천 대상'을 꼭 넣어 신뢰감을 주세요.",
        "- OCR 텍스트가 있으면 OCR 내용을 최우선 근거로 사용하세요.",
        "- 결과 글에는 실제 이미지/영상 태그를 넣지 말고, [이미지 자리]/[영상 자리] 안내 문구만 넣으세요.",
    ]
    return (base + "\n" + "\n".join(extra)).strip()


def _build_review_hint(snippets: list[str]) -> str:
    if not snippets:
        return ""
    lines = [
        "",
        "[리뷰 요약용 참고 텍스트(발췌)]",
        "아래 리뷰 발췌들을 보고 공통으로 언급되는 장점/단점/주의점을 요약에 반영하세요.",
    ]
    for s in snippets[:12]:
        lines.append(f"- {s}")
    lines += [
        "",
        "[리뷰 반영 지시]",
        "- 리뷰에서 자주 나오는 칭찬 포인트 3~5개",
        "- 불만/아쉬운 점 1~3개(숨기지 말고 솔직하게)",
        "- 구매 전 체크 포인트(사이즈/옵션/배송/호환 등)",
    ]
    return "\n".join(lines).strip()


def _build_compare_hint(items: list[dict[str, Any]]) -> str:
    """
    items: [
      {"label": "A", "url": str, "meta": dict, "ocr_text": str, "review_snippets": [str], "screenshot_names": [str]}
      {"label": "B", ...}
    ]
    """
    lines: list[str] = [
        "아래 두 상품을 객관적으로 '비교'하는 한 편의 블로그 글을 작성하세요.",
        "두 상품을 같은 기준으로 나열하고, 누구에게 어떤 상품이 더 잘 맞는지 결론까지 내주세요.",
        "과장 광고는 피하고, 근거(추출된 정보·OCR·리뷰·이미지) 안에서만 말하세요.",
        "모르는 항목은 '상세페이지에서 확인'으로 처리하고 임의로 만들어내지 마세요.",
        "분량: 최소 1,800자. 비교표는 마크다운 표로 작성.",
        "",
    ]

    for it in items:
        label = it.get("label") or "?"
        url = it.get("url") or ""
        meta = it.get("meta") or {}
        lines += [
            f"=== 상품 {label} ===",
            f"[링크] {url}",
            "[추출된 정보]",
            f"- 상품명: {meta.get('title','')}",
            f"- 요약: {meta.get('description','')}",
            f"- 브랜드: {meta.get('brand','')}",
            f"- SKU: {meta.get('sku','')}",
            f"- 가격(추정): {meta.get('price','')}",
        ]
        imgs = meta.get("images") or []
        if imgs:
            lines += ["- 대표 이미지(참고):"] + [f"  - {u}" for u in imgs[:5]]

        shot_names = it.get("screenshot_names") or []
        if shot_names:
            lines += [
                "[상세 스크린샷(아래 목록은 같은 메시지에 첨부된 이미지의 파일명)]",
                *[f"- {n}" for n in shot_names],
            ]

        ocr_text = (it.get("ocr_text") or "").strip()
        if ocr_text:
            lines += ["[OCR 추출 텍스트]", ocr_text[:4000]]

        reviews = it.get("review_snippets") or []
        if reviews:
            lines += ["[리뷰 발췌]"] + [f"- {s}" for s in reviews[:8]]

        lines += [""]

    lines += [
        "[작성 포인트]",
        "1) # 제목",
        "2) ## 한 줄 결론(어떤 사람은 A, 어떤 사람은 B)",
        "3) ## 두 상품 한눈에 비교(마크다운 표) — 가격·핵심 스펙·옵션·배송·평점/리뷰 요지·차별 포인트",
        "4) ## 상품 A 장점/단점",
        "5) ## 상품 B 장점/단점",
        "6) ## 추천 대상별 매칭 — '이런 분은 A', '이런 분은 B', '둘 다 비슷한 경우'",
        "7) ## 구매 전 체크 포인트(공통)",
        "8) ## 마무리(자연스러운 구매 유도 + 두 링크 안내)",
        "",
        "[이미지 처리 규칙]",
        "- 결과 글에는 실제 이미지/영상 태그를 넣지 마세요.",
        "- 필요한 위치엔 [이미지 자리: 상품 A 디테일] / [이미지 자리: 상품 B 디테일] 같은 안내 문구만 넣으세요.",
        "",
        "[중요]",
        "- 두 상품의 우열을 단정하지 말고, '용도/예산/취향'으로 나눠 매칭하세요.",
        "- OCR/리뷰가 있으면 그 내용을 최우선 근거로 사용하세요.",
        "- 가격·재고·혜택은 변동 가능하다는 한 줄을 자연스럽게 포함하세요.",
    ]
    return "\n".join(lines).strip()


def _call_openai_vision_markdown(
    title: str,
    hint: str,
    image_paths: list[Path],
    style_info: dict[str, Any] | None = None,
) -> str:
    # OpenAI 비전: localhost URL을 못 읽으니 base64 data-url로 전달
    from openai import OpenAI  # type: ignore

    api_key = (config.data.get("openai_api_key") or "").strip()
    if not api_key:
        raise APIKeyError("OPENAI_API_KEY가 설정되어 있지 않습니다.")

    client = OpenAI(api_key=api_key)
    model = config.data.get("ai_model", {}).get("openai", "gpt-4o-mini")
    max_tokens = int(config.data.get("max_tokens", 2000))

    system_prompt = build_system_prompt(
        style_info=style_info,
        custom_prompt=(config.data.get("custom_prompt") or ""),
    )

    content_parts: list[dict[str, Any]] = [{"type": "text", "text": hint}]
    for p in image_paths[:8]:
        b = p.read_bytes()
        b64 = base64.b64encode(b).decode("ascii")
        content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content_parts},
        ],
        max_tokens=max_tokens,
        temperature=0.8,
    )
    text = resp.choices[0].message.content or ""
    return text.strip()


def _build_draft_hint(draft: str, media_files: list[dict[str, str]]) -> str:
    lines = [
        "아래는 사용자가 작성한 초안입니다. 의미를 유지하면서 블로그 글 형태로 재작성하세요.",
        "반드시 앱에서 분석/저장된 블로그 스타일(어조/문체/단락/이모지/시작/마무리)을 최우선으로 따르세요.",
        "",
        "[초안]",
        draft.strip(),
    ]
    if media_files:
        images = [m for m in media_files if m.get("kind") == "image"]
        videos = [m for m in media_files if m.get("kind") == "video"]
        lines += [
            "",
            "[첨부 파일들]",
            *[f"- ({m.get('kind')}) {m.get('name')}" for m in media_files],
            "",
            "중요: 결과 글에는 실제 이미지/영상 태그를 넣지 말고, 아래처럼 '삽입 자리 안내 문구(플레이스홀더)'만 넣으세요.",
            "예) [이미지 자리] 여기에는 '제품 전체샷/사용 장면/구성품' 같은 이미지를 넣으면 좋습니다.",
        ]
        if images:
            lines += [
                "- 이미지 플레이스홀더 예시:",
                "  - [이미지 자리] 여기에 '제품 대표 이미지(전체샷)' 넣기",
                "  - [이미지 자리] 여기에 '사용 장면/디테일 컷' 넣기",
            ]
        if videos:
            lines += [
                "- 영상(클립) 플레이스홀더 예시:",
                "  - [영상 자리] 여기에 '사용 영상/언박싱 클립' 넣기",
            ]
    return "\n".join(lines).strip()


def _autoplace_media_if_missing(markdown: str, media_files: list[dict[str, str]]) -> str:
    """
    AI가 첨부 파일명을 전혀 사용하지 않았으면, 본문 상단/중간에 '플레이스홀더'를 자동 배치.
    """
    if not media_files:
        return markdown
    md = markdown or ""
    # 파일명을 실제로 쓰지 않게 할 거라, 파일명 존재 여부 대신
    # 이미 플레이스홀더가 있으면 그대로 둔다.
    if "[이미지 자리]" in md or "[영상 자리]" in md:
        return md

    blocks = []
    img_i = 1
    vid_i = 1
    for m in media_files:
        kind = m.get("kind", "")
        if kind == "image":
            blocks.append(f"[이미지 자리] 여기에 이미지 {img_i} (예: 제품/구성품/사용컷) 넣기")
            img_i += 1
        elif kind == "video":
            blocks.append(f"[영상 자리] 여기에 영상 {vid_i} (예: 사용/비교/언박싱 클립) 넣기")
            vid_i += 1

    # 첫 번째 '##' 소제목 앞에 넣되, 없으면 제목 다음에 삽입
    lines = md.splitlines()
    insert_at = None
    for idx, line in enumerate(lines):
        if line.startswith("## "):
            insert_at = idx
            break
    if insert_at is None:
        # 제목(# ...) 다음 빈 줄 뒤
        insert_at = 2 if len(lines) >= 2 else len(lines)

    new_lines = lines[:insert_at] + [""] + blocks + [""] + lines[insert_at:]
    return "\n".join(new_lines).strip()


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "time": datetime.now().isoformat()}


@app.get("/config")
def get_config() -> dict[str, Any]:
    # 민감정보는 프론트로 그대로 내려주지 않음(입력은 별도)
    safe = dict(config.data)
    for k in ["naver_pw", "gemini_api_key", "claude_api_key", "openai_api_key"]:
        if safe.get(k):
            safe[k] = "********"
    return safe


@app.post("/config")
def update_config(payload: ConfigPayload) -> dict[str, Any]:
    data = payload.model_dump(exclude_none=True)
    for k, v in data.items():
        # 프론트에서 마스킹된 값이 넘어오면 무시
        if isinstance(v, str) and v.strip() == "********":
            continue
        config.data[k] = v

    # .env 우선 정책 유지: 여기서도 저장은 settings.json에만
    try:
        config.save()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"ok": True}


@app.post("/ai/test")
def ai_test(provider: str | None = None) -> dict[str, Any]:
    ok, msg = test_api_connection(provider)
    return {"ok": ok, "message": msg}


@app.post("/ai/generate")
def ai_generate(payload: GeneratePayload) -> dict[str, Any]:
    try:
        content = generate_post(
            title=payload.title,
            hint=payload.hint or "",
            style_info=config.data.get("blog_style") or {},
            provider=payload.provider,
        )
        return {"ok": True, "content": content}
    except (APIKeyError, ProviderNotSupportedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BlogGenerationError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/style/analyze")
def style_analyze(payload: AnalyzePayload) -> dict[str, Any]:
    if not payload.text and not payload.blog_id:
        raise HTTPException(status_code=400, detail="text 또는 blog_id 중 하나는 필수입니다.")
    style = analyze_style(text=payload.text, blog_id=payload.blog_id, provider=payload.provider)
    # 동일 세션에서의 폴백용으로만 메모리 갱신. 분석 결과를 settings.json에 자동 저장하지 않음(웹이 소스 오브 트루스).
    config.data["blog_style"] = style
    return {"ok": True, "style": style}


@app.get("/style/rss")
def style_rss(blog_id: str, max_posts: int = 4) -> dict[str, Any]:
    posts = fetch_rss_posts(blog_id, max_posts=max_posts)
    return {"ok": True, "posts": posts}


@app.post("/excel/upload")
async def excel_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="xlsx 파일만 업로드 가능합니다.")
    dest = UPLOAD_DIR / f"{int(time.time())}_{Path(file.filename).name}"
    content = await file.read()
    dest.write_bytes(content)
    config.data["excel_path"] = str(dest)
    try:
        config.save()
    except Exception:
        pass
    return {"ok": True, "path": str(dest)}


@app.get("/excel/rows")
def excel_rows(path: str | None = None) -> dict[str, Any]:
    excel_path = path or config.data.get("excel_path") or ""
    if not excel_path:
        raise HTTPException(status_code=400, detail="excel_path가 설정되지 않았습니다.")
    eh = ExcelHandler(excel_path)
    rows = eh.load_rows()
    return {"ok": True, "rows": rows, "stats": eh.get_stats()}


@app.get("/logs")
def get_logs(lines: int = 300) -> dict[str, Any]:
    if not LOG_PATH.exists():
        return {"ok": True, "lines": []}
    txt = LOG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
    return {"ok": True, "lines": txt[-max(1, min(lines, 2000)) :]}


@app.post("/draft/convert")
async def draft_convert(
    title: str = Form(...),
    draft: str = Form(...),
    provider: str | None = Form(None),
    images: list[UploadFile] | None = File(None),  # backward compat
    media: list[UploadFile] | None = File(None),
    media_paths: list[str] | None = Form(None),
    blog_style_json: str | None = Form(None),
) -> dict[str, Any]:
    if not title.strip():
        raise HTTPException(status_code=400, detail="title이 비어있습니다.")
    if not draft.strip():
        raise HTTPException(status_code=400, detail="draft가 비어있습니다.")

    saved_media: list[dict[str, str]] = []
    try:
        all_files: list[UploadFile] = []
        if images:
            all_files.extend(images)
        if media:
            all_files.extend(media)

        for f in all_files:
            if not f.filename:
                continue
            ext = Path(f.filename).suffix.lower()
            ct = (getattr(f, "content_type", "") or "").lower()

            if ct.startswith("image/") or ext in [".png", ".jpg", ".jpeg", ".webp", ".gif"]:
                dest = IMAGES_DIR / f"{int(time.time())}_{_safe_filename(Path(f.filename).stem)}{ext or '.png'}"
                dest.write_bytes(await f.read())
                saved_media.append({"kind": "image", "name": dest.name})
                continue

            if ct.startswith("video/") or ext in [".mp4", ".mov", ".webm", ".mkv", ".avi"]:
                dest = MEDIA_DIR / f"{int(time.time())}_{_safe_filename(Path(f.filename).stem)}{ext or '.mp4'}"
                dest.write_bytes(await f.read())
                saved_media.append({"kind": "video", "name": dest.name})
                continue

        # 서버에 이미 저장된 파일 경로를 재사용(예: 상품 링크 캡처 이미지)
        if media_paths:
            for rel in media_paths:
                try:
                    rel = (rel or "").strip().lstrip("/")
                    if not rel:
                        continue
                    src = UPLOAD_DIR / rel
                    if not src.exists() or not src.is_file():
                        continue
                    ext = src.suffix.lower()
                    if ext in [".png", ".jpg", ".jpeg", ".webp", ".gif"]:
                        dest = IMAGES_DIR / f"{int(time.time())}_{_safe_filename(src.stem)}{ext}"
                        dest.write_bytes(src.read_bytes())
                        saved_media.append({"kind": "image", "name": dest.name})
                    elif ext in [".mp4", ".mov", ".webm", ".mkv", ".avi"]:
                        dest = MEDIA_DIR / f"{int(time.time())}_{_safe_filename(src.stem)}{ext}"
                        dest.write_bytes(src.read_bytes())
                        saved_media.append({"kind": "video", "name": dest.name})
                except Exception:
                    continue

        hint = _build_draft_hint(draft, saved_media)
        style_override = _parse_blog_style_json(blog_style_json)
        content = generate_post(
            title=title.strip(),
            hint=hint,
            style_info=_effective_blog_style(style_override),
            provider=provider,
        )
        content = _autoplace_media_if_missing(content, saved_media)
        log(f"draft_convert ok title={title} media={len(saved_media)}", level="INFO")
        return {"ok": True, "content": content, "media": saved_media}
    except (APIKeyError, ProviderNotSupportedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BlogGenerationError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/store/cancel")
def store_cancel_capture() -> dict[str, Any]:
    """진행 중인 상품 페이지 Playwright 캡처를 중단(협력적 취소)."""
    _store_capture_cancel.set()
    return {"ok": True}


@app.post("/store/naver/reset_profile")
def store_naver_reset_profile() -> dict[str, Any]:
    """네이버 영구 Chrome 프로필 폴더를 초기화. 다음 캡처에서 처음부터 인증해야 합니다."""
    import shutil

    try:
        if NAVER_PROFILE_DIR.exists():
            shutil.rmtree(NAVER_PROFILE_DIR)
        NAVER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        log(f"네이버 영구 프로필 초기화 완료: {NAVER_PROFILE_DIR}", level="INFO")
        return {"ok": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"프로필 초기화 실패: {e}")


@app.post("/store/summarize")
def store_summarize(payload: StoreSummarizePayload) -> dict[str, Any]:
    url = _normalize_url((payload.url or "").strip())
    if not url.startswith("http"):
        raise HTTPException(status_code=400, detail="url이 올바르지 않습니다.")

    site = _detect_store_site(url)
    use_visual = bool(payload.use_visual)

    _store_capture_cancel.clear()

    try:
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        # 간단 캐시(30초)로 반복 호출 429 완화
        cached = _store_cache.get(url)
        now = time.time()
        if cached and now - float(cached.get("ts", 0)) < 30:
            meta = cached.get("meta") or {}
            content = cached.get("content") or ""
            screenshots = cached.get("screenshots") or []
            return {"ok": True, "content": content, "meta": meta, "cached": True, "screenshots": screenshots}

        screenshots: list[str] = []
        review_snippets: list[str] = []

        # 1) 비주얼 모드(Playwright 스크린샷) 옵션 (상세 + 리뷰)
        if use_visual:
            run_id = f"store_{int(now)}"
            out_dir = UPLOAD_DIR / "store" / run_id
            cap = _capture_store_detail_and_reviews(
                url,
                out_dir=out_dir,
                capture_reviews=bool(payload.include_reviews),
                success_mode=bool(payload.success_mode),
                max_detail_shots=int(payload.max_detail_shots or 300),
                max_review_shots=int(payload.max_review_shots or 150),
                cancel_event=_store_capture_cancel,
            )
            detail_paths: list[Path] = cap.get("detail_shots") or []
            review_paths: list[Path] = cap.get("review_shots") or []
            review_snippets = cap.get("review_snippets") or []
            screenshots = [f"store/{run_id}/detail/{p.name}" for p in detail_paths] + [
                f"store/{run_id}/review/{p.name}" for p in review_paths
            ]
            # 비주얼 모드에서는 프록시/requests 대신, Playwright에서 얻은 HTML로 meta 추출(안정성 ↑)
            html_from_pw = (cap.get("html") or "").strip()
            page_title = (cap.get("page_title") or "").strip()
        else:
            html_from_pw = ""
            page_title = ""

        # 2) HTML 메타 추출
        if html_from_pw:
            meta = _extract_meta(html_from_pw)
        else:
            try:
                html = _fetch_with_backoff(url, headers=headers, timeout=12, max_attempts=5)
            except requests.RequestException:
                html = _fetch_via_allorigins(url, headers=headers, timeout=20)
            meta = _extract_meta(html)

        # title이 비어 있으면 Playwright의 page.title()로 보정
        if page_title and not (meta.get("title") or "").strip():
            meta["title"] = page_title
        title = (meta.get("title") or "").strip() or "상품 소개"

        if _store_capture_cancel.is_set():
            raise StoreCaptureCancelled()

        hint = ""
        ocr_text = ""
        shot_full_paths: list[Path] = []
        if use_visual and screenshots:
            # OCR 옵션(상세 이미지 텍스트 추출)
            shot_full_paths = [UPLOAD_DIR / s for s in screenshots]
            if payload.use_ocr:
                ocr_text = _ocr_screenshots(shot_full_paths, limit_chars=6000)
            hint = _build_store_visual_hint(url, meta, screenshot_names=[Path(s).name for s in screenshots], ocr_text=ocr_text)
            hint = (hint + "\n\n" + _build_review_hint(review_snippets)).strip()
        else:
            hint = _build_store_hint(url, meta)

        if _store_capture_cancel.is_set():
            raise StoreCaptureCancelled()

        # 3) 생성: OpenAI + 비주얼 모드면 “스크린샷을 실제로 모델에 전달(비전)”을 우선 사용
        provider = (payload.provider or config.data.get("ai_provider") or "openai").strip().lower()
        eff_style = _effective_blog_style(payload.blog_style)
        if use_visual and provider == "openai" and shot_full_paths:
            content = _call_openai_vision_markdown(
                title=title, hint=hint, image_paths=shot_full_paths, style_info=eff_style or None
            )
        else:
            content = generate_post(
                title=title,
                hint=hint,
                style_info=eff_style,
                provider=payload.provider,
            )

        _store_cache[url] = {"ts": now, "meta": meta, "content": content, "screenshots": screenshots}
        log(f"store_summarize ok url={url}", level="INFO")
        return {"ok": True, "content": content, "meta": meta, "screenshots": screenshots}
    except StoreCaptureCancelled:
        log("store_summarize 사용자 취소", level="WARNING")
        raise HTTPException(status_code=409, detail="cancelled")
    except requests.RequestException as e:
        msg = str(e)
        # 최종적으로도 429면 429로 전달(프론트에서 “잠시 후 재시도” 안내)
        if "429" in msg or "Too Many Requests" in msg:
            raise HTTPException(status_code=429, detail=f"상품 페이지 가져오기 실패(429): 잠시 후 다시 시도해주세요. ({msg})")
        raise HTTPException(status_code=502, detail=f"상품 페이지 가져오기 실패: {e}")
    except (APIKeyError, ProviderNotSupportedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BlogGenerationError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except RuntimeError as e:
        msg = str(e)
        if "coupang access denied" in msg.lower() or "akamai" in msg.lower():
            raise HTTPException(
                status_code=503,
                detail=(
                    "쿠팡이 자동화 브라우저 접근을 차단했습니다(Akamai Access Denied). "
                    "Mac에 Google Chrome이 있어야 하며, 한 번만 다음을 실행해 주세요: "
                    "`cd naver_blog_auto/web_api && .venv/bin/playwright install chrome` "
                    "그다음 웹에서 «성공 모드»(브라우저 창이 뜨는 모드)로 다시 시도해 보세요."
                ),
            )
        raise HTTPException(status_code=500, detail=msg)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _capture_one_for_compare(
    url: str,
    label: str,
    use_visual: bool,
    use_ocr: bool,
    include_reviews: bool,
    success_mode: bool,
    max_detail_shots: int,
    max_review_shots: int,
) -> dict[str, Any]:
    """비교용으로 한 상품을 캡처·메타·OCR·리뷰까지 수집해서 표준화된 dict로 반환."""
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    screenshots: list[str] = []
    review_snippets: list[str] = []
    html_from_pw = ""
    page_title = ""
    detail_paths: list[Path] = []
    review_paths: list[Path] = []

    if use_visual:
        run_id = f"compare_{label}_{int(time.time())}"
        out_dir = UPLOAD_DIR / "store" / run_id
        cap = _capture_store_detail_and_reviews(
            url,
            out_dir=out_dir,
            capture_reviews=include_reviews,
            success_mode=success_mode,
            max_detail_shots=max_detail_shots,
            max_review_shots=max_review_shots,
            cancel_event=_store_capture_cancel,
        )
        detail_paths = cap.get("detail_shots") or []
        review_paths = cap.get("review_shots") or []
        review_snippets = cap.get("review_snippets") or []
        screenshots = [f"store/{run_id}/detail/{p.name}" for p in detail_paths] + [
            f"store/{run_id}/review/{p.name}" for p in review_paths
        ]
        html_from_pw = (cap.get("html") or "").strip()
        page_title = (cap.get("page_title") or "").strip()

    if html_from_pw:
        meta = _extract_meta(html_from_pw)
    else:
        try:
            html = _fetch_with_backoff(url, headers=headers, timeout=12, max_attempts=5)
        except requests.RequestException:
            html = _fetch_via_allorigins(url, headers=headers, timeout=20)
        meta = _extract_meta(html)
    if page_title and not (meta.get("title") or "").strip():
        meta["title"] = page_title

    ocr_text = ""
    shot_full_paths: list[Path] = []
    if use_visual and screenshots:
        shot_full_paths = [UPLOAD_DIR / s for s in screenshots]
        if use_ocr:
            ocr_text = _ocr_screenshots(shot_full_paths, limit_chars=4000)

    return {
        "label": label,
        "url": url,
        "meta": meta,
        "screenshots": screenshots,
        "shot_full_paths": shot_full_paths,
        "detail_shot_paths": detail_paths,
        "review_snippets": review_snippets,
        "ocr_text": ocr_text,
    }


def _select_vision_shots(item: dict[str, Any], max_n: int) -> list[Path]:
    """비전 호출용 상품별 대표 스크린샷을 골라줍니다 (상세 위주, 균등 분포)."""
    if max_n <= 0:
        return []
    detail_paths: list[Path] = item.get("detail_shot_paths") or []
    full_paths: list[Path] = item.get("shot_full_paths") or []
    pool = detail_paths if detail_paths else full_paths
    if not pool:
        return []
    if len(pool) <= max_n:
        return pool
    step = len(pool) / float(max_n)
    return [pool[int(i * step)] for i in range(max_n)]


@app.post("/store/compare")
def store_compare(payload: StoreComparePayload) -> dict[str, Any]:
    """두 상품 URL을 받아 비교 글을 생성합니다."""
    url_a = _normalize_url((payload.url_a or "").strip())
    url_b = _normalize_url((payload.url_b or "").strip())
    if not url_a.startswith("http") or not url_b.startswith("http"):
        raise HTTPException(status_code=400, detail="url_a와 url_b 모두 올바른 URL이어야 합니다.")
    if url_a == url_b:
        raise HTTPException(status_code=400, detail="두 URL이 동일합니다. 서로 다른 상품을 입력하세요.")

    _store_capture_cancel.clear()

    use_visual = bool(payload.use_visual)
    use_ocr = bool(payload.use_ocr)
    include_reviews = bool(payload.include_reviews)
    success_mode = bool(payload.success_mode)
    max_detail = int(payload.max_detail_shots or 60)
    max_review = int(payload.max_review_shots or 30)
    max_vis_per = int(payload.max_vision_shots_per_item or 3)

    try:
        item_a = _capture_one_for_compare(
            url_a, "A", use_visual, use_ocr, include_reviews, success_mode, max_detail, max_review
        )
        if _store_capture_cancel.is_set():
            raise StoreCaptureCancelled()
        item_b = _capture_one_for_compare(
            url_b, "B", use_visual, use_ocr, include_reviews, success_mode, max_detail, max_review
        )
        if _store_capture_cancel.is_set():
            raise StoreCaptureCancelled()

        # 비교 hint: 양 상품의 메타·OCR·리뷰·스크린샷 파일명을 한 데 묶음
        hint_items = [
            {
                "label": it["label"],
                "url": it["url"],
                "meta": it["meta"],
                "ocr_text": it["ocr_text"],
                "review_snippets": it["review_snippets"],
                "screenshot_names": [Path(s).name for s in it["screenshots"]][:max_vis_per],
            }
            for it in (item_a, item_b)
        ]
        hint = _build_compare_hint(hint_items)

        title_a = (item_a["meta"].get("title") or "상품 A").strip()
        title_b = (item_b["meta"].get("title") or "상품 B").strip()
        title = f"{title_a} vs {title_b} 비교"

        provider = (payload.provider or config.data.get("ai_provider") or "openai").strip().lower()
        eff_style = _effective_blog_style(payload.blog_style)

        vision_shots: list[Path] = []
        if use_visual:
            vision_shots = _select_vision_shots(item_a, max_vis_per) + _select_vision_shots(item_b, max_vis_per)

        if use_visual and provider == "openai" and vision_shots:
            content = _call_openai_vision_markdown(
                title=title, hint=hint, image_paths=vision_shots, style_info=eff_style or None
            )
        else:
            content = generate_post(
                title=title,
                hint=hint,
                style_info=eff_style,
                provider=payload.provider,
            )

        log(f"store_compare ok url_a={url_a} url_b={url_b}", level="INFO")
        return {
            "ok": True,
            "title": title,
            "content": content,
            "items": [
                {"label": it["label"], "url": it["url"], "meta": it["meta"], "screenshots": it["screenshots"]}
                for it in (item_a, item_b)
            ],
        }
    except StoreCaptureCancelled:
        log("store_compare 사용자 취소", level="WARNING")
        raise HTTPException(status_code=409, detail="cancelled")
    except (APIKeyError, ProviderNotSupportedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BlogGenerationError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except requests.RequestException as e:
        raise HTTPException(status_code=502, detail=f"상품 페이지 가져오기 실패: {e}")
    except RuntimeError as e:
        msg = str(e)
        if "coupang access denied" in msg.lower() or "akamai" in msg.lower():
            raise HTTPException(status_code=503, detail=msg)
        raise HTTPException(status_code=500, detail=msg)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

