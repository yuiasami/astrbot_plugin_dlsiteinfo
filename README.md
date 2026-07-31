# astrbot_plugin_dlsiteinfo

DLsite 音声数据爬取插件 —— 自动识别聊天中的 RJ 号并返回作品元数据。

## 功能

- 监听消息中的 **RJ 号**（如 `RJ123456`、`rj12345678`），大小写不敏感，支持 6 位和 8 位
- 自动从 DLsite 抓取作品元数据（标题、社团、发售日、标签、声优、评分、价格等）
- **GEN / R15** 作品：自动下载并发送封面图片
- **R18** 作品：不发送封面图片，仅展示文字信息

## 安装

将本插件放入 AstrBot 的 `data/plugins/` 目录下，重启机器人即可自动加载。

依赖项（AstrBot 会自动安装 `requirements.txt` 中声明的依赖）：

```
aiohttp>=3.8.0
peewee>=4.2.6
```

## 使用

在聊天中直接发送包含 RJ 号的文本即可触发：

```
RJ01001576 这个怎么样？
有没有听过 rj12345678
```

机器人会自动回复作品的元数据信息。

## 文件结构

```
astrbot_plugin_dlsiteinfo/
├── main.py              # 插件入口，消息监听与回复
├── dlsite_scraper.py    # DLsite 爬虫核心（API 请求、元数据解析）
├── metadata.yaml        # AstrBot 插件元信息
├── requirements.txt     # 依赖声明
└── README.md
```

## 许可证

MIT
