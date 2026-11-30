"""등록된 로컬 개발 프로젝트의 읽기 전용 상태 조회 모듈 (M4)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from src.storage import KST

EXCLUDED_DIRS = {
    ".venv",
    "venv",
    ".git",
    "__pycache__",
    "node_modules",
    ".idea",
    ".vscode",
    ".ssh",
}
BLOCKED_NAME_KEYWORDS = (
    ".env",
    "api_key",
    "apikey",
    "secret",
    "token",
    "credential",
    "password",
    "serviceaccount",
    ".npmrc",
    ".netrc",
    "id_rsa",
)
BLOCKED_EXTENSIONS = {
    ".db",
    ".sqlite",
    ".sqlite3",
    ".exe",
    ".dll",
    ".pyd",
    ".png",
    ".jpg",
    ".jpeg",
    ".pdf",
    ".zip",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".crt",
}
MAX_READ_CHARS = 4000


class ProjectReader:
    """등록된 프로젝트 및 PROJECTS_ROOT 하위 폴더를 안전하게 읽기 전용으로 조회합니다."""

    def __init__(
        self,
        projects: dict[str, Path],
        projects_root: Path | None = None,
    ) -> None:
        self.explicit_projects = projects
        self.projects_root = projects_root

    def _get_all_projects(self) -> dict[str, Path]:
        """PROJECTS_ROOT 1단계 하위 폴더를 실시간 자동 인식하고 LOCAL_PROJECTS와 합칩니다."""
        discovered: dict[str, Path] = {}

        if self.projects_root and self.projects_root.exists() and self.projects_root.is_dir():
            root_resolved = self.projects_root.resolve()
            try:
                children = sorted(root_resolved.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                children = []
            for child in children:
                if not child.is_dir():
                    continue
                if child.name.startswith(".") or child.name.lower() in EXCLUDED_DIRS:
                    continue
                try:
                    resolved_child = child.resolve()
                    resolved_child.relative_to(root_resolved)
                except Exception:
                    continue
                discovered[child.name] = resolved_child

        # LOCAL_PROJECTS에 명시된 별명은 우선 유지/추가
        for alias, path in self.explicit_projects.items():
            discovered[alias] = path

        return discovered

    def get_project_names(self) -> list[str]:
        return list(self._get_all_projects().keys())

    def list_projects(self) -> str:
        all_projects = self._get_all_projects()
        if not all_projects:
            if self.projects_root:
                return f"`PROJECTS_ROOT` (`{self.projects_root}`) 아래에 인식된 프로젝트 폴더가 없습니다."
            return "`.env`의 `PROJECTS_ROOT` 또는 `LOCAL_PROJECTS`에 등록된 프로젝트가 없습니다."
        lines = []
        for alias, path in all_projects.items():
            exists = "접근 가능" if path.exists() and path.is_dir() else "경로 없음 (로컬 PC 꺼짐/미연결)"
            lines.append(f"- `{alias}`: `{path}` ({exists})")
        return "\n".join(lines)

    def _resolve_project(self, project_name: str) -> Path | None:
        key = project_name.strip().lower()
        for alias, path in self._get_all_projects().items():
            if alias.lower() == key or path.name.lower() == key:
                return path
        return None

    @staticmethod
    def _is_blocked_rel_path(rel_path: Path) -> bool:
        for part in rel_path.parts:
            lower_part = part.lower()
            if lower_part in EXCLUDED_DIRS:
                return True
            if any(kw in lower_part for kw in BLOCKED_NAME_KEYWORDS):
                return True
        if rel_path.suffix.lower() in BLOCKED_EXTENSIONS:
            return True
        return False

    @staticmethod
    def _read_bounded_text(path: Path, max_chars: int) -> str:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            chunk = f.read(max_chars + 1)
        if len(chunk) > max_chars:
            return chunk[:max_chars] + "\n...(내용이 길어 일부만 표시됨)"
        return chunk

    def get_project_summary(self, project_name: str) -> str:
        root = self._resolve_project(project_name)
        if root is None:
            available = ", ".join(self.get_project_names()) or "없음"
            return f"등록되지 않은 프로젝트입니다: `{project_name}` (인식된 목록: {available})"
        if not root.exists() or not root.is_dir():
            return f"프로젝트 폴더에 접근할 수 없습니다: `{root}`"

        root_resolved = root.resolve()

        # 최근 수정된 파일 최대 8개 수집
        files_with_mtime: list[tuple[float, Path, Path]] = []
        for item in root_resolved.rglob("*"):
            try:
                rel = item.relative_to(root_resolved)
            except ValueError:
                continue
            if self._is_blocked_rel_path(rel):
                continue
            if item.is_file():
                try:
                    files_with_mtime.append((item.stat().st_mtime, rel, item))
                except OSError:
                    continue

        files_with_mtime.sort(key=lambda x: x[0], reverse=True)
        recent_lines = []
        for mtime, rel, _ in files_with_mtime[:8]:
            ts = datetime.fromtimestamp(mtime, tz=KST).strftime("%Y-%m-%d %H:%M")
            recent_lines.append(f"- `{rel}` (수정: {ts})")

        sections = [
            f"### 프로젝트 요약: `{root_resolved.name}`",
            "**최근 수정 파일:**\n" + ("\n".join(recent_lines) or "- 없음"),
        ]

        # 핵심 안내/피드백 문서 발췌 (심볼릭 링크 탈출 차단 포함)
        for doc_name in ("GEMINI.md", "피드백사항.md", "TODO.md", "README.md"):
            doc_path = root_resolved / doc_name
            try:
                resolved_doc = doc_path.resolve()
                rel_doc = resolved_doc.relative_to(root_resolved)
            except Exception:
                continue
            if resolved_doc.is_file() and not self._is_blocked_rel_path(rel_doc):
                try:
                    snippet = self._read_bounded_text(resolved_doc, 1200).strip()
                    if snippet:
                        sections.append(f"**{doc_name} 발췌:**\n{snippet}")
                except OSError:
                    continue

        return "\n\n".join(sections)

    def read_project_file(self, project_name: str, relative_path: str) -> str:
        root = self._resolve_project(project_name)
        if root is None:
            return f"등록되지 않은 프로젝트입니다: `{project_name}`"
        if not root.exists():
            return f"프로젝트 폴더에 접근할 수 없습니다: `{root}`"

        try:
            root_resolved = root.resolve()
            target = (root_resolved / relative_path).resolve()
            rel_target = target.relative_to(root_resolved)
        except Exception:
            return "허용되지 않은 파일 경로입니다 (프로젝트 폴더 외부 접근 차단)."

        if not target.is_file():
            return f"파일을 찾을 수 없습니다: `{relative_path}`"
        if self._is_blocked_rel_path(rel_target):
            return f"보안/형식 정책상 읽기가 차단된 파일입니다: `{rel_target}`"

        try:
            return self._read_bounded_text(target, MAX_READ_CHARS)
        except OSError as exc:
            return f"파일 읽기 오류: {exc}"
