"""Gemini API 멀티 모델 라우터 (M4: 메모·할 일·리마인드 + 웹 검색 + Flash/Pro 분기 + 로컬 프로젝트 조회)."""

import asyncio
import json
import logging
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

from google import genai
from google.genai import types

from src.config import Settings
from src.project_reader import ProjectReader
from src.storage import KST, Storage

logger = logging.getLogger("personal_ai_assistant.ai_router")

FALLBACK_FLASH_MODEL = "gemini-3.5-flash-lite"


def _is_transient_error(exc: Exception) -> bool:
    """503(과부하), 429(할당량), 404(모델 미지원) 등 폴백/재시도 대상 오류인지 판별합니다."""
    msg = str(exc)
    return any(
        code in msg
        for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND")
    )


def _format_user_error(exc: Exception, default_msg: str) -> str:
    msg = str(exc)
    if "404" in msg or "NOT_FOUND" in msg:
        return "설정된 Gemini 모델명을 찾을 수 없습니다(404). `GEMINI_FLASH_MODEL` / `GEMINI_PRO_MODEL`을 확인해 주세요."
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        return "Gemini API 요청 할당량을 초과했습니다(429). 잠시 후 다시 시도해 주세요."
    if "503" in msg or "UNAVAILABLE" in msg:
        return "현재 Gemini 서버 요청이 몰려 응답이 지연되고 있습니다(503). 잠시 후 다시 시도해 주세요."
    return default_msg


class AIRouter:
    def __init__(
        self,
        settings: Settings,
        storage: Storage,
        project_reader: ProjectReader,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.project_reader = project_reader
        self.client = (
            genai.Client(api_key=settings.gemini_api_key)
            if settings.gemini_api_key
            else None
        )

    def _require_client_msg(self) -> str | None:
        if not self.client:
            return (
                "GEMINI_API_KEY가 아직 `.env`에 설정되지 않았습니다. "
                "키를 입력한 뒤 봇을 다시 실행해 주세요."
            )
        return None

    async def handle_message(self, user_text: str, channel_id: int) -> str:
        """자연어 메시지를 Flash 오케스트레이터로 처리하고 필요 시 웹 검색/Pro/프로젝트 조회로 분기합니다."""
        err = self._require_client_msg()
        if err:
            return err
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._orchestrate_sync, user_text, channel_id),
                timeout=45.0,
            )
        except TimeoutError:
            logger.error("오케스트레이터 응답 시간 초과 (45초)")
            return "AI 응답이 45초를 초과하여 중단되었습니다. 잠시 후 다시 시도해 주세요."

    async def search_web_direct(self, query: str) -> str:
        """!search 명령어용: 웹 검색 그라운딩으로 최신 정보를 요약합니다."""
        err = self._require_client_msg()
        if err:
            return err
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._run_web_search_sync, query),
                timeout=45.0,
            )
        except TimeoutError:
            logger.error("웹 검색 응답 시간 초과 (45초)")
            return "웹 검색 응답이 지연되어 중단되었습니다. 잠시 후 다시 시도해 주세요."

    async def ask_pro_direct(self, prompt: str) -> str:
        """!pro 명령어용: 상위 Pro 모델에 직접 심층 분석을 요청합니다."""
        err = self._require_client_msg()
        if err:
            return err
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._run_pro_sync, prompt, ""),
                timeout=60.0,
            )
        except TimeoutError:
            logger.error("Pro 모델 응답 시간 초과 (60초)")
            return "심층 분석 응답이 지연되어 중단되었습니다. 잠시 후 다시 시도해 주세요."

    def _generate_with_fallback(
        self,
        primary_model: str,
        contents: str,
        config: types.GenerateContentConfig,
        use_chat: bool = False,
    ) -> tuple[object, str]:
        """일시적 과부하(503/429) 시 재시도 및 경량 모델(gemini-3.5-flash-lite)로 자동 폴백합니다."""
        assert self.client is not None
        candidates = [primary_model]
        if FALLBACK_FLASH_MODEL not in candidates:
            candidates.append(FALLBACK_FLASH_MODEL)

        last_exc: Exception | None = None
        for idx, model_name in enumerate(candidates):
            for attempt in range(2):
                try:
                    t0 = time.monotonic()
                    if use_chat:
                        chat = self.client.chats.create(model=model_name, config=config)
                        response = chat.send_message(contents)
                    else:
                        response = self.client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                    elapsed = time.monotonic() - t0
                    logger.info("Gemini 응답 완료 (model=%s, %.2fs)", model_name, elapsed)
                    return response, model_name
                except Exception as exc:
                    last_exc = exc
                    if not _is_transient_error(exc):
                        raise
                    logger.warning(
                        "모델 %s 호출 일시 오류 (시도 %d/2): %s",
                        model_name,
                        attempt + 1,
                        exc,
                    )
                    # 429(할당량 초과)나 404(모델 미지원)는 같은 모델 재시도 없이 즉시 폴백으로 전환
                    if any(code in str(exc) for code in ("429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND")):
                        break
                    if attempt == 0:
                        time.sleep(1.5)
        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _wmo_weather_desc(code: int) -> str:
        mapping = {
            0: "맑음",
            1: "대체로 맑음",
            2: "구름 조금",
            3: "흐림",
            45: "안개",
            48: "짙은 안개",
            51: "약한 이슬비",
            53: "이슬비",
            55: "강한 이슬비",
            61: "약한 비",
            63: "비",
            65: "강한 비",
            71: "약한 눈",
            73: "눈",
            75: "강한 눈",
            80: "약한 소나기",
            81: "소나기",
            82: "강한 소나기",
            95: "뇌우",
        }
        return mapping.get(code, f"날씨코드({code})")

    def _fetch_weather_sync(self, location: str) -> str:
        """Open-Meteo 무료 API로 지역 날씨(오늘~모레, 시간대별 포함)를 조회합니다."""
        raw_loc = location.strip()
        if not raw_loc:
            return "조회할 지역명을 입력해 주세요."

        # 한국어 행정구역 접미사('시', '군', '구') 제거 후보도 함께 준비
        candidates = [raw_loc]
        for suffix in ("특별시", "광역시", "특별자치시", "특별자치도", "시", "군", "구"):
            if raw_loc.endswith(suffix) and len(raw_loc) > len(suffix):
                candidates.append(raw_loc[: -len(suffix)])
                break

        place = None
        for q in candidates:
            geo_url = (
                "https://geocoding-api.open-meteo.com/v1/search?"
                + urllib.parse.urlencode({"name": q, "count": 3, "language": "ko", "format": "json"})
            )
            with urllib.request.urlopen(geo_url, timeout=8) as resp:
                geo_data = json.loads(resp.read().decode("utf-8"))
            results = geo_data.get("results") or []
            if results:
                # 한국(KR) 결과 우선 선택
                kr = [r for r in results if r.get("country_code") == "KR"]
                place = kr[0] if kr else results[0]
                break

        if not place:
            return f"지역 '{raw_loc}'의 위치 정보를 찾지 못했습니다. (예: 서울, 세종, 부산)"

        forecast_url = (
            "https://api.open-meteo.com/v1/forecast?"
            + urllib.parse.urlencode(
                {
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "hourly": "temperature_2m,precipitation_probability,weather_code",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "Asia/Seoul",
                    "forecast_days": 3,
                }
            )
        )
        with urllib.request.urlopen(forecast_url, timeout=8) as resp:
            fc = json.loads(resp.read().decode("utf-8"))

        daily = fc.get("daily", {})
        hourly = fc.get("hourly", {})
        lines = [f"📍 **{place.get('name', raw_loc)} ({place.get('country', '')}) 날씨 예보 (KST)**"]

        dates = daily.get("time", [])
        for i, d in enumerate(dates):
            w_desc = self._wmo_weather_desc(int(daily["weather_code"][i]))
            t_min = daily["temperature_2m_min"][i]
            t_max = daily["temperature_2m_max"][i]
            pop = daily["precipitation_probability_max"][i]
            lines.append(f"- **{d}**: {w_desc}, 최저 {t_min}°C / 최고 {t_max}°C, 강수확률 최대 {pop}%")

        # 주요 시간대(06, 09, 12, 15, 18, 21시) 요약
        times = hourly.get("time", [])
        temps = hourly.get("temperature_2m", [])
        pops = hourly.get("precipitation_probability", [])
        codes = hourly.get("weather_code", [])
        key_hours = {"06:00", "09:00", "12:00", "15:00", "18:00", "21:00"}
        hourly_lines = []
        for idx, ts in enumerate(times):
            if ts[-5:] in key_hours:
                hourly_lines.append(
                    f"  - {ts.replace('T', ' ')}: {self._wmo_weather_desc(int(codes[idx]))}, {temps[idx]}°C (강수 {pops[idx]}%)"
                )
        if hourly_lines:
            lines.append("\n**시간대별 예보:**\n" + "\n".join(hourly_lines))
        return "\n".join(lines)

    @staticmethod
    def _fetch_google_news_rss(query: str, max_results: int = 5) -> list[dict[str, str]]:
        """클라우드 IP 차단 없이 최신 한국어 검색 결과를 가져오는 Google News RSS 폴백입니다."""
        url = (
            "https://news.google.com/rss/search?"
            + urllib.parse.urlencode({"q": query, "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
        items: list[dict[str, str]] = []
        for item in root.findall("./channel/item")[:max_results]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            if title:
                items.append({"title": title, "href": link, "body": f"게시일: {pub_date}"})
        return items

    def _run_ddgs_search_sync(self, query: str) -> str:
        """Google 검색 그라운딩 제한 시 DuckDuckGo(ddgs) 및 Google News RSS로 검색 후 Gemini로 요약합니다."""
        from ddgs import DDGS

        results: list[dict[str, str]] = []
        try:
            ddgs = DDGS()
            results = list(ddgs.text(query, region="kr-kr", max_results=5, backend="duckduckgo") or [])
            if not results:
                results = list(ddgs.text(query, region="wt-wt", max_results=5) or [])
        except Exception as exc:
            logger.warning("ddgs 검색 예외 발생: %s", exc)

        source_label = "DuckDuckGo"
        if not results:
            try:
                results = self._fetch_google_news_rss(query, max_results=5)
                source_label = "Google News RSS"
            except Exception as rss_exc:
                logger.warning("Google News RSS 폴백 실패: %s", rss_exc)

        if not results:
            return "🔍 **[웹 검색 요약]**\n검색 결과를 찾지 못했습니다. 다른 키워드로 다시 질문해 주세요."

        snippets = []
        sources = []
        for idx, item in enumerate(results[:5], start=1):
            title = (item.get("title") or "제목 없음").strip()
            href = (item.get("href") or "").strip()
            body = (item.get("body") or "").strip()
            snippets.append(f"[{idx}] {title}\n{body}\nURL: {href}")
            if href:
                sources.append(f"[{title}]({href})")

        now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M (%A)")
        summary_prompt = (
            f"질문: {query}\n\n"
            "[웹 검색 결과]\n" + "\n\n".join(snippets)
        )
        summary_config = types.GenerateContentConfig(
            system_instruction=(
                f"현재 한국 시각(KST): {now_kst}\n"
                "제공된 웹 검색 결과만을 바탕으로 한국어로 정확하고 간결하게 요약하세요. "
                "핵심 포인트를 3~5개 불릿으로 정리하고, 검색 결과에 없는 내용은 추측하지 마세요."
            ),
            temperature=0.2,
        )
        try:
            response, _ = self._generate_with_fallback(
                self.settings.gemini_flash_model,
                summary_prompt,
                summary_config,
            )
            text = (response.text or "").strip()
        except Exception as exc:
            logger.warning("ddgs 검색 결과 AI 요약 실패, 원문 요약으로 대체: %s", exc)
            text = "\n".join(
                f"- **{(r.get('title') or '').strip()}**: {(r.get('body') or '').strip()}"
                for r in results[:5]
            )

        if not text:
            text = "검색 결과를 요약하지 못했습니다."
        if sources:
            text += "\n\n**참고 출처:**\n" + "\n".join(f"- {s}" for s in sources[:5])
        return f"🔍 **[웹 검색 요약 · {source_label}]**\n{text}"

    def _run_web_search_sync(self, query: str) -> str:
        assert self.client is not None
        now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M (%A)")
        config = types.GenerateContentConfig(
            system_instruction=(
                f"현재 한국 시각(KST): {now_kst}\n"
                "Google 검색 결과를 바탕으로 정확하고 최신의 정보를 한국어로 간결하게 요약하세요. "
                "핵심 포인트를 3~5개 불릿으로 정리하세요."
            ),
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        )
        try:
            response, _ = self._generate_with_fallback(
                self.settings.gemini_flash_model,
                query,
                config,
            )
            text = (response.text or "검색 결과를 요약하지 못했습니다.").strip()
            sources = self._extract_sources(response)
            if sources:
                text += "\n\n**참고 출처:**\n" + "\n".join(f"- {s}" for s in sources[:5])
            return f"🔍 **[웹 검색 요약]**\n{text}"
        except Exception as exc:
            logger.warning("Google 검색 그라운딩 실패, DuckDuckGo(ddgs)로 폴백합니다: %s", exc)
            try:
                return self._run_ddgs_search_sync(query)
            except Exception as ddgs_exc:
                logger.exception("웹 검색 폴백(ddgs) 호출 오류: %s", ddgs_exc)
                return _format_user_error(exc, "웹 검색 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")

    def _run_pro_sync(self, topic: str, context: str = "") -> str:
        assert self.client is not None
        full_prompt = topic if not context else f"{topic}\n\n[참고 컨텍스트]\n{context}"
        config = types.GenerateContentConfig(
            system_instruction=(
                "당신은 깊이 있는 설계, 비교 분석, 아이디어 구체화를 담당하는 상위 전문가 모델입니다. "
                "한국어로 구조화되고 실행 가능한 답변을 제공하세요."
            ),
            temperature=0.4,
        )
        try:
            response, used_model = self._generate_with_fallback(
                self.settings.gemini_pro_model,
                full_prompt,
                config,
            )
            text = (response.text or "심층 분석 응답을 생성하지 못했습니다.").strip()
            return f"🧠 **[심층 분석 · {used_model}]**\n{text}"
        except Exception as exc:
            logger.exception("Pro 모델 호출 오류: %s", exc)
            return _format_user_error(exc, "상위 모델 호출 중 오류가 발생했습니다. 모델명 또는 API 할당량을 확인해 주세요.")

    @staticmethod
    def _extract_sources(response: object) -> list[str]:
        sources: list[str] = []
        try:
            candidates = getattr(response, "candidates", None) or []
            if not candidates:
                return sources
            metadata = getattr(candidates[0], "grounding_metadata", None)
            chunks = getattr(metadata, "grounding_chunks", None) or []
            seen: set[str] = set()
            for chunk in chunks:
                web = getattr(chunk, "web", None)
                uri = getattr(web, "uri", None) if web else None
                title = getattr(web, "title", None) if web else None
                if uri and uri not in seen:
                    seen.add(uri)
                    label = title or uri
                    sources.append(f"[{label}]({uri})")
        except Exception:
            pass
        return sources

    def _orchestrate_sync(self, user_text: str, channel_id: int) -> str:
        assert self.client is not None
        now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (%A)")
        target_channel = self.settings.reminder_channel_id or channel_id

        # --- 1) 개인 비서 도구 (메모 · 할 일 · 리마인드) ---
        def add_note(content: str) -> str:
            """일상 메모나 아이디어를 저장합니다."""
            note_id = self.storage.add_note(content)
            return f"메모 저장 완료 (ID: #{note_id})"

        def list_notes(limit: int = 10) -> str:
            """최근 저장된 메모 목록을 조회합니다."""
            notes = self.storage.list_notes(limit=limit)
            if not notes:
                return "저장된 메모가 없습니다."
            return "\n".join(
                f"#{n['id']} [{n['created_at']}] {n['content']}" for n in notes
            )

        def add_todo(title: str, due_at: str = "") -> str:
            """새 할 일(To-do)을 추가합니다. due_at은 선택 사항(YYYY-MM-DD HH:MM 형식)."""
            todo_id = self.storage.add_todo(title, due_at)
            return f"할 일 추가 완료 (ID: #{todo_id})"

        def list_todos(include_done: bool = False) -> str:
            """할 일 목록을 조회합니다."""
            todos = self.storage.list_todos(include_done=include_done)
            if not todos:
                return "남아 있는 할 일이 없습니다."
            lines = []
            for t in todos:
                mark = "✅" if t["is_done"] else "⬜"
                due = f" (기한: {t['due_at']})" if t["due_at"] else ""
                lines.append(f"{mark} #{t['id']} {t['title']}{due}")
            return "\n".join(lines)

        def complete_todo(todo_id: int) -> str:
            """지정한 번호(ID)의 할 일을 완료 처리합니다."""
            ok = self.storage.complete_todo(todo_id)
            return (
                f"할 일 #{todo_id} 완료 처리됨"
                if ok
                else f"미완료 상태의 할 일 #{todo_id}을(를) 찾지 못했습니다."
            )

        def schedule_reminder(message: str, remind_at: str) -> str:
            """지정한 한국 시각(YYYY-MM-DD HH:MM:SS 형식)에 디스코드 리마인드 알림을 예약합니다."""
            try:
                normalized = self.storage.normalize_remind_at(remind_at)
                rem_id = self.storage.add_reminder(message, normalized, target_channel)
                return f"리마인드 예약 완료 (ID: #{rem_id}, 시각: {normalized})"
            except ValueError as exc:
                return str(exc)

        def list_reminders() -> str:
            """아직 발송되지 않은 예약 리마인드 목록을 조회합니다."""
            rems = self.storage.list_pending_reminders()
            if not rems:
                return "예약된 리마인드 알림이 없습니다."
            return "\n".join(
                f"⏰ #{r['id']} [{r['remind_at']}] {r['message']}" for r in rems
            )

        # --- 2) 멀티 모델 위임 및 외부 조회 도구 (날씨 / 웹 검색 / 상위 Pro 분석) ---
        def get_weather(location: str) -> str:
            """특정 도시/지역의 오늘·내일·모레 및 시간대별 날씨 예보를 조회합니다. (예: 서울, 세종시, 부산)"""
            try:
                return self._fetch_weather_sync(location)
            except Exception as exc:
                logger.warning("날씨 조회 오류(%s): %s", location, exc)
                return f"날씨 정보를 가져오는 중 오류가 발생했습니다: {exc}"

        def web_search_and_summarize(query: str) -> str:
            """최신 뉴스, 실시간 정보, 외부 자료 조사가 필요할 때 웹 검색으로 요약합니다."""
            return self._run_web_search_sync(query)

        def deep_analyze_with_pro(topic: str, context: str = "") -> str:
            """복잡한 기획, 아키텍처 설계, 깊은 비교 분석, 장문 아이디어 구체화가 필요할 때 상위 Pro 모델에 위임합니다."""
            return self._run_pro_sync(topic, context)

        # --- 3) 로컬 프로젝트 읽기 전용 조회 도구 ---
        def list_local_projects() -> str:
            """현재 연결된 로컬 개발 프로젝트 목록을 조회합니다."""
            return self.project_reader.list_projects()

        def inspect_local_project(project_name: str) -> str:
            """등록된 로컬 프로젝트의 최근 수정 파일과 GEMINI.md/피드백 문서를 읽기 전용으로 요약합니다."""
            return self.project_reader.get_project_summary(project_name)

        def read_local_project_file(project_name: str, relative_path: str) -> str:
            """등록된 로컬 프로젝트 내부의 특정 텍스트/코드 파일을 읽기 전용으로 확인합니다."""
            return self.project_reader.read_project_file(project_name, relative_path)

        system_instruction = (
            "당신은 사용자의 PC와 모바일 디스코드에서 동작하는 개인 AI 비서 오케스트레이터입니다.\n"
            f"현재 한국 시각(KST): {now_kst}\n"
            "역할 및 라우팅 규칙:\n"
            "1. 항상 한국어로 간결하고 명확하게 답변하세요.\n"
            "2. 메모/할 일/리마인드 요청은 반드시 해당 도구를 호출해 실제 DB에 반영하세요.\n"
            "   - 상대 시각('내일 오전 9시', '30분 뒤' 등)은 현재 한국 시각(KST) 기준 'YYYY-MM-DD HH:MM:SS'로 변환하세요.\n"
            "3. 날씨·기온·비 예보 질문에는 반드시 get_weather 도구를 호출해 정확한 예보로 답하세요.\n"
            "4. 최신 뉴스, 외부 사실 확인, 자료 조사가 필요하면 반드시 web_search_and_summarize 도구를 호출하세요.\n"
            "5. 내 개발 프로젝트(madi, couple drive 등)의 상태·피드백·파일을 물어보면 list_local_projects / inspect_local_project / read_local_project_file을 사용하세요.\n"
            "6. 복잡한 설계, 심층 비교, 깊은 아이디어 정리가 필요하면 deep_analyze_with_pro 도구에 위임하세요.\n"
            "7. 간단한 일상 대화나 짧은 질문은 상위 모델을 부르지 말고 직접 빠르게 답하세요."
        )

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[
                add_note,
                list_notes,
                add_todo,
                list_todos,
                complete_todo,
                schedule_reminder,
                list_reminders,
                get_weather,
                web_search_and_summarize,
                deep_analyze_with_pro,
                list_local_projects,
                inspect_local_project,
                read_local_project_file,
            ],
            temperature=0.3,
        )

        try:
            response, _ = self._generate_with_fallback(
                self.settings.gemini_flash_model,
                user_text,
                config,
                use_chat=True,
            )
            return (response.text or "응답을 생성하지 못했습니다.").strip()
        except Exception as exc:
            logger.exception("Gemini 오케스트레이터 호출 오류: %s", exc)
            return _format_user_error(exc, "AI 응답 생성 중 오류가 발생했습니다. API 키와 네트워크 상태를 확인해 주세요.")
