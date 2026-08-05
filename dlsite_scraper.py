#!/usr/bin/env python3
"""
DLsite 作品元数据爬虫 — 整合版
输入 RJ 号，自动返回对应的元数据 (JSON 格式)。

用法:
    python dlsite_scraper.py <RJCODE> [options]

示例:
    python dlsite_scraper.py RJ01001576
    python dlsite_scraper.py RJ01001576 --locale ja_jp
    python dlsite_scraper.py RJ01001576 --no-cache --pretty

依赖:
    pip install aiohttp peewee
"""

import sys
import os

# ---------------------------------------------------------------------------
# 修复: 当脚本所在目录包含 locale.py / enum.py 等与标准库同名的文件时，
# 它们会遮蔽 stdlib 模块，导致 argparse 等内部逻辑崩溃。
# 这里把脚本自身目录从 sys.path 最前面移除，避免遮蔽。
# ---------------------------------------------------------------------------
_script_dir = os.path.dirname(os.path.abspath(__file__))
if sys.path and os.path.abspath(sys.path[0]) == _script_dir:
    sys.path.pop(0)

import asyncio
import json
import re
import argparse
from enum import Enum
from typing import Optional, Final, TypedDict
from urllib.request import getproxies

import aiohttp
from peewee import SqliteDatabase, Model, CharField, TextField


# ============================================================================
# 1. 语言 / 地区枚举
# ============================================================================

class Locale(Enum):
    """scraper 支持的语言"""
    en_us = 'en_us'
    ja_jp = 'ja_jp'
    ko_kr = 'ko_kr'
    zh_cn = 'zh_cn'
    zh_tw = 'zh_tw'


# ============================================================================
# 2. 各语言的页面翻译文本 (仅保留键名，实际翻译不在元数据中使用)
# ============================================================================

class Translation(TypedDict):
    AGE: str
    GENRE: str
    RELEASE_DATE: str
    SERIES_NAME: str
    PRODUCT_FORMAT: str
    EVENT: str
    AUTHOR: str
    SCENARIO: str
    ILLUSTRATION: str
    MUSIC: str
    VOICE_ACTOR: str


TRANSLATIONS: dict[Locale, Translation] = {
    Locale.en_us: {
        "AGE": "Age Rating",
        "GENRE": "Genre",
        "RELEASE_DATE": "Release Date",
        "SERIES_NAME": "Series Name",
        "PRODUCT_FORMAT": "Product Format",
        "EVENT": "Event",
        "AUTHOR": "Author",
        "SCENARIO": "Scenario",
        "ILLUSTRATION": "Illustration",
        "MUSIC": "Music",
        "VOICE_ACTOR": "Voice Actor",
    },
    Locale.ja_jp: {
        "AGE": "年齢指定",
        "GENRE": "ジャンル",
        "RELEASE_DATE": "販売日",
        "SERIES_NAME": "シリーズ名",
        "PRODUCT_FORMAT": "作品形式",
        "EVENT": "イベント",
        "AUTHOR": "作者",
        "SCENARIO": "シナリオ",
        "ILLUSTRATION": "イラスト",
        "MUSIC": "音楽",
        "VOICE_ACTOR": "声優",
    },
    Locale.ko_kr: {
        "AGE": "연령 지정",
        "GENRE": "장르",
        "RELEASE_DATE": "판매일",
        "SERIES_NAME": "시리즈명",
        "PRODUCT_FORMAT": "작품 형식",
        "EVENT": "이벤트",
        "AUTHOR": "작가",
        "SCENARIO": "시나리오",
        "ILLUSTRATION": "일러스트",
        "MUSIC": "음악",
        "VOICE_ACTOR": "성우",
    },
    Locale.zh_cn: {
        "AGE": "年龄指定",
        "GENRE": "分类",
        "RELEASE_DATE": "贩卖日",
        "SERIES_NAME": "系列名",
        "PRODUCT_FORMAT": "作品类型",
        "EVENT": "活动",
        "AUTHOR": "作者",
        "SCENARIO": "剧情",
        "ILLUSTRATION": "插画",
        "MUSIC": "音乐",
        "VOICE_ACTOR": "声优",
    },
    Locale.zh_tw: {
        "AGE": "年齡指定",
        "GENRE": "分類",
        "RELEASE_DATE": "販賣日",
        "SERIES_NAME": "系列名",
        "PRODUCT_FORMAT": "作品類型",
        "EVENT": "活動",
        "AUTHOR": "作者",
        "SCENARIO": "劇本",
        "ILLUSTRATION": "插畫",
        "MUSIC": "音樂",
        "VOICE_ACTOR": "聲優",
    },
}


# ============================================================================
# 3. 作品元数据结构
# ============================================================================

class WorkMetadata(TypedDict):
    """同人作品元数据"""
    rjcode: str          # RJ 号
    work_name: str       # 作品名
    maker_id: str        # 社团 ID
    maker_name: str      # 社团名
    release_date: str    # 发售日 (YYYY-MM-DD)
    series_id: str       # 系列 ID
    series_name: str     # 系列名
    age_category: str    # 年龄分级: GEN / R15 / R18
    tags: list[str]      # 标签列表
    cvs: list[str]       # 声优列表
    cover_url: str       # 封面图片 URL
    price_jpy: int       # 日元价格
    price_cny: float     # 人民币价格
    rating: float        # 平均评分 (1-5)
    rating_count: int    # 评分总人数
    work_type: str       # 作品类型 (音声・ASMR / 漫画 / 游戏 等)
    intro: str           # 作品简介
    scenario: list[str]  # 剧本作者列表
    illust: list[str]    # 插画师列表
    file_format: str     # 文件格式 (WAV / MP3 等)
    file_size: str       # 文件总大小 (如 3.23GB)
    rank_total: int      # 综合榜排名
    rank_week: int       # 周榜排名
    rank_month: int      # 月榜排名
    rank_year: int       # 年榜排名
    options: list[str]   # 作品特性 (独占 / 原创作品 等)


# ============================================================================
# 4. DLsite URL 工具 & 正则
# ============================================================================

class Dlsite:
    """DLsite 相关的 URL 拼接、正则匹配"""

    # 匹配 RJ 号 (含 BJ/VJ/RG/SRI 等变体)
    WORKNO_PATTERN: Final = re.compile(r'[RBV]J(\d{6}|\d{8})(?!\d+)')
    RJCODE_PATTERN: Final = re.compile(r'RJ(\d{6}|\d{8})(?!\d+)')

    @staticmethod
    def parse_workno(string: str) -> Optional[str]:
        """从字符串中提取 workno (如 RJ123456)"""
        match = Dlsite.WORKNO_PATTERN.search(string.upper())
        if match:
            return match.group()
        return None

    @staticmethod
    def compile_product_api_url(rjcode: str) -> str:
        """拼接作品信息 API 的 URL"""
        return f'https://www.dlsite.com/maniax/api/=/product.json?workno={rjcode}'

    @staticmethod
    def compile_work_page_url(rjcode: str) -> str:
        """拼接作品页面的 URL"""
        return f'https://www.dlsite.com/maniax/work/=/product_id/{rjcode}.html'


# ============================================================================
# 5. SQLite 缓存数据库
# ============================================================================

# 缓存数据库文件放在脚本同目录下
_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache.db')
_cache_db = SqliteDatabase(_DB_PATH)


class WorkMetadataCache(Model):
    """作品元数据缓存表"""
    rjcode = CharField(primary_key=True, max_length=12)
    metadata = TextField()  # JSON 字符串

    class Meta:
        database = _cache_db


# ============================================================================
# 6. 代理获取工具
# ============================================================================

def _format_size(num: int) -> str:
    """将字节数格式化为可读字符串，如 3466657280 -> 3.23GB。"""
    if not num:
        return ''
    size = float(num)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if size < 1024 or unit == 'TB':
            return f'{size:.2f}{unit}' if unit != 'B' else f'{size:.0f}{unit}'
        size /= 1024
    return ''


def _get_system_proxy() -> Optional[str]:
    """获取系统代理 URL，供 aiohttp 使用。"""
    proxies = getproxies()
    # 优先 https，回退 http
    proxy = proxies.get('https') or proxies.get('http')
    if proxy and proxy.startswith(r'https://'):
        # https://github.com/psf/requests/issues/5943
        proxy = proxies.get('http') or proxy
    return proxy or None


# ============================================================================
# 7. 爬虫核心逻辑
# ============================================================================

class Scraper:
    """DLsite 作品信息爬虫"""

    def __init__(
        self,
        locale: Locale = Locale.zh_cn,
        proxy: Optional[str] = None,
        connect_timeout: int = 10,
        read_timeout: int = 10,
        sleep_interval: float = 3,
    ):
        self._locale = locale
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._sleep_interval = sleep_interval
        if proxy is None:
            proxy = _get_system_proxy()
        self._proxy = proxy
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(
                connect=connect_timeout,
                sock_read=read_timeout,
            ),
        )

    # ------------------------------------------------------------------
    # 内部: HTTP 请求
    # ------------------------------------------------------------------

    async def _request_product_api(self, rjcode: str) -> dict:
        """
        请求 DLsite 作品信息 API，返回 product_info 字典。
        如果作品不存在 (返回空列表)，手动抛出 404 错误。
        """
        url = Dlsite.compile_product_api_url(rjcode)
        params = {'locale': self._locale.value}
        async with self._session.get(url, params=params, proxy=self._proxy) as resp:
            data = await resp.json()
            if len(data) == 0:
                raise aiohttp.ClientResponseError(
                    resp.request_info, resp.history, status=404, message='Not Found'
                )
            resp.raise_for_status()
            product_info = data[0]

        await asyncio.sleep(self._sleep_interval)
        return product_info

    async def close(self):
        """关闭 aiohttp session。"""
        await self._session.close()

    # ------------------------------------------------------------------
    # 公共: 抓取原始数据 / 元数据
    # ------------------------------------------------------------------

    async def scrape_raw(self, rjcode: str) -> dict:
        """返回原始 product_info 字典，不做任何字段提取。"""
        rjcode = rjcode.upper()
        if not Dlsite.WORKNO_PATTERN.fullmatch(rjcode):
            raise ValueError(f"无效的 RJ 号格式: {rjcode!r}")
        return await self._request_product_api(rjcode)

    async def scrape_metadata(self, rjcode: str) -> WorkMetadata:
        """
        根据 RJ 号抓取作品元数据。

        参数:
            rjcode: 作品 RJ 号，如 'RJ01001576' (大小写不敏感)

        返回:
            WorkMetadata 字典

        异常:
            ValueError  — RJ 号格式不合法
            aiohttp.ClientResponseError — 作品不存在或网络错误
        """
        rjcode = rjcode.upper()
        if not Dlsite.WORKNO_PATTERN.fullmatch(rjcode):
            raise ValueError(f"无效的 RJ 号格式: {rjcode!r}")

        return await self._scrape_metadata_from_product_api(rjcode)

    async def _scrape_metadata_from_product_api(self, workno: str) -> WorkMetadata:
        """核心抓取逻辑: 调 API → 解析 JSON → 组装 WorkMetadata"""
        product_info = await self._request_product_api(workno)

        # 处理翻译作品: 原始作品的社团/系列信息更准确
        translation_info = product_info.get('translation_info', None)
        original_workno = translation_info.get('original_workno', None) if translation_info else None
        original_product_info = None
        if original_workno:
            try:
                original_product_info = await self._request_product_api(original_workno)
            except Exception:
                # 原始作品获取失败不影响主流程，回退到翻译作品自身信息
                original_product_info = None

        # --- 组装元数据 ---
        metadata: WorkMetadata = {
            'rjcode': product_info['workno'],
            'work_name': product_info['work_name'],
            'maker_id': (original_product_info or product_info).get('maker_id', ''),
            'maker_name': (original_product_info or product_info).get('maker_name', ''),
            'release_date': (product_info.get('regist_date') or '')[:10],
            'series_name': (original_product_info or product_info).get('series_name', ''),
            'series_id': (original_product_info or product_info).get('series_id', ''),
            'age_category': '',
            'tags': [],
            'cvs': [],
            'cover_url': '',
            'price_jpy': 0,
            'price_cny': 0.0,
            'rating': 0.0,
            'rating_count': 0,
            'work_type': '',
            'intro': '',
            'scenario': [],
            'illust': [],
            'file_format': '',
            'file_size': '',
            'rank_total': 0,
            'rank_week': 0,
            'rank_month': 0,
            'rank_year': 0,
            'options': [],
        }

        # 封面 URL
        image_main = product_info.get('image_main')
        if image_main and isinstance(image_main, dict) and 'url' in image_main:
            metadata['cover_url'] = 'https:' + image_main['url']

        # 标签
        for genre in product_info.get('genres', []) or []:
            if isinstance(genre, dict) and 'name' in genre:
                metadata['tags'].append(genre['name'])

        # 声优
        creaters = product_info.get('creaters')
        if isinstance(creaters, dict) and 'voice_by' in creaters:
            for cv in creaters['voice_by']:
                if isinstance(cv, dict) and 'name' in cv:
                    metadata['cvs'].append(cv['name'])

        # 年龄分级
        age_category = product_info.get('age_category', 0)
        if age_category == 1:
            metadata['age_category'] = 'GEN'
        elif age_category == 2:
            metadata['age_category'] = 'R15'
        elif age_category == 3:
            metadata['age_category'] = 'R18'

        # 价格 (JPY / CNY)
        currency_price = product_info.get('currency_price') or {}
        metadata['price_jpy'] = currency_price.get('JPY', 0)
        metadata['price_cny'] = currency_price.get('CNY', 0.0)

        # 评分 (加权平均)
        rate_detail = product_info.get('rate_count_detail') or {}
        total_votes = 0
        total_score = 0.0
        for star in range(1, 6):
            count = rate_detail.get(str(star), 0)
            total_votes += count
            total_score += star * count
        metadata['rating_count'] = total_votes
        if total_votes > 0:
            metadata['rating'] = round(total_score / total_votes, 2)

        # 作品类型
        metadata['work_type'] = product_info.get('work_type_string', '') or ''

        # 简介
        metadata['intro'] = product_info.get('intro_s', '') or ''

        # 剧本作者 / 插画师
        creaters = product_info.get('creaters') or {}
        if isinstance(creaters, dict):
            for key, target in (('scenario_by', 'scenario'), ('illust_by', 'illust')):
                for item in creaters.get(key, []) or []:
                    if isinstance(item, dict) and item.get('name'):
                        metadata[target].append(item['name'])

        # 文件格式 (WAV 等 + MP3同梱 等特殊格式)
        file_type = product_info.get('file_type_string', '') or ''
        file_type_special = product_info.get('file_type_special', '') or ''
        metadata['file_format'] = '、'.join(
            x for x in (file_type, file_type_special) if x
        )

        # 文件总大小 (优先使用 bytes 计算总量，兼容多分卷作品)
        total_bytes = product_info.get('contents_file_size') or 0
        if total_bytes:
            metadata['file_size'] = _format_size(total_bytes)
        else:
            contents = product_info.get('contents') or []
            if contents and isinstance(contents[0], dict):
                metadata['file_size'] = contents[0].get('file_size_unit', '') or ''

        # 排名
        metadata['rank_total'] = product_info.get('rank_total') or 0
        metadata['rank_week'] = product_info.get('rank_week') or 0
        metadata['rank_month'] = product_info.get('rank_month') or 0
        metadata['rank_year'] = product_info.get('rank_year') or 0

        # 作品特性 (独占 / 原创作品 等)
        work_options = product_info.get('work_options') or {}
        if isinstance(work_options, dict):
            for option in work_options.values():
                if isinstance(option, dict) and option.get('name'):
                    metadata['options'].append(option['name'])

        return metadata


# ============================================================================
# 8. 带缓存的爬虫 (继承 Scraper)
# ============================================================================

class CachedScraper(Scraper):
    """
    带 SQLite 缓存的爬虫。
    首次抓取后自动缓存；再次查询相同 RJ 号时直接返回缓存结果。
    """

    def __init__(
        self,
        locale: Locale = Locale.zh_cn,
        proxy: Optional[str] = None,
        connect_timeout: int = 10,
        read_timeout: int = 10,
        sleep_interval: float = 3,
    ):
        super().__init__(locale, proxy, connect_timeout, read_timeout, sleep_interval)
        _cache_db.connect(reuse_if_open=True)
        _cache_db.create_tables([WorkMetadataCache], safe=True)

    async def scrape_metadata(self, rjcode: str) -> WorkMetadata:
        """带缓存层: 先查缓存，未命中则抓取并写入缓存"""
        rjcode = rjcode.upper()

        # 1. 查询缓存
        cache_row: Optional[WorkMetadataCache] = WorkMetadataCache.get_or_none(
            WorkMetadataCache.rjcode == rjcode
        )
        if cache_row is not None:
            metadata: WorkMetadata = json.loads(cache_row.metadata)
            return metadata

        # 2. 缓存未命中 → 抓取
        metadata = await super().scrape_metadata(rjcode)

        # 3. 写入缓存
        WorkMetadataCache.create(
            rjcode=rjcode,
            metadata=json.dumps(metadata, indent=2, ensure_ascii=False),
        )
        return metadata


class NoCacheScraper(Scraper):
    """不使用缓存的爬虫 (直接调 API，不依赖 peewee/SQLite)"""
    pass  # 完全继承 Scraper，不做任何缓存操作


# ============================================================================
# 9. 供外部调用的便捷异步函数
# ============================================================================

async def get_dlsite_info(rj_code: str) -> WorkMetadata:
    """供 AstrBot 插件调用的便捷函数：根据 RJ 号获取作品元数据。

    每次直接请求 API，不使用缓存。

    Args:
        rj_code: RJ 号，如 'RJ123456' 或 'RJ12345678'（大小写不敏感）

    Returns:
        WorkMetadata 字典，由调用方自行格式化。
    """
    scraper = NoCacheScraper(locale=Locale.zh_cn)
    try:
        metadata = await scraper.scrape_metadata(rj_code)
    finally:
        await scraper.close()
    return metadata


# ============================================================================
# 10. CLI 入口
# ============================================================================

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='dlsite_scraper',
        description='DLsite 作品元数据爬虫 — 输入 RJ 号，返回 JSON 格式的元数据',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
示例:
    python dlsite_scraper.py RJ01001576
    python dlsite_scraper.py RJ01001576 --locale ja_jp
    python dlsite_scraper.py RJ01001576 --pretty
    python dlsite_scraper.py RJ01001576 --no-cache --pretty
        ''',
    )
    parser.add_argument(
        'rjcode',
        help='作品 RJ 号 (如 RJ01001576)，也支持 BJ/VJ 前缀',
    )
    parser.add_argument(
        '--locale', '-l',
        default='zh_cn',
        choices=[e.value for e in Locale],
        help='API 请求使用的语言区域 (默认: zh_cn)',
    )
    parser.add_argument(
        '--pretty', '-p',
        action='store_true',
        help='美化 JSON 输出 (带缩进)',
    )
    parser.add_argument(
        '--no-cache', '-n',
        action='store_true',
        help='不使用缓存，每次都直接请求 API',
    )
    parser.add_argument(
        '--raw', '-r',
        action='store_true',
        help='输出原始 product_info JSON（方便查看 API 返回了哪些字段）',
    )
    parser.add_argument(
        '--timeout', '-t',
        type=int,
        default=10,
        help='HTTP 请求超时秒数 (默认: 10)',
    )
    parser.add_argument(
        '--sleep', '-s',
        type=float,
        default=3,
        help='两次请求之间的等待间隔秒数 (默认: 3)',
    )
    return parser


async def _main_async(args):
    locale = Locale(args.locale)
    scraper_cls = NoCacheScraper if args.no_cache else CachedScraper
    scraper = scraper_cls(
        locale=locale,
        connect_timeout=args.timeout,
        read_timeout=args.timeout,
        sleep_interval=args.sleep,
    )

    try:
        if args.raw:
            result = await scraper.scrape_raw(args.rjcode)
        else:
            result = await scraper.scrape_metadata(args.rjcode)
    finally:
        await scraper.close()

    return result


def main(argv: Optional[list[str]] = None):
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        result = asyncio.run(_main_async(args))
    except ValueError as e:
        print(f'[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except aiohttp.ClientResponseError as e:
        print(f'[错误] HTTP {e.status}: 作品不存在或无法访问 ({args.rjcode})', file=sys.stderr)
        sys.exit(1)
    except aiohttp.ClientError as e:
        print(f'[错误] 网络请求失败: {e}', file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f'[错误] 未知错误: {type(e).__name__}: {e}', file=sys.stderr)
        sys.exit(1)

    indent = 2 if args.pretty else None
    print(json.dumps(result, indent=indent, ensure_ascii=False))


if __name__ == '__main__':
    main()