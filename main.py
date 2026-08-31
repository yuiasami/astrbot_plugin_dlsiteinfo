import asyncio
import os
import re
import tempfile
from collections.abc import AsyncGenerator
from contextlib import suppress
from pathlib import Path
from typing import Any

import aiohttp
from pydantic import BaseModel, field_validator

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star

from .dlsite_scraper import Dlsite, Locale, Scraper
from .formatter import format_metadata
from .subscription_store import SubscriptionStore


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
    # 订阅价格检查间隔（分钟），建议设置为 30 到 60 分钟
    subscription_check_interval_minutes: int = 30
    # 每个订阅每天最多发送的降价提醒次数，0 表示关闭提醒
    subscription_daily_alert_limit: int = 1

    @field_validator('sleep_interval')
    @classmethod
    def _clamp_sleep_interval(cls, v: float) -> float:
        """限速等待时间不允许为负。"""
        return max(v, 0.0)

    @field_validator('subscription_check_interval_minutes')
    @classmethod
    def _clamp_subscription_check_interval(cls, v: int) -> int:
        return max(v, 1)

    @field_validator('subscription_daily_alert_limit')
    @classmethod
    def _clamp_subscription_daily_alert_limit(cls, v: int) -> int:
        return max(v, 0)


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
        self.subscriptions = SubscriptionStore(
            Path(__file__).with_name('subscriptions.db')
        )
        self._subscription_task: asyncio.Task[None] | None = None

    async def initialize(self) -> None:
        """Start subscription polling after persisted data has been loaded."""
        self._subscription_task = asyncio.create_task(
            self._subscription_polling_loop(),
            name='dlsite-subscription-price-checker',
        )

    async def terminate(self):
        """Close background work and the scraper when this plugin stops."""
        if self._subscription_task:
            self._subscription_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._subscription_task
        self.subscriptions.close()
        await self.scraper.close()

    @staticmethod
    def _normalize_rj_code(value: str) -> str | None:
        code = value.strip().upper()
        if code and not code.startswith('RJ'):
            code = 'RJ' + code
        match = Dlsite.RJCODE_PATTERN.fullmatch(code)
        return match.group() if match else None

    async def _fetch_subscription_metadata(self, product_id: str) -> dict[str, Any] | None:
        """Fetch a subscribed work while keeping polling failures non-fatal."""
        try:
            return await self.scraper.scrape_metadata(product_id)
        except (ValueError, aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.warning(f'[DLsite] Subscription check failed ({product_id}): {e}')
        except Exception:
            logger.exception(f'[DLsite] Unexpected subscription check failure ({product_id})')
        return None

    async def _subscription_polling_loop(self) -> None:
        """Periodically check persisted subscriptions until the plugin stops."""
        interval_seconds = self.config.subscription_check_interval_minutes * 60
        while True:
            try:
                await self._check_subscriptions()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception('[DLsite] Subscription polling task failed')
            await asyncio.sleep(interval_seconds)

    async def _check_subscriptions(self) -> None:
        """Notify each session when one of its works becomes cheaper."""
        subscriptions = self.subscriptions.list_all()
        metadata_cache: dict[str, dict[str, Any] | None] = {}

        for subscription in subscriptions:
            if subscription.product_id not in metadata_cache:
                metadata_cache[subscription.product_id] = (
                    await self._fetch_subscription_metadata(subscription.product_id)
                )
            metadata = metadata_cache[subscription.product_id]
            if metadata is None:
                continue

            current_price = int(metadata.get('price_jpy') or 0)
            original_price = int(metadata.get('official_price_jpy') or 0)
            if original_price <= 0:
                logger.warning(
                    f'[DLsite] Missing official price for {subscription.product_id}'
                )
                continue
            self.subscriptions.update_original_price(
                subscription.session_id,
                subscription.product_id,
                original_price,
            )
            is_price_drop = current_price < original_price
            if not is_price_drop:
                self.subscriptions.update_last_checked_price(
                    subscription.session_id,
                    subscription.product_id,
                    current_price,
                )
                continue
            if not self.subscriptions.can_send_alert(
                subscription,
                self.config.subscription_daily_alert_limit,
            ):
                self.subscriptions.update_last_checked_price(
                    subscription.session_id,
                    subscription.product_id,
                    current_price,
                )
                continue

            title = str(metadata.get('work_name') or subscription.product_title)
            message = (
                '📉 降价提醒！\n'
                f'作品：{title}\n'
                f'RJ号：{subscription.product_id}\n'
                f'原价：{original_price:,} JPY\n'
                f'当前价：{current_price:,} JPY / '
                f'{float(metadata.get("price_cny") or 0):.2f} CNY'
            )
            try:
                sent = await self.context.send_message(
                    subscription.session_id,
                    MessageChain(chain=[Comp.Plain(message)]),
                )
                if not sent:
                    logger.warning(
                        f'[DLsite] No platform found for price alert '
                        f'({subscription.product_id})'
                    )
                    continue
            except Exception:
                logger.exception(
                    f'[DLsite] Failed to send price alert ({subscription.product_id})'
                )
                continue
            self.subscriptions.update_last_checked_price(
                subscription.session_id,
                subscription.product_id,
                current_price,
            )
            self.subscriptions.record_alert_sent(
                subscription.session_id,
                subscription.product_id,
            )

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
        return (
            message == 'rj'
            or message.startswith('rj ')
            or message.startswith('rjsubscribe ')
            or message.startswith('rjunsubscribe ')
        )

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
            yield event.plain_result('请提供合法的 RJ 号，例如：/rj RJ381400')
            return

        rj_code = match.group()
        async for result in self._handle_rj(event, rj_code):
            yield result

    @filter.command('rjsubscribe')
    async def rj_subscribe_command(self, event: AstrMessageEvent, rjcode: str = ''):
        """Subscribe the current session to a work price drop."""
        product_id = self._normalize_rj_code(rjcode)
        if product_id is None:
            yield event.plain_result('请输入合法的 RJ 号，例如：/rjsubscribe RJ01001576')
            return

        session_id = str(event.session)
        if self.subscriptions.get(session_id, product_id):
            yield event.plain_result('⚠️ 你已经订阅过该作')
            return

        metadata = await self._fetch_subscription_metadata(product_id)
        if metadata is None:
            yield event.plain_result(f'获取 {product_id} 的作品信息失败，请稍后重试。')
            return

        title = str(metadata.get('work_name') or product_id)
        original_price = int(metadata.get('official_price_jpy') or 0)
        current_price = int(metadata.get('price_jpy') or 0)
        current_price_cny = float(metadata.get('price_cny') or 0)
        if original_price <= 0:
            yield event.plain_result(f'获取 {product_id} 的原价失败，请稍后重试。')
            return
        if not self.subscriptions.add(
            session_id,
            product_id,
            title,
            original_price,
            current_price,
        ):
            yield event.plain_result('⚠️ 你已经订阅过该作')
            return
        yield event.plain_result(
            f'✅ 已订阅《{title}》\n'
            f'原价：{original_price:,} JPY\n'
            f'当前价格：{current_price:,} JPY / {current_price_cny:.2f} CNY'
        )

    @filter.command('rjunsubscribe')
    async def rj_unsubscribe_command(
        self, event: AstrMessageEvent, rjcode: str = ''
    ):
        """Remove a work subscription from the current session only."""
        product_id = self._normalize_rj_code(rjcode)
        if product_id is None:
            yield event.plain_result('请输入合法的 RJ 号，例如：/rjunsubscribe RJ01001576')
            return

        subscription = self.subscriptions.remove(str(event.session), product_id)
        if subscription is None:
            yield event.plain_result('⚠️ 你尚未订阅该作')
            return
        yield event.plain_result(f'❌ 已取消订阅《{subscription.product_title}》')

    @filter.command('rjsubscriptions')
    async def rj_subscriptions_command(self, event: AstrMessageEvent):
        """List subscriptions belonging to the current session."""
        subscriptions = self.subscriptions.list_for_session(str(event.session))
        if not subscriptions:
            yield event.plain_result('你还没有订阅作品。使用 /rjsubscribe RJ号 开始订阅。')
            return

        items = [
            '📌 我的 DLsite 订阅：',
            *(
                f'《{subscription.product_title}》\n'
                f'{subscription.product_id}｜原价 {subscription.original_price:,} JPY'
                f'｜当前（上次检查）{subscription.last_checked_price:,} JPY'
                for subscription in subscriptions
            ),
        ]
        yield event.plain_result('\n\n'.join(items))
