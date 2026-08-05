import asyncio
import os
import re
import tempfile
from collections.abc import AsyncGenerator
from typing import Any

import aiohttp
from pydantic import BaseModel, field_validator

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

from .dlsite_scraper import Dlsite, Locale, Scraper
from .formatter import format_metadata


class Config(BaseModel):
    """插件配置数据类，字段与 _conf_schema.json 一一对应且默认值保持一致。

    _conf_schema.json 驱动 WebUI 设置界面；本类仅用于在代码中类型化地读取配置。
    """

    show_cover: bool = True
    r18_show_cover: bool = False
    show_maker: bool = True
    show_work_type: bool = True
    show_release_date: bool = True
    show_series: bool = True
    show_age: bool = True
    show_tags: bool = True
    show_cvs: bool = True
    show_rating: bool = True
    show_price: bool = True
    show_scenario: bool = False
    show_illust: bool = False
    show_file_format: bool = False
    show_file_size: bool = False
    show_rank: bool = False
    show_options: bool = False
    show_intro: bool = False
    # 请求 DLsite API 前的等待秒数，用于礼貌限速
    sleep_interval: float = 3.0

    @field_validator('sleep_interval')
    @classmethod
    def _clamp_sleep_interval(cls, v: float) -> float:
        """限速等待时间不允许为负。"""
        return max(v, 0.0)


class DlsiteInfoPlugin(Star):
    """DLsite 音声数据爬取插件 —— 监听消息中的 RJ 号并自动返回作品元数据"""

    # 复用 scraper 中已定义的 RJ 号匹配规则（6/8 位数字），避免两处正则漂移
    _RJ_PATTERN = Dlsite.RJCODE_PATTERN

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = Config.model_validate(config or {})
        # 复用同一个 HTTP 会话，避免每次查询都新建/销毁 ClientSession
        self.scraper = Scraper(
            locale=Locale.zh_cn,
            sleep_interval=self.config.sleep_interval,
        )

    async def terminate(self):
        """插件停用/重载时，关闭爬虫持有的 HTTP 会话。"""
        await self.scraper.close()

    # ------------------------------------------------------------------
    # 封面图片下载
    # ------------------------------------------------------------------

    async def _download_cover(self, url: str) -> str | None:
        """复用爬虫会话下载封面图片到临时文件，成功返回文件路径，失败返回 None。"""
        try:
            data = await self.scraper.fetch_bytes(url)
            fd, path = tempfile.mkstemp(suffix='.jpg')
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            return path
        except Exception as e:
            logger.error(f"[DLsite] 下载封面图片失败: {e}")
            return None

    # ------------------------------------------------------------------
    # 消息监听与回复
    # ------------------------------------------------------------------

    async def _handle_rj(self, event: AstrMessageEvent, rj_code: str) -> AsyncGenerator[Any, None]:
        """根据 RJ 号抓取元数据并生成回复（文字，可能附带封面图片）。"""
        logger.info(f"[DLsite] 查询 RJ 号: {rj_code}")

        try:
            metadata = await self.scraper.scrape_metadata(rj_code)
        except ValueError as e:
            # 非法 RJ 号 → 用户输入问题，直接反馈
            yield event.plain_result(str(e))
            return
        except aiohttp.ClientResponseError as e:
            # 上游明确返回错误状态：404 即作品不存在
            if e.status == 404:
                yield event.plain_result(f"未找到 {rj_code} 对应的作品，请检查 RJ 号是否正确。")
            else:
                logger.warning(f"[DLsite] 上游请求失败 ({rj_code}): {e}")
                yield event.plain_result(f"获取 {rj_code} 的元数据失败，请稍后重试。")
            return
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            # 网络/上游问题 → 可重试
            logger.warning(f"[DLsite] 获取元数据失败 ({rj_code}): {e}")
            yield event.plain_result(f"获取 {rj_code} 的元数据失败，请稍后重试。")
            return
        except Exception:
            # 编程错误：必须记录完整堆栈，避免伪装成网络问题
            logger.exception(f"[DLsite] 处理 {rj_code} 时发生内部错误")
            yield event.plain_result("查询时发生内部错误，请查看机器人日志。")
            return

        age = metadata.get('age_category', '')
        is_r18 = (age == 'R18')
        include_cover = self.config.show_cover and ((not is_r18) or self.config.r18_show_cover)
        text = format_metadata(metadata, self.config, include_cover=include_cover)
        if is_r18 and not self.config.r18_show_cover:
            text += '\nR18作品默认不发送封面图片，如有需要可前往设置界面开启'

        cover_path: str | None = None

        # 允许发送封面时：下载封面图片，与文字合并为一条消息发送
        if include_cover and metadata.get('cover_url'):
            cover_path = await self._download_cover(metadata['cover_url'])
            if cover_path:
                yield event.chain_result([
                    Comp.Plain(text),
                    Comp.Image.fromFileSystem(cover_path),
                ])
            else:
                yield event.plain_result(text)
        else:
            yield event.plain_result(text)

        # 清理临时封面文件
        if cover_path and os.path.exists(cover_path):
            try:
                os.remove(cover_path)
            except OSError:
                pass

    @staticmethod
    def _is_rj_command(event: AstrMessageEvent) -> bool:
        """判断消息是否为 rj 主动指令的调用形式（被动监听据此跳过，避免重复回复）。"""
        if not event.is_at_or_wake_command:
            return False
        message = re.sub(r'\s+', ' ', event.get_message_str().strip()).lower()
        return message == 'rj' or message.startswith('rj ')

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_rj_message(self, event: AstrMessageEvent):
        """被动监听所有文本消息，检测 RJ 号并自动回复元数据。"""
        if self._is_rj_command(event):
            return

        match = self._RJ_PATTERN.search(event.message_str.upper())
        if not match:
            return

        rj_code = match.group()
        async for result in self._handle_rj(event, rj_code):
            yield result

    @filter.command('rj')
    async def rj_command(self, event: AstrMessageEvent, rjcode: str = ''):
        """主动指令 /rj <RJ号>：强制查询指定作品。"""
        code = rjcode.strip().upper()
        if code and not code.startswith('RJ'):
            code = 'RJ' + code
        match = self._RJ_PATTERN.search(code)
        if not match:
            yield event.plain_result('请提供合法的 RJ 号，例如：/rj RJ01001576')
            return

        rj_code = match.group()
        async for result in self._handle_rj(event, rj_code):
            yield result
