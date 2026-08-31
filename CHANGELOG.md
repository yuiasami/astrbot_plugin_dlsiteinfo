# Changelog

## v1.3.0 (2026-08-31)

### Added
- 新增 `/rjsubscribe <RJ号>`、`/rjunsubscribe <RJ号>` 和 `/rjsubscriptions` 指令，支持按 AstrBot 会话隔离管理作品订阅
- 新增 SQLite 持久化订阅表；插件重启后自动恢复订阅数据和价格检查任务
- 新增可配置项 `subscription_check_interval_minutes`（默认 30 分钟），定时检查作品日元价格并向原会话发送降价提醒
- 新增 `subscription_daily_alert_limit`（默认 1），限制每个会话的每个作品每天的降价提醒次数

### Changed
- 降价判断改为以 DLsite 返回的 `official_price` 日元原价为基准；订阅和提醒消息同时显示 JPY、CNY 当前价格

## v1.2.0 (2026-08-05)

### Changed
- 重构展示层：将字段开关、年龄分级文案、榜单/价格/评分渲染等格式化逻辑从 `main.py` 抽离至独立的 `formatter.py`，`main.py` 收敛为纯事件驱动骨架，降低耦合、便于维护
- 统一 RJ 号匹配正则：插件与爬虫共用 `Dlsite.RJCODE_PATTERN`，消除两处定义不一致的潜在漂移

### Fixed
- 修复 `_handle_rj` 中宽泛的 `except Exception` 吞掉编程错误的问题：按「非法输入 / 404 作品不存在 / 网络错误 / 内部错误」分级处理，内部错误记录完整堆栈，不再被伪装成 RJ 号错误反馈给用户

### Added
- 新增插件配置项 `sleep_interval`（默认 3 秒）：控制每次请求 DLsite API 前的等待时间，用于礼貌限速，可在设置页面调整或设为 0 关闭
- `Scraper.fetch_bytes()`：复用爬虫 HTTP 会话下载二进制内容（如封面图片），避免每次下载新建会话

### Removed
- 移除 `dlsite_scraper.py` 中独立运行的 CLI 入口（`argparse`/`main()`）、`NoCacheScraper`、`get_dlsite_info()` 便捷函数及脚本目录遮蔽标准库的兼容逻辑，该模块现仅作为插件内部模块使用

## v1.1.0 (2026-08-05)

### Added
- GEN 分级的年龄限制现显示为「全年龄」
- 新增多个可显示的字段：作品类型、简介、剧本、插画、文件格式、文件大小、榜单排名、作品特性
- 新增 `show_*` 系列配置项，每个显示字段均有独立开关，用户可在插件设置页面自由组合显示内容
- 新增 `show_cover` 总开关，控制是否发送封面图片（与 `r18_show_cover` 叠加生效）

## v1.0.2 (2026-08-04)

### Added
- 新增插件配置项 `r18_show_cover`，允许用户选择 R18 作品是否显示封面图片（默认关闭）

## v1.0.1 (2026-07-31)

### Fixed
- 修复封面图片与文字分开发送的问题，改用 `chain_result` 合并为单条消息
- 修复 OneBot 协议下 `image_result` 导致图片发送超时（retcode=1200），改用 `Comp.Image.fromFileSystem`

## v1.0.0 (2026-07-31)

### Added
- 监听聊天消息中的 RJ 号（大小写不敏感，支持 6 位和 8 位）
- 自动从 DLsite 抓取作品元数据（标题、社团、发售日、标签、声优、评分、价格等）
- GEN / R15 作品自动下载并发送封面图片
- R18 作品不发送封面图片并附带提示
- 每次请求直接调用 API，不使用缓存
