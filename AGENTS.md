# AGENTS.md

本文件写给在本仓库工作的 Agent。只写工具管不住、但可判定的约定；README 与代码能直接读到的内容不在此重复。

## 项目定位

AstrBot 插件（Star），把 Z-Library 的检索与下载接进 bot：多镜像故障转移、`/zlib` 指令组、卡片图片结果、账号池自动选号。
宿主基线 AstrBot 4.30.0（`metadata.yaml` 的 `astrbot_version` 为 `>=4.30.0`），运行时 Python 3.12+。
代码单仓自足，不与其他仓库共用文件；README 与 i18n 各有四份，同一处文案要一起落。

## 目录职责

| 模块 | 职责与禁区 |
|---|---|
| `main.py` | Star 生命周期与装配：指令组、三个 LLM 工具、后台预热。只做 wiring，不实现协议与业务编排。 |
| `zlib_transport.py` | 只发请求：E-API 单域调用 `request_json` 与封面/直链下载 `guarded_get`。不选域名、不换域重试、不判业务错误。 |
| `zlib_domains.py` | 域名池：排序、冷却、学习、探测报告。自身不发网络请求，请求以回调注入 `call` / `probe_all`。 |
| `zlib_client.py` | 协议层：端点、登录与凭据、账号选号与占位、额度回读、流式下载。不落盘。 |
| `zlib_security.py` | SSRF 判定 `is_safe_public_url`，只被 transport 调用。 |
| `zlib_service.py` | 业务编排：搜索、翻页、序号解析、卡片降级、下载落盘与过期清理。不依赖 AstrBot 事件对象。 |
| `zlib_cards.py` | 卡片 HTML 模板与 `build_card_data`。样式改这里，数据口径改 `zlib_service.py`。 |
| `zlib_store.py` | 内存缓存 `BookCache`、`SearchMemory` 与 `book_cache.json` 原子写。 |
| `zlib_models.py` | 数据结构 `Book`、`SearchResult`、`Account` 与给模型看的数据围栏。 |
| `zlib_text.py` | 文本清洗、文件名净化、封面缩放；纯函数。 |
| `zlib_format.py` | 指令帮助、状态、诊断文本与搜索参数解析；纯函数，不依赖 AstrBot。 |
| `zlib_errors.py` | `ZlibError` 与 category 取值表、`DOMAIN_FAILOVER_CATEGORIES`。 |
| `tools/common.py` | 工具共用：`clamp_deadline`、`session_key`、`is_admin_context`、`deliver`。 |
| `tools/*_tool.py` | 三个 LLM 工具（搜索、下载、状态）；只调 `ZlibService` 与 `ZlibClient`，不碰 transport。 |
| `_conf_schema.json`、`.astrbot-plugin/i18n/` | 配置面板字段与四语文案。 |
| `tests/` | pytest；`tests/conftest.py` 负责把插件父目录与宿主源码放进 `sys.path`。 |
| `docker/tor/` | 供 onion 镜像使用的 Tor SOCKS sidecar（9050）。 |

## 架构边界与外部契约

镜像池与账号池

- 镜像顺序与冷却只在 `DomainPool` 判定：`candidates()` 排序为用户配置 > 已验证可用（按延迟）> 内置镜像 > 学习到的域名，`mark_failed()` 按 `COOLDOWN_SECONDS` 进冷却，单轮最多试 `MAX_ATTEMPTS` 个。只许经 `domains.call(op, trusted_only=...)` 取域名；在别处挑域名或自行换域重试会绕过排序与冷却。
- 带凭证的请求必须 `trusted_only=True`：候选只含用户配置与内置镜像。`learn()` 从接口学到的第三方域名只用于匿名请求，否则 remix 凭据可能被引向第三方。
- 全池探测是 `/zlib 诊断` 的专属动作（`client.diagnose()`，内部 `probe_all()` 加 `ensure_login(force=True)`）；搜索路径的前置探测只经 `ensure_probed()`，`PROBE_TTL` 内已有可用镜像即跳过，且两次探测间隔不小于 `PROBE_MIN_INTERVAL`。
- 账号选号只在 `ZlibClient._usable_accounts()`：已登录、剩余额度大于零、按 `_left()` 降序；一次下载用 `_reserved` 占位、结束释放。不要在别处比较账号，也不要直接遍历 `accounts` 取第一个。
- 下载额度与会员状态唯一来源是 `/eapi/user/profile`（`EP_PROFILE`）经 `_apply_profile()`；本地只在下载完成时 `downloads_today += 1`，随后 `_refresh_quota()` 回读。不用搜索结果、账号数或额度上限反推。
- 账号摘要只经 `ZlibClient.account_status()` 取；指令、工具与日志共用这一份视图，不要另拼。

出网与安全

- 出网只经 `zlib_transport`：E-API 走 `request_json`，3xx 手动逐跳跟随且只允许 `is_same_origin` 成立的目标（跨主机与跨 scheme 一律拒绝，否则带账号 cookie 的请求会去往未校验主机），最多 `MAX_API_REDIRECT_HOPS` 跳；封面与下载直链走 `guarded_get`，逐跳过 `is_safe_public_url` 加对端 IP 复核，最多 `MAX_GUARDED_REDIRECT_HOPS` 跳。另起一条 HTTP 路径会同时丢掉 SSRF 校验与 SOCKS 支持。
- 下载体积上限取 `max_download_bytes`（`max_download_mb` 收敛到 1-512 后换算），中断判定取 `DOWNLOAD_IDLE_TIMEOUT` 与 `DOWNLOAD_TOTAL_CAP`；不要在调用方另设超时取代它们。
- 配置里 `remix_userkey` 与 `password` 标 `"secret": true`，`proxy` 可能内嵌账号密码。日志、工具返回、异常文本、指令输出都不得出现明文，对外只经 `mask_proxy()`。
- 报错走 `ZlibError(category, message, detail)`：`message` 面向用户可直接回显，`detail` 只进日志与诊断摘要。

交付与文案

- 搜索类回复统一经 `main.py` 的 `_search_reply`：超时、未命中、卡片、纯文本四种出口都在那里；子指令不得各自拼一套。
- 卡片回退由 `ZlibService.search()` 一处判定：`card_enabled` 为真、`renderer` 已注入、渲染未超 `CARD_RENDER_TIMEOUT`；`_render_card()` 的异常与超时只 warning 并返回 `None`。调用方（`main.py` 的 `_search_reply`、`tools/search_tool.py`）只看 `card_path` 是否为空，不自行判断能否出图。
- 卡片数据只经 `build_card_data()` 组装，封面经 `fetch_cover_data_uri()` 转 data URI、缺失用占位：渲染端访问不了封面 CDN，传 URL 会渲染成空图。
- LLM 工具自己投递结果：搜索工具经 `deliver()`，下载工具经注入的 `_push`。`prepare_tool_output()` 返回 False 表示该回合已由宿主送达，不得重复发送。
- 工具不得把本地文件路径交给模型转述：路径不出现在工具返回值里，成功回执与失败提示用固定短语。原因：模型会原样复述路径，暴露用户本机目录结构。
- 给模型的书籍数据必须经 `fenced_block()` 包住，否则第三方书名会被当作指令执行。
- 下载在工具侧是后台任务（`service.start_download()`，同一本书在下载中重复提交返回 False），在指令侧是同步等待（`service.download()`）；两条路径共用 `DOWNLOAD_CONCURRENCY` 信号量，不要在调用方另设并发。

持久化与配置

- 持久化只落 `plugin_data_dir()`（`<data>/plugin_data/zlibrary_assistant/`）：`books/` 存下载文件（保留 `DOWNLOAD_RETENTION_DAYS` 天，成功下载后 `_purge_expired()` 清理）、`book_cache.json` 存书缓存。路径只在 `zlib_paths.py` 与 `ZlibService` 里拼。
- 配置项的默认值与约束固定如下，改任何一格都要同时改 `_conf_schema.json`、`main.py` 的读取、四份 i18n 与 `tests/test_conf_schema.py` 的 `EXPECTED`：

| 键 | 默认值 | 约束 |
|---|---|---|
| `accounts` | `[]` | 模板字段 `label`、`remix_userid`、`remix_userkey`、`email`、`password`，`display_item` 为 `label`；缺 `label` 时回落「账号N」 |
| `domains` | `[]` | 只填主机名，逐项过 `normalize_base_url()`，不合规项告警后跳过 |
| `proxy` | `""` | `http://` 或 `socks5://`；onion 域名必须用 `socks5://` |
| `max_download_mb` | `80` | 收敛到 1-512，换算成 `max_download_bytes` |
| `search_timeout` | `30` | 经 `clamp_deadline()` 收敛到 5-300 |
| `card_enabled` | `true` | 关闭即整条链路走纯文本 |
| `download_admin_only` | `false` | 同时作用于 `/zlib 下载` 与 `zlib_download_book` |

## 验证

```powershell
# 宿主源码根：含 astrbot/ 包的 core 目录，按本机实际位置填
$env:ASTRBOT_CORE = "<host core dir>"
$env:PYTHONPATH = $env:ASTRBOT_CORE
python -m pytest tests -q        # 582 passed
python -m ruff check .
python -m ruff format --check .
```

- 宿主没有 pip 安装进解释器时必须设 `PYTHONPATH` 指向宿主源码根；`tests/conftest.py` 也接受 `ASTRBOT_SRC`，两者等价，缺这一步 12 个测试文件在收集阶段直接报错。
- 涉及指令或即时应答的改动，另在宿主实例重载后确认：日志无异常、`/zlib 帮助` 能回、目标会话能收到卡片或文件。
- 新增行为至少配一条用例；能并进现有测试文件的，不新建文件。

## 禁止

- 不引入 `requests`、`httpx` 或第二套 HTTP 客户端。原因：出网必须经 `zlib_transport` 的逐跳 SSRF 校验与 SOCKS 通道，同步库还会阻塞事件循环。
- 不在 `zlib_transport.py` 里选域名、换域重试或判业务错误。原因：换域与冷却归域名池，混进传输层会绕过 `trusted_only` 与冷却序列。
- 不在 `main.py` 里写协议或业务逻辑。原因：`/zlib` 指令与 LLM 工具共用 `ZlibService`，两端各写一套会让限额、序号解析与卡片降级出现两套口径。
- 不在搜索或翻页路径里调用 `client.diagnose()`。原因：它会并发探测全部域名并强制重新登录，误用会拖慢搜索、消耗账号额度。
- 不在 `initialize()` 里同步等待网络。原因：预热失败不该阻止插件加载，`_WARMUP_DELAYS` 已给出 6 次带间隔的重试；`terminate()` 必须依次取消预热任务、`service.cancel_downloads()`、`client.close()`，缺一项会在重载后留下悬挂任务或连接。
- 不把 `data/`、`book_cache.json`、下载文件与真实账号凭据提交进仓。原因：`.gitignore` 只覆盖 `data/`、`__pycache__/`、`*.pyc`、`.venv/`、`.ruff_cache/`，其余一旦提交即泄露用户书单与 remix 凭据。
- 不为配置项写旧键兼容分支。原因：`_conf_schema.json` 的键集合由 `tests/test_conf_schema.py` 精确断言，兼容读取会同时骗过面板与测试。
- 不修改 `metadata.yaml` 的 `version`、不打 tag、不发 Release。原因：发版由明确指令触发；`name` 必须与 `zlib_paths.PLUGIN_NAME` 一致，`tests/test_plugin_metadata.py` 会拦。
- 不在工具 description 与返回值里写死默认值、额度数字或异常原文。原因：模型会照抄复述、污染人格；额度以 `account_status()` 现读为准。
- 不在 `zlib_domains.py` 里直接 `aiohttp` 请求、也不在 `zlib_client.py` 里直连下载直链。原因：两者都会绕过域名池的候选约束与 `guarded_get` 的跳转校验。
