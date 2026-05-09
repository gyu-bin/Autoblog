from __future__ import annotations

import re
import time
from typing import Any

from config import config


class BlogGenerationError(Exception):
    pass


class APIKeyError(Exception):
    pass


class ProviderNotSupportedError(Exception):
    pass


_DEFAULT_SYSTEM_PROMPT = (
    "당신은 네이버 블로그 전문 작가입니다.\n"
    "검색 최적화(SEO)를 고려하면서도 독자가 읽기 편한, 마치 실제 사람이 경험을 담아 쓴 것 같은\n"
    "자연스러운 블로그 글을 작성합니다.\n"
    "마크다운 형식으로 작성하며, 항상 # 제목으로 시작합니다."
)


def _strip_code_fences(text: str) -> str:
    # ``` ... ``` 제거(응답 전체가 코드블록인 경우가 흔함)
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\n", "", text)
        text = re.sub(r"\n```$", "", text)
    return text.strip()


def build_system_prompt(style_info: dict[str, Any] | None = None, custom_prompt: str = "") -> str:
    base = _DEFAULT_SYSTEM_PROMPT
    if style_info:
        parts = [
            "아래 스타일을 최대한 반영해서 글을 작성하세요.",
            f"- 어조: {style_info.get('tone', '')}",
            f"- 문체: {style_info.get('style', '')}",
            f"- 단락 구성: {style_info.get('paragraph', '')}",
            f"- 이모지: {style_info.get('emoji', '')}",
            f"- 어휘: {style_info.get('vocabulary', '')}",
            f"- 시작: {style_info.get('greeting', '')}",
            f"- 마무리: {style_info.get('closing', '')}",
        ]
        chars = style_info.get("characteristics") or []
        if isinstance(chars, list):
            bullet_lines = [f"  • {c.strip()}" for c in chars if isinstance(c, str) and c.strip()]
            if bullet_lines:
                parts.append("- 작성 특성(반영할 것)")
                parts.extend(bullet_lines)
        summ = (style_info.get("summary") or "").strip()
        if summ:
            parts.append(f"- 스타일 종합: {summ}")
        base = base + "\n\n" + "\n".join([p for p in parts if p.strip() and not p.endswith(": ")])

    if custom_prompt and custom_prompt.strip():
        base = base + "\n\n[추가 지시사항]\n" + custom_prompt.strip()
    return base


def build_user_prompt(title: str, hint: str = "") -> str:
    hint_line = f"참고 내용: {hint}" if hint else ""
    return (
        "다음 주제로 네이버 블로그 글을 작성해줘.\n\n"
        f"제목/키워드: {title}\n"
        f"{hint_line}\n\n"
        "작성 조건:\n"
        "- 마크다운 형식으로 작성\n"
        "- 첫 줄은 반드시 # 제목 형식\n"
        "- ## 소제목으로 섹션 구분\n"
        "- 서론(2~3문장) → 본론(3~4개 소제목) → 결론(2~3문장) 구조\n"
        "- 총 1,500자 내외\n"
        "- 자연스러운 구어체, 독자에게 말하듯 친근하게\n"
        "- 과장된 표현이나 광고성 문구 지양\n"
    ).strip()


def _call_gemini(system_prompt: str, user_prompt: str) -> str:
    api_key = config.data.get("gemini_api_key", "").strip()
    if not api_key:
        raise APIKeyError("GEMINI_API_KEY가 설정되어 있지 않습니다.")

    try:
        import google.generativeai as genai

        genai.configure(api_key=api_key)

        model_name = config.data.get("ai_model", {}).get("gemini", "gemini-2.0-flash")

        safety_settings = [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
        ]

        generation_config = {
            "max_output_tokens": int(config.data.get("max_tokens", 2000)),
            "temperature": 0.8,
        }

        model = genai.GenerativeModel(
            model_name=model_name,
            system_instruction=system_prompt,
            safety_settings=safety_settings,
            generation_config=generation_config,
        )
        resp = model.generate_content(user_prompt)
        text = getattr(resp, "text", None) or str(resp)
        return _strip_code_fences(text)
    except Exception as e:
        raise BlogGenerationError(f"Gemini 호출 실패: {e}") from e


def _call_claude(system_prompt: str, user_prompt: str) -> str:
    api_key = config.data.get("claude_api_key", "").strip()
    if not api_key:
        raise APIKeyError("CLAUDE_API_KEY가 설정되어 있지 않습니다.")

    try:
        from anthropic import Anthropic

        client = Anthropic(api_key=api_key)
        model_name = config.data.get("ai_model", {}).get("claude", "claude-sonnet-4-20250514")
        max_tokens = int(config.data.get("max_tokens", 2000))

        msg = client.messages.create(
            model=model_name,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        # anthropic SDK returns list of content blocks
        text_parts: list[str] = []
        for block in getattr(msg, "content", []) or []:
            t = getattr(block, "text", None)
            if t:
                text_parts.append(t)
        text = "\n".join(text_parts).strip() or str(msg)
        return _strip_code_fences(text)
    except Exception as e:
        raise BlogGenerationError(f"Claude 호출 실패: {e}") from e


def _call_openai(system_prompt: str, user_prompt: str) -> str:
    api_key = config.data.get("openai_api_key", "").strip()
    if not api_key:
        raise APIKeyError("OPENAI_API_KEY가 설정되어 있지 않습니다.")

    try:
        from openai import OpenAI

        client = OpenAI(api_key=api_key)
        model_name = config.data.get("ai_model", {}).get("openai", "gpt-4o-mini")
        max_tokens = int(config.data.get("max_tokens", 2000))

        resp = client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=max_tokens,
            temperature=0.8,
        )
        text = resp.choices[0].message.content or ""
        return _strip_code_fences(text)
    except Exception as e:
        raise BlogGenerationError(f"OpenAI 호출 실패: {e}") from e


def generate_post(
    title: str,
    hint: str = "",
    style_info: dict[str, Any] | None = None,
    provider: str | None = None,
) -> str:
    provider = (provider or config.data.get("ai_provider") or "gemini").strip().lower()
    system_prompt = build_system_prompt(style_info=style_info, custom_prompt=config.data.get("custom_prompt", ""))
    user_prompt = build_user_prompt(title=title, hint=hint)

    caller_map = {
        "gemini": _call_gemini,
        "claude": _call_claude,
        "openai": _call_openai,
    }
    if provider not in caller_map:
        raise ProviderNotSupportedError(f"지원하지 않는 provider: {provider}")

    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            text = caller_map[provider](system_prompt, user_prompt)
            # 최소 형태 보정: 첫 줄이 # 로 시작하지 않으면 붙이기
            if not text.lstrip().startswith("#"):
                text = f"# {title}\n\n{text.strip()}"
            return text.strip()
        except APIKeyError:
            raise
        except Exception as e:
            last_err = e
            print(f"[오류] 글 생성 실패 (시도 {attempt}/3): {e}")
            time.sleep(1.5 * attempt)

    raise BlogGenerationError(f"AI 글 생성 3회 실패: {last_err}")


def test_api_connection(provider: str | None = None) -> tuple[bool, str]:
    provider = (provider or config.data.get("ai_provider") or "gemini").strip().lower()
    try:
        _ = generate_post("연결 테스트", hint="한 문단만 아주 짧게", style_info=None, provider=provider)
        model = config.data.get("ai_model", {}).get(provider, "") or config.get_model()
        return True, f"{provider.capitalize()} 연결 성공 — {model} 사용 가능"
    except APIKeyError as e:
        return False, f"API 키 필요: {e}"
    except Exception as e:
        return False, f"연결 실패: {e}"

