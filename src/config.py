"""환경변수 로드 및 설정 검증 모듈."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "assistant.db"


@dataclass(frozen=True)
class Settings:
    discord_bot_token: str
    gemini_api_key: str
    allowed_user_id: int
    reminder_channel_id: int | None
    gemini_flash_model: str
    gemini_pro_model: str
    projects_root: Path | None = None
    local_projects: dict[str, Path] = field(default_factory=dict)
    database_url: str = ""
    port: int | None = None


def _parse_optional_int(value: str | None) -> int | None:
    if not value or not value.strip():
        return None
    try:
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    except ValueError as exc:
        raise ValueError(f"숫자 형식의 ID가 필요합니다: {value!r}") from exc


def _parse_local_projects(raw: str | None) -> dict[str, Path]:
    projects: dict[str, Path] = {}
    if not raw:
        return projects
    for entry in raw.split(";"):
        entry = entry.strip()
        if not entry or "=" not in entry:
            continue
        name, path_str = entry.split("=", 1)
        name = name.strip()
        path_str = path_str.strip()
        if name and path_str:
            projects[name] = Path(path_str)
    return projects


def load_settings() -> Settings:
    """프로젝트 루트의 .env 파일을 로드하고 필수 설정을 검증합니다."""
    load_dotenv(PROJECT_ROOT / ".env")

    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    if not token or token == "your_discord_bot_token_here":
        raise RuntimeError(
            "DISCORD_BOT_TOKEN이 설정되지 않았습니다. .env 파일을 확인해 주세요."
        )

    allowed_user_id = _parse_optional_int(os.getenv("ALLOWED_USER_ID"))
    if not allowed_user_id:
        raise RuntimeError(
            "ALLOWED_USER_ID가 올바르게 설정되지 않았습니다. "
            "본인의 디스코드 사용자 ID(숫자)를 .env에 입력해 주세요."
        )

    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_api_key == "your_gemini_api_key_here":
        gemini_api_key = ""

    projects_root_raw = os.getenv("PROJECTS_ROOT", "").strip()
    projects_root = Path(projects_root_raw) if projects_root_raw else None

    database_url = os.getenv("DATABASE_URL", "").strip()
    if database_url.startswith("postgres://"):
        database_url = "postgresql://" + database_url[len("postgres://") :]

    return Settings(
        discord_bot_token=token,
        gemini_api_key=gemini_api_key,
        allowed_user_id=allowed_user_id,
        reminder_channel_id=_parse_optional_int(os.getenv("REMINDER_CHANNEL_ID")),
        gemini_flash_model=os.getenv("GEMINI_FLASH_MODEL", "").strip() or "gemini-3.8-flash",
        gemini_pro_model=os.getenv("GEMINI_PRO_MODEL", "").strip() or "gemini-3.8-flash",
        projects_root=projects_root,
        local_projects=_parse_local_projects(os.getenv("LOCAL_PROJECTS")),
        database_url=database_url,
        port=_parse_optional_int(os.getenv("PORT")),
    )
