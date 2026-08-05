"""作品元数据 → 展示文本的格式化模块，与插件消息监听逻辑解耦。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .dlsite_scraper import WorkMetadata

if TYPE_CHECKING:
    from .main import Config


# 年龄分级码 → 展示文案
AGE_LABELS = {'GEN': '全年龄', 'R15': 'R15', 'R18': 'R18'}

# (Config 属性名, 展示标签, 元数据键, 取值方式)
FIELD_TOGGLES = (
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


def format_rank(metadata: WorkMetadata) -> str:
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


def format_field(config: Config, metadata: WorkMetadata, toggle: str, label: str, key: str, kind: Any) -> str | None:
    """根据开关与数据生成一行文本；数据缺失或为空时返回 None。"""
    if not getattr(config, toggle):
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
        rank_str = format_rank(metadata)
        return f"{label}: {rank_str}" if rank_str else None

    value = metadata.get(key) or ''
    if not value:
        return None
    if key == 'age_category':
        value = AGE_LABELS.get(value, value)
    if key == 'intro' and len(value) > 100:
        value = value[:100] + '…'
    return f"{label}: {value}"


def format_metadata(metadata: WorkMetadata, config: Config, include_cover: bool) -> str:
    """将元数据字典格式化为可读文本。include_cover 控制是否附带封面链接。"""
    lines: list[str] = [f"{metadata['rjcode']}  {metadata['work_name']}"]
    for toggle, label, key, kind in FIELD_TOGGLES:
        line = format_field(config, metadata, toggle, label, key, kind)
        if line:
            lines.append(line)
    if include_cover and metadata.get('cover_url'):
        lines.append('封面:')
    return '\n'.join(lines)
