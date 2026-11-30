# personal_ai_assistant (나만의 디스코드 개인 AI 비서)

PC와 모바일 디스코드에서 **메모·할 일·리마인드**, **웹 검색 요약**, **Flash/Pro 멀티 모델 분기**, **로컬 프로젝트 읽기 전용 조회**를 처리하는 개인용 AI 비서입니다.

---

## 1. 키 및 ID 발급 가이드 (최초 1회)

### A. 디스코드 봇 토큰 발급
1. [Discord Developer Portal](https://discord.com/developers/applications) 접속 → **New Application** 클릭 후 이름 입력(예: `My AI Assistant`).
2. 왼쪽 메뉴 **Bot** 클릭 → **Reset Token**으로 토큰 발급 후 복사 (`.env`의 `DISCORD_BOT_TOKEN`에 입력).
3. 같은 **Bot** 화면 아래 **Privileged Gateway Intents**에서 **Message Content Intent**를 **ON**으로 켜고 **Save Changes** 클릭.
4. 왼쪽 메뉴 **OAuth2 → URL Generator** 클릭:
   - **Scopes:** `bot` 체크
   - **Bot Permissions:** `Send Messages`, `Read Message History`, `View Channels` 체크
   - 맨 아래 생성된 URL을 열어 **본인 전용 비공개 디스코드 서버**에 봇 초대.

### B. 본인 디스코드 사용자 ID (`ALLOWED_USER_ID`) 확인
1. 디스코드 앱 **설정 → 고급 → 개발자 모드** 켜기.
2. 내 프로필 우클릭(모바일은 프로필 길게 누르기) → **사용자 ID 복사** → `.env`의 `ALLOWED_USER_ID`에 붙여넣기.

### C. Gemini API 키 발급
1. [Google AI Studio](https://aistudio.google.com/apikey) 접속 → **Create API Key** 클릭 후 복사.
2. `.env`의 `GEMINI_API_KEY`에 붙여넣기.

---

## 2. 설치 및 실행 (Windows PowerShell, Python 3.10+)

```powershell
cd D:\personal_ai_assistant

# 1) 가상환경 생성 및 패키지 설치
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# 2) 환경변수 파일 준비 (.env.example 복사 후 실제 값 입력)
copy .env.example .env

# 3) 봇 실행
.\.venv\Scripts\python.exe -m src.main
```

---

## 3. 명령어 및 사용법

### 자연어 대화 (기본 — Flash 오케스트레이터가 자동 분기)
* *"내일 오전 9시에 약 프로젝트 점검 알려줘"* → 리마인드 예약
* *"할 일에 couple drive UI 수정 추가해 줘"* → 할 일 저장
* *"오늘 AI 개발 주요 뉴스 요약해 줘"* → Google 웹 검색 그라운딩 요약
* *"madi 프로젝트 최근 상태랑 피드백 정리해 줘"* → 등록된 로컬 프로젝트 읽기 전용 조회
* *"couple drive에 소셜 로그인 붙일 때 아키텍처 깊게 비교해 줘"* → Pro 모델 자동 에스컬레이션

### 빠른 명령어 (`!` 접두사)
| 명령어 | 설명 | AI 토큰 |
| :--- | :--- | :---: |
| `!ping` | 봇 연결 상태 및 응답 속도 확인 | X |
| `!status` | 모델·할 일·리마인드·프로젝트 요약 확인 | X |
| `!todos` / `!notes` / `!reminders` | 저장된 목록 즉시 조회 | X |
| `!projects` | 등록된 로컬 프로젝트 접근 상태 확인 | X |
| `!search <질문>` | Google 웹 검색 즉시 요약 | Flash |
| `!pro <질문>` | 상위 Pro 모델에 직접 심층 분석 요청 | Pro |

---

## 4. 24시간 무료 클라우드 배포 가이드 (Render + Neon + UptimeRobot)

PC가 꺼져 있을 때도 모바일에서 24시간 쓰고 싶다면:
1. **GitHub 비공개 저장소**에 이 프로젝트를 올립니다(`.env`, `data/`는 `.gitignore`로 자동 제외됨).
2. **Neon**([neon.tech](https://neon.tech/))에서 새 프로젝트(또는 DB)를 만들고 `Connection string`(`postgresql://...`)을 복사합니다.
3. **Render**([dashboard.render.com](https://dashboard.render.com/))에서 **New → Web Service**(또는 `render.yaml` Blueprint)로 GitHub 저장소를 연결합니다.
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python -m src.main`
   - **Environment Variables:** `DISCORD_BOT_TOKEN`, `GEMINI_API_KEY`, `ALLOWED_USER_ID`, `DATABASE_URL`(Neon 주소) 입력 (`PROJECTS_ROOT` / `LOCAL_PROJECTS`는 비워둠)
4. **UptimeRobot**(무료)에 Render 서비스 URL의 `/health` 경로를 5~10분 간격 모니터로 등록하면 무료 플랜 슬립 없이 24시간 리마인드까지 안정적으로 동작합니다.
