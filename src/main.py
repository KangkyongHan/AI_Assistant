"""디스코드 개인 AI 비서 진입점 (M4: MVP 완성)."""

from __future__ import annotations

import asyncio
import logging
import sys

import discord
from discord.ext import commands

from src.ai_router import AIRouter
from src.config import DB_PATH, Settings, load_settings
from src.project_reader import ProjectReader
from src.scheduler import ReminderScheduler
from src.storage import Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("personal_ai_assistant")

DISCORD_CHUNK_LIMIT = 1900


async def send_long_message(channel: discord.abc.Messageable, text: str) -> None:
    """디스코드 2000자 제한을 넘지 않도록 안전하게 분할 전송합니다."""
    if not text:
        return
    for i in range(0, len(text), DISCORD_CHUNK_LIMIT):
        await channel.send(text[i : i + DISCORD_CHUNK_LIMIT])


def create_bot(settings: Settings) -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True

    bot = commands.Bot(command_prefix="!", intents=intents)
    storage = Storage(DB_PATH, database_url=settings.database_url)
    project_reader = ProjectReader(
        projects=settings.local_projects,
        projects_root=settings.projects_root,
    )
    ai_router = AIRouter(
        settings=settings,
        storage=storage,
        project_reader=project_reader,
    )
    reminder_scheduler = ReminderScheduler(bot=bot, storage=storage, settings=settings)

    @bot.check
    async def only_allowed_user(ctx: commands.Context) -> bool:
        """등록된 본인(ALLOWED_USER_ID)의 명령어만 허용합니다."""
        return ctx.author.id == settings.allowed_user_id

    @bot.event
    async def on_ready() -> None:
        reminder_scheduler.start()
        logger.info("봇 로그인 완료: %s (ID: %s)", bot.user, bot.user.id if bot.user else "-")

    @bot.event
    async def on_message(message: discord.Message) -> None:
        if message.author.bot:
            return
        if message.author.id != settings.allowed_user_id:
            return

        if message.content.startswith("!"):
            await bot.process_commands(message)
            return

        content = message.content.strip()
        if not content:
            return

        async with message.channel.typing():
            reply = await ai_router.handle_message(content, message.channel.id)
        await send_long_message(message.channel, reply)

    @bot.event
    async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, (commands.CheckFailure, commands.CommandNotFound)):
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(f"명령어 인자가 부족합니다. 예: `!{ctx.command.name} <내용>`")
            return
        logger.exception("명령어 처리 중 오류 발생: %s", error)
        await ctx.send("명령어 처리 중 오류가 발생했습니다. 로그를 확인해 주세요.")

    @bot.command(name="ping")
    async def ping(ctx: commands.Context) -> None:
        """봇 연결 상태와 응답 속도를 확인합니다."""
        latency_ms = round(bot.latency * 1000)
        await ctx.send(f"pong! 연결 정상 ({latency_ms}ms)")

    @bot.command(name="status")
    async def status(ctx: commands.Context) -> None:
        """현재 비서 설정 상태를 확인합니다 (민감정보 미노출)."""
        gemini_ready = "연결 준비됨" if settings.gemini_api_key else "미설정 (.env 확인)"
        projects = ", ".join(project_reader.get_project_names()) or "없음"
        todos_cnt = len(storage.list_todos(include_done=False))
        rems_cnt = len(storage.list_pending_reminders())
        await ctx.send(
            f"**개인 AI 비서 상태 (M4 완료)**\n"
            f"- Gemini API 키: {gemini_ready}\n"
            f"- 저장소: `{storage.backend_name}`\n"
            f"- 모델 라우팅: `{settings.gemini_flash_model}` (기본/검색) ↔ `{settings.gemini_pro_model}` (심층)\n"
            f"- 미완료 할 일: {todos_cnt}건 / 대기 리마인드: {rems_cnt}건\n"
            f"- 인식된 프로젝트: `{projects}`"
        )

    @bot.command(name="todos")
    async def show_todos(ctx: commands.Context) -> None:
        """미완료 할 일 목록을 AI 호출 없이 즉시 조회합니다."""
        todos = storage.list_todos(include_done=False)
        if not todos:
            await ctx.send("남아 있는 할 일이 없습니다.")
            return
        lines = [
            f"⬜ #{t['id']} {t['title']}" + (f" (기한: {t['due_at']})" if t["due_at"] else "")
            for t in todos
        ]
        await send_long_message(ctx.channel, "**할 일 목록**\n" + "\n".join(lines))

    @bot.command(name="notes")
    async def show_notes(ctx: commands.Context) -> None:
        """최근 메모 10건을 AI 호출 없이 즉시 조회합니다."""
        notes = storage.list_notes(limit=10)
        if not notes:
            await ctx.send("저장된 메모가 없습니다.")
            return
        lines = [f"📝 #{n['id']} [{n['created_at']}] {n['content']}" for n in notes]
        await send_long_message(ctx.channel, "**최근 메모**\n" + "\n".join(lines))

    @bot.command(name="reminders")
    async def show_reminders(ctx: commands.Context) -> None:
        """예약된 리마인드 목록을 AI 호출 없이 즉시 조회합니다."""
        rems = storage.list_pending_reminders()
        if not rems:
            await ctx.send("예약된 리마인드 알림이 없습니다.")
            return
        lines = [f"⏰ #{r['id']} [{r['remind_at']}] {r['message']}" for r in rems]
        await send_long_message(ctx.channel, "**예약 리마인드**\n" + "\n".join(lines))

    @bot.command(name="projects")
    async def show_projects(ctx: commands.Context) -> None:
        """등록된 로컬 프로젝트 목록을 AI 호출 없이 즉시 조회합니다."""
        await send_long_message(ctx.channel, "**등록된 로컬 프로젝트**\n" + project_reader.list_projects())

    @bot.command(name="search")
    async def search_cmd(ctx: commands.Context, *, query: str) -> None:
        """Google 웹 검색 그라운딩으로 최신 정보를 즉시 요약합니다."""
        async with ctx.channel.typing():
            result = await ai_router.search_web_direct(query)
        await send_long_message(ctx.channel, result)

    @bot.command(name="pro")
    async def pro_cmd(ctx: commands.Context, *, prompt: str) -> None:
        """상위 Pro 모델에 직접 심층 분석을 요청합니다."""
        async with ctx.channel.typing():
            result = await ai_router.ask_pro_direct(prompt)
        await send_long_message(ctx.channel, result)

    return bot


async def _handle_health_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    """Render Web Service 헬스체크 및 UptimeRobot 핑에 200 OK로 응답합니다."""
    try:
        await asyncio.wait_for(reader.read(1024), timeout=2.0)
        body = b"ok"
        header = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            b"Content-Length: 2\r\n"
            b"Connection: close\r\n\r\n"
        )
        writer.write(header + body)
        await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def _run_bot(settings: Settings) -> None:
    bot = create_bot(settings)
    health_server: asyncio.AbstractServer | None = None
    if settings.port:
        health_server = await asyncio.start_server(
            _handle_health_client,
            host="0.0.0.0",
            port=settings.port,
        )
        logger.info("헬스체크 HTTP 서버 시작됨 (0.0.0.0:%s)", settings.port)

    try:
        async with bot:
            await bot.start(settings.discord_bot_token)
    finally:
        if health_server is not None:
            health_server.close()
            await health_server.wait_closed()


def main() -> None:
    try:
        settings = load_settings()
    except Exception as exc:
        logger.error("설정 로드 실패: %s", exc)
        sys.exit(1)

    try:
        asyncio.run(_run_bot(settings))
    except KeyboardInterrupt:
        logger.info("봇이 사용자에 의해 종료되었습니다.")


if __name__ == "__main__":
    main()
