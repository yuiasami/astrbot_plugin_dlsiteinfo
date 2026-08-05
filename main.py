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

    # 年龄分级码 → 展示文案
    _AGE_LABELS = {'GEN': '全年龄', 'R15': 'R15', 'R18': 'R18'}

    # 各字段开关对应的配置键、展示标签与取值方式
    _FIELD_TOGGLES = (
        ('show_maker', '社团', 'maker_name', str),
        ('show_work_type', '作品类型', 'work_type', str),
        ('show_release_date', '发售日', 'release_date', str),
        ('show_series', '系列', 'series_name', str),
        ('show_age', '年龄限制', 'age_category', str),
        ('show_tags', '标签', 'tags', list),
        ('show_cvs', '声优', 'cvs', list),
        ('show_rating', '评分', 'rating', 'rating'),
        ('show_price', '价格', 'price', 'price'),
        ('show_scenario', '剧本', 'scenario', list),
        ('show_illust', '插画', 'illust', list),
        ('show_file_format', '文件格式', 'file_format', str),
        ('show_file_size', '文件大小', 'file_size', str),
        ('show_rank', '排名', 'rank', 'rank'),
        ('show_options', '作品特性', 'options', list),
        ('show_intro', '简介', 'intro', str),
    )

    @staticmethod
    def _format_rank(metadata: dict) -> str:
        """拼接非零的榜单排名，如 '综合榜 #190 周榜 #1 月榜 #1 年榜 #31'。"""
        parts = []
        for key, label in (
            ('rank_total', '综合'),
            ('rank_week', '周'),
            ('rank_month', '月'),
            ('rank_year', '年'),
        ):
            value = metadata.get(key) or 0
            if value:
                parts.append(f"{label}榜 #{value}")
        return ' '.join(parts)

    @staticmethod
    def _format_field(config, metadata: dict, toggle: str, label: str, key: str, kind) -> str | None:
        """根据开关与数据生成一行文本；数据缺失或为空时返回 None。"""
        if not config.get(toggle, True):
            return None

        if kind is list:
            values = metadata.get(key) or []
            if not values:
                return None
            return f"{label}: {', '.join(values[:10])}"
        if kind == 'rating':
            rating = metadata.get('rating') or 0
            rating_str = f"{rating:.1f}" if rating else "暂无"
            return f"{label}: {rating_str} / 5.0 ({metadata.get('rating_count', 0)} 人评价)"
        if kind == 'price':
            price_jpy = metadata.get('price_jpy') or 0
            price_cny = metadata.get('price_cny') or 0
            return f"{label}: {price_cny:.2f} CNY / ¥{price_jpy:,} JPY"
        if kind == 'rank':
            rank_str = DlsiteInfoPlugin._format_rank(metadata)
            return f"{label}: {rank_str}" if rank_str else None

        value = metadata.get(key) or ''
        if not value:
            return None
        if key == 'age_category':
            value = DlsiteInfoPlugin._AGE_LABELS.get(value, value)
        if key == 'intro' and len(value) > 100:
            value = value[:100] + '…'
        return f"{label}: {value}"

    @staticmethod
    def _format_metadata(metadata: dict, config, include_cover: bool) -> str:
        """将元数据字典格式化为可读文本。include_cover 控制是否附带封面链接。"""
        lines: list[str] = [f"{metadata['rjcode']}  {metadata['work_name']}"]
        for toggle, label, key, kind in DlsiteInfoPlugin._FIELD_TOGGLES:
            line = DlsiteInfoPlugin._format_field(config, metadata, toggle, label, key, kind)
            if line:
                lines.append(line)
        if include_cover and metadata.get('cover_url'):
            lines.append('封面:')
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
        show_cover = bool(self.config.get('show_cover', True))
        show_r18_cover = bool(self.config.get('r18_show_cover', False))
        include_cover = show_cover and ((not is_r18) or show_r18_cover)
        text = self._format_metadata(metadata, self.config, include_cover=include_cover)
        if is_r18 and not show_r18_cover:
            text += '\nR18作品默认不发送封面图片，如有需要可前往设置界面开启'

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
