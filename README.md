## Umamusume Support Card Resource Downloader

从 Bilibili Wiki 的 `支援卡一览` 自动抓取全部支援卡详情页，提取角色名与支援卡 ID，并下载高清原图到 `resources/`。

项目结构（三层）：

- `biligame_api.py`：API 层（MediaWiki API 请求与响应解析）
- `card_parser.py`：Parser 层（列表页/详情页 HTML 解析）
- `main.py`：Runner 层（CLI、并发调度、下载与进度条）

文件命名格式：

- `角色名_支援卡ID.png`
- 示例：`无声铃鹿_30002.png`

## Run

```bash
.venv/bin/python main.py
```

常用参数：

- `--dry-run`：只解析，不下载
- `--limit N`：仅处理前 N 张卡，便于调试
- `--concurrency N`：并发数（默认 4，建议 3-6）
- `--retries N`：网络/API 临时失败重试次数（默认 2）
- `--delay N`：全局请求最小间隔秒数（默认 0，建议 0.1-0.4）
- `--overwrite`：覆盖已存在文件
- `--quiet-list`：只显示数量，不打印完整卡片标题列表

示例：

```bash
.venv/bin/python main.py --concurrency 4 --delay 0.2 --retries 3 --quiet-list
```
