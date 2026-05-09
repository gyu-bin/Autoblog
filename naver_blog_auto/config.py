from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


@dataclass
class AppConfig:
    data: dict[str, Any] = field(default_factory=dict)
    settings_path: Path = field(default_factory=lambda: Path(__file__).with_name("settings.json"))

    def __post_init__(self) -> None:
        if not self.data:
            self.data = {
                "naver_id": "",
                "naver_pw": "",
                "ai_provider": "gemini",  # "gemini" | "claude" | "openai"
                "gemini_api_key": "",
                "claude_api_key": "",
                "openai_api_key": "",
                "ai_model": {
                    "gemini": "gemini-2.0-flash",
                    "claude": "claude-sonnet-4-20250514",
                    "openai": "gpt-4o-mini",
                },
                "publish_type": "temp",  # "temp" | "now"
                "post_delay_sec": 30,
                "type_delay_sec": 0.03,
                "max_tokens": 2000,
                "custom_prompt": "",
                "blog_style": {},
                "excel_path": "",
                "output_dir": "output",
            }

    def load(self) -> None:
        # .env 우선 적용 (실행 cwd와 무관하게 naver_blog_auto/.env 도 읽음)
        load_dotenv(override=True)
        _root_env = Path(__file__).resolve().parent / ".env"
        if _root_env.is_file():
            load_dotenv(_root_env, override=True)

        if self.settings_path.exists():
            try:
                loaded = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except Exception as e:
                print(f"[경고] settings.json 로드 실패: {e}. 기본값을 사용합니다.")

        # env -> config (settings.json보다 우선)
        env_map = {
            "NAVER_ID": ("naver_id", str),
            "NAVER_PW": ("naver_pw", str),
            "GEMINI_API_KEY": ("gemini_api_key", str),
            "CLAUDE_API_KEY": ("claude_api_key", str),
            "OPENAI_API_KEY": ("openai_api_key", str),
        }
        for env_key, (cfg_key, cast) in env_map.items():
            v = os.getenv(env_key)
            if v is not None and v != "":
                self.data[cfg_key] = cast(v)

        # output 폴더 자동 생성
        try:
            out_dir = Path(self.data.get("output_dir") or "output")
            if not out_dir.is_absolute():
                out_dir = Path(__file__).with_name(out_dir.as_posix())
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            print(f"[경고] output 폴더 생성 실패: {e}")

    def save(self) -> None:
        sensitive_keys = ["naver_pw", "gemini_api_key", "claude_api_key", "openai_api_key"]
        if any(self.data.get(k) for k in sensitive_keys):
            print(
                "[경고] 비밀번호/API 키를 settings.json에 저장하면 위험할 수 있습니다. "
                ".env에 저장하는 것을 권장합니다."
            )

        # settings.json에는 가능한 민감정보 제외 저장(그래도 요구사항상 저장은 가능하게 두되 안내)
        try:
            self.settings_path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            raise RuntimeError(f"settings.json 저장 실패: {e}") from e

    def get_api_key(self) -> str:
        provider = self.data.get("ai_provider", "gemini")
        key_map = {
            "gemini": self.data.get("gemini_api_key", ""),
            "claude": self.data.get("claude_api_key", ""),
            "openai": self.data.get("openai_api_key", ""),
        }
        return (key_map.get(provider) or "").strip()

    def get_model(self) -> str:
        provider = self.data.get("ai_provider", "gemini")
        models = self.data.get("ai_model", {}) or {}
        return (models.get(provider) or "").strip()

    def validate(self) -> list[str]:
        missing: list[str] = []
        if not (self.data.get("naver_id") or "").strip():
            missing.append("naver_id")
        if not (self.data.get("naver_pw") or "").strip():
            missing.append("naver_pw")
        if not self.get_api_key():
            missing.append("api_key")
        return missing


config = AppConfig()
config.load()

