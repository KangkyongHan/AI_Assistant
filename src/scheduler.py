"""APScheduler 기반 예약 리마인드 알림 발송 모듈."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.config import Settings
from src.storage import KST, Storage

if TYPE_CHECKING:
    from discord.ext import commands

logger = logging.getLogger("personal_ai_assistant.scheduler")


class ReminderScheduler:
    def __init__(
        self,
        bot: commands.Bot,
        storage: Storage,
        settings: Settings,
    ) -> None:
        self.bot = bot
        self.storage = storage
        self.settings = settings
        self.scheduler = AsyncIOScheduler(timezone=KST)
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self.scheduler.add_job(
            self._check_and_send_reminders,
            trigger="interval",
            seconds=30,
            id="check_reminders",
            replace_existing=True,
        )
        self.scheduler.start()
        self._started = True
        logger.info("리마인드 스케줄러 시작됨 (30초 간격, KST)")

    async def _check_and_send_reminders(self) -> None:
        due_list = self.storage.get_due_reminders()
        for item in due_list:
            channel_id = item["channel_id"] or self.settings.reminder_channel_id
            payload = (
                f"⏰ **리마인드 알림 (#{item['id']})**\n"
                f"{item['message']}\n"
                f"*(예약 시각: {item['remind_at']})*"
            )
            sent = False
            if channel_id:
                try:
                    channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
                    if channel is not None:
                        await channel.send(payload)
                        sent = True
                except Exception as exc:
                    logger.warning("채널(%s) 리마인드(#%s) 발송 실패, DM으로 재시도: %s", channel_id, item["id"], exc)

            if not sent:
                try:
                    user = await self.bot.fetch_user(self.settings.allowed_user_id)
                    await user.send(payload)
                    sent = True
                except Exception as exc:
                    logger.exception("DM 리마인드(#%s) 발송 실패: %s", item["id"], exc)

            if sent:
                self.storage.mark_reminder_sent(item["id"])
                logger.info("리마인드(#%s) 발송 완료", item["id"])
