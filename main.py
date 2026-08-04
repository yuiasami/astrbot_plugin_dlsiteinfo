import os
import re
import tempfile

import aiohttp
import astrbot.api.message_components as Comp
from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star
from astrbot.api import logger, AstrBotConfig

# 从同目录下的 dlsite_scraper 模块导入异步抓取函数
from .dlsite_scraper import get_dlsite_info


class DlsiteInfoPlugin(Star):
    """DLsite 音声数据爬取插件 —— 监听消息中的 RJ 号并自动返回作品元数据"""

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

    # 匹配 RJ（大小写均可）+ 8位或6位数字，且后面不能紧跟数字（防止误匹配更长的数字串）
    _RJ_PATTERN = re.compile(r'RJ(\d{8}|\d{6})(?!\d)', re.IGNORECASE)

    # ------------------------------------------------------------------
    # 元数据格式化
    # ------------------------------------------------------------------

    @staticmethod
    def _format_metadata(metadata: dict, include_cover: bool) -> str:
        """将元数据字典格式化为可读文本。include_cover 控制是否附带封面链接。"""
        lines: list[str] = [
            f"{metadata['rjcode']}  {metadata['work_name']}",
            f"社团: {metadata['maker_name']}",
            f"发售日: {metadata['release_date']}",
        ]
        if metadata['series_name']:
            lines.append(f"系列: {metadata['series_name']}")
        if metadata['age_category']:
            lines.append(f"年龄限制: {metadata['age_category']}")
        if metadata['tags']:
            lines.append(f"标签: {', '.join(metadata['tags'][:10])}")
        if metadata['cvs']:
            lines.append(f"声优: {', '.join(metadata['cvs'])}")
        rating_str = f"{metadata['rating']:.1f}" if metadata['rating'] else "暂无"
        lines.append(f"评分: {rating_str} / 5.0 ({metadata['rating_count']} 人评价)")
        lines.append(
            f"价格: {metadata['price_cny']:.2f} CNY / ¥{metadata['price_jpy']:,} JPY"
        )
        if include_cover and metadata.get('cover_url'):
            lines.append(f"封面:")
        return '\n'.join(lines)

    # ------------------------------------------------------------------
    # 封面图片下载
    # ------------------------------------------------------------------

    @staticmethod
    async def _download_cover(url: str) -> str | None:
        """异步下载封面图片到临时文件，成功返回文件路径，失败返回 None。"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        fd, path = tempfile.mkstemp(suffix='.jpg')
                        with os.fdopen(fd, 'wb') as f:
                            f.write(await resp.read())
                        return path
        except Exception as e:
            logger.error(f"[DLsite] 下载封面图片失败: {e}")
        return None

    # ------------------------------------------------------------------
    # 消息监听
    # ------------------------------------------------------------------

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_rj_message(self, event: AstrMessageEvent):
        """监听所有文本消息，检测 RJ 号并抓取 DLsite 元数据"""
        message_str = event.message_str

        # 正则检测消息中是否包含合法的 RJ 号
        match = self._RJ_PATTERN.search(message_str)
        if not match:
            return

        rj_code = 'RJ' + match.group(1)
        logger.info(f"[DLsite] 检测到 RJ 号: {rj_code}")

        # 抓取元数据
        try:
            metadata = await get_dlsite_info(rj_code)
        except Exception as e:
            logger.error(f"[DLsite] 获取元数据失败 ({rj_code}): {e}")
            yield event.plain_result(
                f"获取 {rj_code} 的元数据失败，请检查 RJ 号是否正确或稍后重试。"
            )
            return

        age = metadata.get('age_category', '')
        is_r18 = (age == 'R18')
        show_r18_cover = bool(self.config.get('r18_show_cover', False))
        include_cover = (not is_r18) or show_r18_cover
        text = self._format_metadata(metadata, include_cover=include_cover)
        if is_r18 and not show_r18_cover:
            text += '\nR18 作品不发送封面图片'

        cover_path: str | None = None

        # 允许发送封面时：下载封面图片，与文字合并为一条消息发送
        if include_cover and metadata.get('cover_url'):
            cover_path = await self._download_cover(metadata['cover_url'])
            if cover_path:
                # 使用消息链将图片和文字合并到一条消息中
                chain = [
                    Comp.Plain(text),
                    Comp.Image.fromFileSystem(cover_path),
                ]
                yield event.chain_result(chain)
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

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def terminate(self):
        """插件卸载/停用时调用"""
        pass
