# Changelog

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
