# DLsite 音声数据查询插件 (astrbot_plugin_dlsitedata)

自动识别聊天中的 RJ 号并返回 DLsite 作品元数据的 AstrBot 插件。

## 功能

- 被动监听聊天中的 **RJ 号**（如 `RJ123456`、`rj12345678`），大小写不敏感，支持 6 位与 8 位
- 主动指令 `/rj <RJ号>` 强制查询
- 自动抓取作品元数据：标题、社团、发售日、系列、年龄限制、标签、声优、评分、价格、作品类型、简介、剧本、插画、文件格式、文件大小、榜单排名、作品特性、封面
- **可配置的显示字段**：每个字段都有独立开关，可在插件设置页面自由组合
- GEN 分级显示为「全年龄」；R18 作品默认不发送封面，可通过 `r18_show_cover` 单独开启
- **可配置请求限速**：`sleep_interval` 控制每次请求 DLsite API 前的等待秒数
- **订阅降价提醒**：按会话隔离订阅；作品降价时自动向原会话发送提醒，重启后订阅仍会恢复

## 安装

将本插件放入 AstrBot 的 `data/plugins/` 目录下，重启机器人即可自动加载。

依赖项（AstrBot 会自动安装 `requirements.txt` 中声明的依赖）：

```
aiohttp>=3.8.0
peewee>=4.2.6
pydantic>=2.12.5
```

## 配置

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `show_cover` | bool | true | 是否发送封面图片（总开关） |
| `r18_show_cover` | bool | false | R18 作品是否发送封面图片 |
| `sleep_interval` | float | 3 | 每次请求 DLsite API 前的等待秒数（礼貌限速，设为 0 可关闭） |
| `subscription_check_interval_minutes` | int | 30 | 订阅价格检查间隔（分钟），建议设置为 30 至 60 分钟 |
| `subscription_daily_alert_limit` | int | 1 | 每个会话的每个作品每天最多提醒次数；设为 0 可关闭提醒 |
| `show_maker` / `show_work_type` / `show_release_date` / `show_series` / `show_age` / `show_tags` / `show_cvs` / `show_rating` / `show_price` | bool | true | 常用字段显示开关 |
| `show_scenario` / `show_illust` / `show_file_format` / `show_file_size` / `show_rank` / `show_options` / `show_intro` | bool | false | 进阶字段显示开关 |

## 使用

### 被动监听

在聊天中直接发送包含 RJ 号的文本即可触发：

```
RJ01001576 这个怎么样？
有没有听过 rj12345678
```

机器人会自动回复作品的元数据信息。

### 主动指令

通过指令强制查询（需要 @机器人 或使用唤醒前缀，默认唤醒前缀为 `/`）：

```
/rj RJ01001576
/rj 01001576
```

不带参数或参数不合法时会返回用法提示。

### 订阅降价提醒

订阅仅属于发出指令的会话，不会被其他用户或群聊看到、取消或收到提醒。订阅数据保存在插件目录的本地 SQLite 文件中，插件重启后自动恢复检查。

```
/rjsubscribe RJ01001576      # 订阅作品并记录当前日元价格
/rjunsubscribe RJ01001576    # 取消当前会话的订阅
/rjsubscriptions             # 查看当前会话的订阅列表
```

当最新价格低于 DLsite 返回的 `official_price` 原价时，机器人会向订阅时的原会话发送降价提醒。默认同一会话中的同一作品每天仅提醒一次，可通过 `subscription_daily_alert_limit` 调整或设为 `0` 关闭提醒。订阅和提醒消息会同时展示当前 JPY 与 CNY 价格；列表中的“当前”价格为上次定时检查到的 JPY 缓存价格。

## 文件结构

```
astrbot_plugin_dlsitedata/
├── main.py              # 插件入口，消息监听与回复
├── formatter.py         # 元数据格式化（展示层）
├── dlsite_scraper.py    # DLsite 爬虫核心（API 请求、元数据解析）
├── subscription_store.py # 订阅 SQLite 持久化
├── _conf_schema.json    # WebUI 设置面板的配置项定义
├── metadata.yaml        # AstrBot 插件元信息
├── requirements.txt     # 依赖声明
└── README.md
```

## 许可证

MIT
