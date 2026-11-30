# personal_ai_assistant — 프로젝트 가이드 (`GEMINI.md`)

## 1. 프로젝트 개요
PC와 모바일에서 디스코드(Discord)를 통해 사용하는 개인용 멀티 모델 AI 비서입니다.
일상 메모·할 일·리마인드 알림, 웹 검색 요약, 등록된 로컬 개발 프로젝트의 읽기 전용 상태 확인 기능을 제공합니다.

## 2. 디렉터리 구조
- `src/`
  - `main.py`: 디스코드 봇 진입점 및 명령어/메시지 처리
  - `config.py`: `.env` 환경변수 로드 및 권한(`ALLOWED_USER_ID`) 검증
  - `ai_router.py`: Gemini Flash/Pro 라우팅, 도구 호출(Function Calling), 웹 검색 (M2~M3)
  - `storage.py`: SQLite 기반 메모·할 일·리마인드 저장소 (M2)
  - `scheduler.py`: 예약 리마인드 알림 발송기 (M2)
  - `project_reader.py`: 등록된 로컬 프로젝트 폴더 읽기 전용 요약 (M4)
- `data/assistant.db`: 로컬 SQLite 데이터베이스 (`.gitignore` 제외)
- `.env`: 실제 API 키 및 토큰 보관 (**절대 노출·커밋 금지**)
- `.env.example`: 환경변수 템플릿
- `README.md`: 설치, 키 발급, 실행 및 클라우드 이전 가이드

## 3. 개발 및 실행 규칙
- **가상환경:** 프로젝트 루트의 `.venv` 환경(`.venv\Scripts\python.exe`)을 사용합니다.
- **실행 명령:** 프로젝트 루트(`D:\personal_ai_assistant`)에서 `.venv\Scripts\python.exe -m src.main`
- **유지보수 절차:** 수정 요청 시 전역 스킬 `dev-maintenance`의 작업 크기별 자동 분기 규칙을 따릅니다.

## 4. 안전 가드레일 (필수 준수)
1. **시크릿 보호:** `.env`의 `DISCORD_BOT_TOKEN`, `GEMINI_API_KEY`는 절대 응답, 로그, 코드 하드코딩, Git 커밋에 노출하지 않습니다.
2. **본인 전용 접근 제어:** 모든 명령과 메시지는 `.env`에 지정된 `ALLOWED_USER_ID` 일치 여부를 먼저 검증합니다.
3. **로컬 프로젝트 읽기 전용:** `project_reader.py`는 등록된 프로젝트 폴더의 파일을 읽기만 하며, 어떠한 수정·삭제도 수행하지 않습니다.
