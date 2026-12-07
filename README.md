# dsh-search

**把 DeepSeek 官方的网页检索能力，做成一条任何模型都能调的命令行。**

`dsh-search` 是一个 DSH（DeepSeek Harness）技能，它把 DeepSeek 的检索服务包成一个零依赖的 CLI：给一个查询，拿回结构化的网页检索结果。它本身不是模型，不生成答案——正因如此，任何 LLM、任何 harness、甚至一个 shell 脚本都能用它。

- 版本 `2.0.0`，Python 3.10+，**零第三方依赖**（只用标准库）
- 112 项单元测试
- 只做检索，不做正文抓取

两种调用方式，在 `runtime.conf` 里选：

| 模式 | 做什么 | 依赖 | 输出 | 速度 | 单次费用 |
|---|---|---|---|---|---|
| `api`（缺省） | 直接调 DeepSeek **Search API** | 只需要一个 API key | 结构化检索结果 | ~0.8s（10 查询平均） | **¥0.005** |
| `tools` | 经 `/v1/messages` 的**服务端搜索工具** | 需要支持该服务的模型 | 模型写好的答案 + 引用 | ~9s | **~¥0.026** |

同样一件事，`tools` 贵约 5 倍、慢约 18 倍——贵不是贵在搜索，是贵在让模型写答案。下面「和其他方案比」里有同查询的实测对比。

---

## 它解决什么问题

模型要回答「最近」「今天」这类问题，必须联网。联网这一步有三种做法，各有各的坑：

| 做法 | 坑 |
|---|---|
| 自己爬搜索引擎页面 | 反爬、DOM 一改就废、没有稳定字段、没有 SLA |
| 让模型调内置的 `web_search` | 绑死在某个厂商的 harness 里，换模型/换框架就得重写 |
| **调官方搜索 API** | 唯一问题是「贵不贵、麻不麻烦」 |

`dsh-search` 走的是第三条，并且把「贵」和「麻烦」都压到了很低。

## 好处

**1. 不绑模型。** `api` 模式是纯检索原语：请求里只有 `query` 和 `count`，没有任何模型参与。你在 DSH 里用 DeepSeek、换成 Qwen、换成本地部署的模型，或者干脆在 CI 脚本里调用，行为完全一致。国内几家的搜索 API 基本都挂在各自的模型平台上（账户、鉴权、计费绑在一起），海外那几家虽然是独立 REST API，但要解决出海链路——这是结构性的差别。

**2. 按次计费，便宜到接近免费。** `api` 模式按 DeepSeek 官方定价，一次成功检索 **¥0.005**——一元钱两百次，且不产生任何模型 token 费用。

**3. 失败不计费。** 官方口径是「HTTP 200 且结果非空」才算一次成功请求。重试、超时、网关抽风都不花钱。按次计费的搜索 API 里，这一条并不常见。

**4. 快且稳。** `api` 模式 10 个查询实测平均 **0.83 秒**（中位 0.79，最慢 1.51），10/10 成功；`tools` 模式因为要塞给模型推理，**~9 秒**。在 agent 的工具循环里，这个差值是线性叠加到总耗时上的。

**5. 结果密度高。** 每条结果同时给 `snippet`（原文片段）、`summary`（更长的提炼）、`date`、`site_name`：

```json
{
  "title": "涉及中国国产算力，DeepSeek再开源",
  "url": "https://baijiahao.baidu.com/s?id=...",
  "snippet": "DeepSeek宣布正式开源DeepInfer...",
  "summary": "...",
  "date": "2026-12-02T16:00:00+00:00",
  "site_name": "光明网"
}
```

`date` 和 `site_name` 是很多搜索 API 不给的，而它们恰好是「判断信息是否过时、来源是否可信」最需要的两个字段。

**6. 检索本身不计费，只有模型要钱。** DeepSeek 自 2026-11-18 起，服务端搜索与网页抓取的工具调用不再单独计费，结果拼进上下文按 token 计。所以 `tools` 模式那 ¥0.026 全是模型 token——不想为模型生成付钱就别开 `tools`。

**7. 零依赖、可审计。** 一个 `.py` 文件，标准库实现，没有 pip/npm 依赖树；本地按天记日志（耗时、结果数、费用、可选查询正文），出问题能查。

## 和其他方案比

### vs. 自己另一种模式：tools 贵约 5 倍

同一个查询「DeepSeek 最近开源了什么」，同一天同一台机器实测：

| | `api` 模式 | `tools` 模式 |
|---|---|---|
| 单次费用 | **¥0.005**（Search API 按次） | **¥0.0263**（模型 token） |
| 耗时 | **0.5s** | **9.0s** |
| 费用构成 | 一次调用，固定 | 输入 8439 + 缓存读 5376 + 输出 1150 tokens |
| 输出 | 5 条原始结果 | 一段答案 + 2 条引用 |
| 依赖 | 一个 API key | 支持服务端搜索工具的模型 |

**约 5 倍费用、18 倍延迟。**

关键在这笔钱花在哪：自 2026-11-18 起，DeepSeek 对服务端搜索与网页抓取的工具调用**本身不再单独计费**，结果拼进上下文按 token 计。所以 `tools` 那 ¥0.0263 几乎是纯模型 token——**「tools 更贵」不是搜索贵，是多买了一次模型生成**。

还有一个性质差别：`tools` 的费用随模型读多少页浮动（这次抓了 3 页，早先一次抓 4 页是 ¥0.0250），`api` 则是每次固定 ¥0.005，跟你问什么、结果多长都无关。

所以选择标准很干脆：**不需要成稿就用 `api`**。只有「一条命令直接拿到带引用的答案」这件事本身值钱时（比如调用方不想再跑一遍模型），`tools` 才划算。

### vs. 网页搜索 / 内置 web_search

内置 `web_search` 是 harness 送的，换框架就没了，而且通常只回一句话的短片段。手动/自动爬搜索结果页则永远在和反爬、DOM 变更搏斗。`dsh-search` 是稳定接口 + 固定字段，代价是**排序和召回由 DeepSeek 决定**，你不能指定站点、时间范围或语言——要精确控制就得自己写。

### vs. 其他 AI 服务商的搜索 API

下面是我在 2026-12 前后调研到的公开报价，**各家会调价，以官网为准**：

| 服务 | 计费 | 折算到每千次 |
|---|---|---|
| **DeepSeek Search** | ¥5 / 1000 次成功请求 | **¥5** |
| 火山引擎 | ¥6 / 1000 次 | ¥6 |
| 阿里云 IQS LiteBasic | — | ¥8 |
| 智谱 `search_std` | ¥0.01 / 次 | ¥10 |
| 博查 Bocha | ¥0.036 / 次 | ¥36 |
| 阿里云 IQS 标准版 | — | ¥30–42 |
| Brave Search API | $5 / 1000 次 | ≈ ¥36 |
| Tavily（basic） | $8 / 1000 次 | ≈ ¥58 |

差的是**一个数量级**。另外两个现实因素：海外 API 需要出海链路，且 Bing Search API 已于 2025-08 退役、Google CSE 也在收缩——把检索依赖挂在它们身上有断供风险。

### vs. 免费方案（如 anysearch）

anysearch 这类免费 skill 有两个真优点：**零成本**，以及**能力面更宽**（垂直域搜索、批量并发、URL 正文提取）。如果只是要一串链接，它够用。

但它有个必须知道的毛病：**连续调用会挂住不返回**。同一批 10 个查询连着打，实测结果：

| | anysearch | dsh-search |
|---|---|---|
| 成功 | **7 / 10** | **10 / 10** |
| 平均耗时 | 10.79s（被 3 次超时拉高） | **0.83s** |
| 中位耗时 | 2.62s | 0.79s |
| 最慢 | **30.65s** | 1.51s |

失败的 3 次都停在 **~30.6 秒**，然后 `exit 1` + `API Error: Timeout: The API request timed out.`（失败信息截断）：

```
anysearch  GitHub Actions 缓存 pnpm store 最佳实践   exit 1  30.6s  API Error: Timeout
anysearch  上证指数 今日 收盘                       exit 1  30.7s  API Error: Timeout
```

这不是「快速报错」，而是**先卡满 30 秒再失败**——对 agent 来说最难受的失败形态，因为它把整轮对话直接拖住，还会诱使调用方重试再等 30 秒。

补充一个关键细节，免得把锅全甩给它：把同样的 6 个查询**间隔 3 秒**重打，结果是 **6/6 全部成功**（1.6–3.6s）。所以触发条件是**短时间连续请求**，不是查询本身有问题，也不是 key 没配（`.env` 里配了 key 也一样）。换句话说，它和「一个 agent 在一轮里连着搜五六次」这种用法天然冲突。

质量上还有一层：早先做过一次当日行情对比，anysearch 返回的指数点位**互相矛盾**（上证给不出有效值，创业板出现 -3.54% 和 +3.08% 两个相反数字），成交额完全缺失；同一次 `dsh-search` 返回的数据是自洽的。它的摘要也更短，通常没有 `date` / `site_name`。

所以选择标准是：

- **偶尔搜一次、只要链接** → anysearch 够用，且免费
- **要接进 agent 循环、一轮里多次检索** → 需要重试与超时兜底，否则它会拖垮整轮
- **要能直接喂给模型的高密度摘要 + 时间锚点** → `dsh-search`，¥0.005 一次，边际成本可以忽略，且单次调用 0.8 秒稳定返回

一句话：anysearch 适合当**补充**（垂直域、批量、正文提取），不适合当**唯一检索依赖**。

## 什么时候别用它

- **要读某个具体网页的正文**：CLI 当前只返回检索结果（`need_content` 固定关闭），单个 URL 用 `web_fetch`。原因见下面的[为什么没有 fetch](#为什么没有-fetch)。
- **要精确控制检索条件**：官方 Search API 其实支持查询语法——`site:`、`-site:`、`lang:`、`after:`、`before:`、`"精确短语"`、`-关键词`，直接写进 query 即可（本 CLI 把 query 原样透传）。但它是**语法糖**，不是结构化参数，复杂的过滤条件要自己拼。
- **不能依赖 DeepSeek 服务**：这是单点。要兜底就得同时接第二家搜索 API。

---

## 为什么没有 fetch

DeepSeek 同时开放了两个工具 API，价格完全一样：

| API | 端点 | 计费 |
|---|---|---|
| Search | `POST /v1/tools/search` | ¥5 / 1000 次成功请求 |
| Fetch | `POST /v1/tools/fetch` | ¥5 / 1000 次成功请求 |

本 skill 只封了 Search。三个原因：

**1. 同样的钱，Search 能一次拿多条正文。** Search 支持 `need_content: true`，此时每条结果的 `content` 就是网页正文（实测两条分别是 1263 / 1505 字符）；而 `count` **不影响计费**——官方文档写明「`count` 只控制返回的结果条数，不影响单次请求的价格」。所以 ¥0.005 能带回 `count` 条正文。单开 Fetch 是 ¥0.005 **一页**：读 5 个页面就是 5 次调用。Search 还比分页抓取少受一层 `QPS` 限制（Search 100 QPS，Fetch 25 且另有按目标域名的限制）。

**2. harness 已经有免费的 `web_fetch`。** 本地直连抓取，返回真实 Markdown，不花钱。处理「用户给了你一个 URL」这种场景，它比调用远端 API 更省。

**3. v1 的 `read` 实测过，确实不值。** 早期版本有 `read` 子命令，走的是 tools 模式的 `deepseek_read_url`。实测（给 `https://example.com/`）：网关确实发起 `server_tool_use{action:"read_link"}` 并抓取成功，但正文经 DeepSeek **加密通道**返回，CLI 拿不到原始页面字节，只能拿到**模型读完后复述的文本**。花约 ¥0.026 换一段转述，而不是原文——这是 v2.0.0 删掉 `read`、只保留 `search` 的直接原因。

分工因此是明确的：

- **检索**（一次多条、带摘要与日期）→ `dsh-search`
- **抓某个具体 URL 的正文** → `web_fetch`

> 想把正文也纳入检索结果：需要改两处，不只是打开开关。`search_api()` 里 `need_content` 目前固定 `False`；同时 `SearchHit` 与 `parse_search_api()` 都没有 `content` 字段，响应里的正文会被丢掉。两处都补上才能透传到输出。


---

## 安装

### 1. 克隆仓库

```bash
git clone https://github.com/denvor/dsh-search.git
cd dsh-search
```

不想用 git 的话，下 ZIP 解压后效果一样。

### 2. 从技能目录执行安装脚本

| 平台 | 脚本 |
|---|---|
| Windows | [`skill/dsh-search/install.ps1`](skill/dsh-search/install.ps1) |
| Linux / macOS | [`skill/dsh-search/install.sh`](skill/dsh-search/install.sh) |

脚本必须和 `SKILL.md` 放在同一目录（它会自检），所以要先 `cd` 进去：

```powershell
cd skill\dsh-search
.\install.ps1
```

```bash
cd skill/dsh-search
./install.sh
```

默认装到 `~/.dsh/skills/dsh-search`，在技能目录下建 `.venv`，`Mode: api`。

安装器做的事：复制文件 → 处理 `.env` → 按需创建 venv → 生成 `runtime.conf`（写入真实绝对路径）→ 自检。

> 目标已存在时会自动备份到 `<目标父目录>/.backups/`，并且不会覆盖你原有的 `.env`。

### 3. 填 key

安装器会生成 `.env` 模板（已有则原样保留）。编辑它，至少填 `API_KEY`；`tools` 模式还需要 `BASE_URL`（见[配置](#配置)）：

```bash
${EDITOR:-notepad} ~/.dsh/skills/dsh-search/.env
```

### 常用参数

| PS1 | SH | 说明 | 默认 |
|---|---|---|---|
| `-Python` | `--python` | `venv` \| `system` \| 解释器路径 | `venv` |
| `-Dest` | `--dest` | 安装目标 | `~/.dsh/skills/dsh-search` |
| `-Mode` | `--mode` | `api` \| `tools` | `api` |
| `-SearchApiBaseUrl` | `--search-api-base-url` | Search API base（写到 `/v1/tools`） | 空（按 `BASE_URL` 推导） |
| `-Force` | `--force` | 目标已存在时直接覆盖 | 关闭 |
| `-NoLog` | `--no-log` | 把 `Log` 置为 `false` | 关闭 |
| `-SkipVerify` | `--skip-verify` | 跳过安装后自检 | 关闭 |

---

## 配置

`.env`（与 `runtime.conf` 同目录，已被 `.gitignore` 排除）：

```ini
# api 模式最少只需要这一行
API_KEY=sk-xxxxxxxxxxxxxxxx

# tools 模式需要这个基础地址
BASE_URL=https://your-gateway.example.com/

# 可选：api 模式单独用另一个 key，留空则回落到 API_KEY
# SEARCH_API_KEY=
```

`runtime.conf` 由安装器生成，手改也可以：

```ini
Runtime: python
Command: /home/you/.dsh/skills/dsh-search/.venv/bin/python /home/you/.dsh/skills/dsh-search/scripts/dsh_search_cli.py
Mode: api
SearchApiBaseURL: https://your-gateway.example.com/v1/tools
Log: true
LogDir: logs
LogQuery: true
```

> `Command` 是这台机器上的真实绝对路径。Windows 上解释器是 `<skill>\.venv\Scripts\python.exe`，路径分隔符用 `\`；上面是 Linux / macOS 的形态。

### 经 newapi 转发官方 DeepSeek API

很多人不是直连 `api.deepseek.com`，而是把官方 key 交给 newapi（[QuantumNous/new-api](https://github.com/QuantumNous/new-api)），由它统一分发、限额、记账。这条路能用，但有**两个坑**。

#### ① newapi 版本必须 ≥ `v1.0.0-rc.45`

`/v1/tools/search` 和 `/v1/tools/fetch` 的转发是 **v1.0.0-rc.45**（2026-10-16）才加的，对应 PR [#7867](https://github.com/QuantumNous/new-api/pull/7867)「support V4.1 Flash, the Search and Fetch APIs」。

| 版本 | 与本 skill 相关的变化 |
|---|---|
| `v1.0.0-rc.45` | 首次支持转发 `/v1/tools/search`、`/v1/tools/fetch`（**api 模式的最低要求**） |
| `v1.0.0-rc.49` | 「高级自定义渠道」可选用这两个入口路径 |
| `v1.0.0-rc.52` | 最新（2026-11-27）；另有 DeepSeek 端点元数据上报的修复 |

版本低于 rc.45 时，api 模式会拿到 **404**——不是 key 错，是网关根本没有这个路由。

#### ② base 和 key 必须**全部**填 newapi 的

最容易犯的错是「一半填官方、一半填网关」。四个值要么全官方、要么全 newapi，不能混：

| 位置 | 直连官方 | 经 newapi |
|---|---|---|
| `.env` `BASE_URL` | `https://api.deepseek.com/anthropic` | `https://<你的 newapi>`（**不带 `/v1`**，CLI 自己拼 `/v1/messages`） |
| `.env` `API_KEY` | DeepSeek 官方 key | **newapi 令牌** |
| `.env` `SEARCH_API_KEY`（可选） | 官方 key | **newapi 令牌** |
| `runtime.conf` `SearchApiBaseURL` | `https://api.deepseek.com/v1/tools` | `https://<你的 newapi>/v1/tools`（写到 `/v1/tools` 为止） |

DeepSeek 官方 key 只出现在 **newapi 后台的渠道配置**里，不写进本 skill 的任何文件。

> 位置提示：`BASE_URL` / `API_KEY` 在 `.env` 里，`runtime.conf` 只管 `Mode` 和 `SearchApiBaseURL`。这两份文件都在 skill 目录下。

#### 常见现象对照

| 现象 | 多半是 |
|---|---|
| api 模式 404 | newapi 版本 < `v1.0.0-rc.45`，或渠道没开 Search |
| api 模式 401 | `API_KEY` / `SEARCH_API_KEY` 填了官方 key 而不是 newapi 令牌 |
| tools 模式 400，或响应里没有被识别的 `deepseek_web_search` 结果 | 渠道模型不支持服务端搜索工具，或 newapi 没把 `tools` 透传下去 |
| tools 模式 404（打到 `/v1/v1/messages`） | `BASE_URL` 写成了 `https://<newapi>/v1` —— 多了 `/v1` |

---

## 用法

```powershell
# 从 runtime.conf 里取出命令行
$cmd = ((Get-Content .\runtime.conf -Encoding utf8) | Where-Object { $_ -match '^Command:' }) -replace '^Command:\s*', ''
Invoke-Expression "$cmd search 'DeepSeek 最新模型' --pretty"
```

```bash
CMD=$(grep -E '^Command:' runtime.conf | sed 's/^Command: *//')
eval "$CMD search 'DeepSeek 最新模型' --pretty"
```

| 参数 | 说明 |
|---|---|
| `--pretty` | 人读格式；缺省输出 JSON |
| `--count N` | 结果条数，1–50（仅 `api` 模式） |
| `--model` / `--max-tokens` / `--lean` / `--base-url` | 仅 `tools` 模式 |
| `--timeout` | 请求超时 |
| `--env PATH` | 指定 `.env` 路径 |
| `--api-key-stdin` | 从 stdin 读 key，避免出现在进程列表里 |

属于另一种模式的参数会直接报错退出（退出码 `2`），不会静默忽略。

---

## 日志

写到 `<skill>/logs/YYYY-MM-DD.log`，一天一个文件。`Log: false` 整体关闭；`LogQuery: false` 只记元信息、不记查询正文。

---

## 目录

```
skill/dsh-search/
  SKILL.md                 技能定义（DSH 靠它判断何时触发）
  README.md                完整文档
  install.ps1              Windows 安装器（带 UTF-8 BOM，PS 5.1 必需）
  install.sh               Linux / macOS 安装器
  runtime.conf             运行配置（安装时生成）
  scripts/
    dsh_search_cli.py       CLI 本体
    test_dsh_search_cli.py  112 项单元测试
```

---

## 文档

两种模式怎么选、输出格式、退出码、费用口径、开发与测试，见 [`skill/dsh-search/README.md`](skill/dsh-search/README.md)。

## 测试

```powershell
python -m unittest discover -s skill/dsh-search/scripts -p "test_dsh_search_cli.py"
```

---

## 说明

- 检索本身由 DeepSeek 的 Search API / 服务端搜索工具完成。本仓库不含检索实现，只负责调用与格式化。
- `tools` 模式的费用按 DeepSeek peak 价常量估算（可在 `dsh_search_cli.py` 顶部改），是参考值，不是账单承诺。
- 报价数据是调研快照，会变；承诺以 DeepSeek 官方页面为准。
