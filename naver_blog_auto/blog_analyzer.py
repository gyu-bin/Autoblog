from __future__ import annotations

import json
import urllib.parse
from typing import Any

import requests

from ai_writer import (
    ProviderNotSupportedError,
    _call_claude,
    _call_gemini,
    _call_openai,
)
from config import config


class RSSFetchError(Exception):
    pass


class StyleAnalysisError(Exception):
    pass


def fetch_rss_posts(blog_id: str, max_posts: int = 4) -> list[dict[str, str]]:
    rss_url = f"https://rss.blog.naver.com/{blog_id}.xml"
    proxied = f"https://api.allorigins.win/raw?url={urllib.parse.quote(rss_url, safe='')}"

    try:
        import feedparser

        # 네이버 RSS는 환경에 따라 프록시가 빈 응답을 주는 경우가 있어
        # (직접 URL → 프록시) 순으로 파싱을 시도한다.
        for url in [rss_url, proxied]:
            feed = feedparser.parse(url)
            if getattr(feed, "bozo", 0):
                continue

            posts: list[dict[str, str]] = []
            for entry in (feed.entries or [])[:max_posts]:
                title = (getattr(entry, "title", "") or "").strip()
                content = ""
                # feedparser에서 content/summary가 들어오는 경우가 많음
                if getattr(entry, "content", None):
                    try:
                        content = entry.content[0].value  # type: ignore[attr-defined]
                    except Exception:
                        content = ""
                if not content:
                    content = (getattr(entry, "summary", "") or "").strip()
                content = _html_to_text(content)[:800]
                posts.append({"title": title, "content": content})

            if posts:
                return posts

        raise RSSFetchError("RSS에서 글을 찾지 못했습니다.")
    except ImportError:
        # feedparser 없으면 폴백
        try:
            headers = {"User-Agent": "Mozilla/5.0"}
            for url in [rss_url, proxied]:
                resp = requests.get(url, timeout=10, headers=headers)
                resp.raise_for_status()
                xml_text = resp.text
                try:
                    posts = _parse_rss_xml_fallback(xml_text, max_posts=max_posts)
                    if posts:
                        return posts
                except Exception:
                    continue
            raise RSSFetchError("RSS 파싱 실패(폴백).")
        except Exception as e:
            raise RSSFetchError(f"RSS 가져오기 실패: {e}") from e
    except Exception as e:
        raise RSSFetchError(f"RSS 가져오기/파싱 실패: {e}") from e


def analyze_style(
    text: str | None = None,
    blog_id: str | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    if not text and not blog_id:
        raise StyleAnalysisError("text 또는 blog_id 중 하나는 필수입니다.")

    provider = (provider or config.data.get("ai_provider") or "gemini").strip().lower()

    # 캐시 사용
    if blog_id:
        cache = config.data.get("blog_style", {}) or {}
        cached = cache.get(blog_id)
        if isinstance(cached, dict) and cached:
            return cached

    if blog_id and not text:
        posts = fetch_rss_posts(blog_id, max_posts=4)
        merged = []
        for p in posts:
            merged.append(f"[제목] {p.get('title','')}\n{p.get('content','')}")
        text = "\n\n---\n\n".join(merged)

    assert text is not None
    prompt = _build_analysis_prompt(text)

    try:
        if provider == "gemini":
            raw = _call_gemini("당신은 글쓰기 스타일 분석가입니다.", prompt)
        elif provider == "claude":
            raw = _call_claude("당신은 글쓰기 스타일 분석가입니다.", prompt)
        elif provider == "openai":
            raw = _call_openai("당신은 글쓰기 스타일 분석가입니다.", prompt)
        else:
            raise ProviderNotSupportedError(f"지원하지 않는 provider: {provider}")

        parsed = _safe_parse_json(raw)
        if not isinstance(parsed, dict) or not parsed:
            raise ValueError("JSON 파싱 결과가 비어있습니다.")

        # 캐싱
        if blog_id:
            cache = config.data.get("blog_style", {}) or {}
            cache[blog_id] = parsed
            config.data["blog_style"] = cache
            try:
                config.save()
            except Exception:
                pass
        else:
            config.data["blog_style"] = parsed
            try:
                config.save()
            except Exception:
                pass

        return parsed
    except Exception as e:
        print(f"[경고] 스타일 분석 실패(기본값 반환): {e}")
        return _default_style_dict()


def _build_analysis_prompt(text: str) -> str:
    example = {
        "tone": "...",
        "style": "...",
        "paragraph": "...",
        "emoji": "...",
        "vocabulary": "...",
        "greeting": "...",
        "closing": "...",
        "characteristics": ["...", "...", "...", "..."],
        "summary": "...",
    }
    return (
        "다음 블로그 글들을 분석해서 이 블로그 작가의 글쓰기 스타일을 파악해줘.\n"
        "반드시 JSON 형식으로만 응답해줘. 코드블록(```) 없이 순수 JSON만.\n\n"
        "[분석할 글]\n"
        f"{text[:3000]}\n\n"
        "[응답 형식]\n"
        f"{json.dumps(example, ensure_ascii=False)}\n"
    )


def style_to_system_prompt(style_info: dict[str, Any]) -> str:
    return (
        "당신은 블로그 작가입니다. 아래 스타일을 정확히 따라 글을 작성하세요.\n"
        f"- 어조: {style_info.get('tone', '')}\n"
        f"- 문체: {style_info.get('style', '')}\n"
        f"- 단락 구성: {style_info.get('paragraph', '')}\n"
        f"- 이모지: {style_info.get('emoji', '')}\n"
        f"- 어휘: {style_info.get('vocabulary', '')}\n"
        f"- 시작 패턴: {style_info.get('greeting', '')}\n"
        f"- 마무리 패턴: {style_info.get('closing', '')}\n"
        f"- 특징: {', '.join(style_info.get('characteristics', []) or [])}\n"
    ).strip()


def clear_style_cache() -> None:
    config.data["blog_style"] = {}
    try:
        if config.settings_path.exists():
            loaded = json.loads(config.settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and "blog_style" in loaded:
                loaded.pop("blog_style", None)
                config.settings_path.write_text(json.dumps(loaded, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _safe_parse_json(text: str) -> Any:
    text = (text or "").strip()
    # 모델이 앞뒤 설명을 붙이는 경우를 대비해 첫 { ... } 범위를 추출 시도
    if not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def _default_style_dict() -> dict[str, Any]:
    return {
        "tone": "친근하고 담백한 말투",
        "style": "구어체 위주, 과장 없이 설명",
        "paragraph": "짧은 단락, 소제목으로 구분",
        "emoji": "필요할 때만 최소 사용",
        "vocabulary": "일상어 위주, 쉬운 단어",
        "greeting": "안녕하세요. 오늘은 ... 이야기해볼게요.",
        "closing": "정리하면 ..., 도움이 되셨으면 좋겠어요.",
        "characteristics": ["독자에게 질문", "구체 예시", "체크리스트", "짧은 결론"],
        "summary": "친근한 말투로 구조적으로 정리하는 스타일",
    }


def _html_to_text(html: str) -> str:
    # 최소한의 태그 제거
    import re

    s = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
    s = re.sub(r"</p\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _parse_rss_xml_fallback(xml_text: str, max_posts: int) -> list[dict[str, str]]:
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml_text)
    items = root.findall(".//item")
    posts: list[dict[str, str]] = []
    for item in items[:max_posts]:
        title = (item.findtext("title") or "").strip()
        desc = (item.findtext("description") or "").strip()
        content = _html_to_text(desc)[:800]
        posts.append({"title": title, "content": content})
    if not posts:
        raise RSSFetchError("XML 파싱은 됐지만 item이 없습니다.")
    return posts

