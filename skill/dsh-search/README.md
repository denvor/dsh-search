# dsh-search

通过 DeepSeek 检索网页，**两种工作模式**，在配置文件里切换：

| 模式 | 做什么 | 依赖 | 输出 | 速度 |
|---|---|---|---|---|
| `api`（缺省） | 直接调 DeepSeek **Search API** | 只需要一个 API key | 原始检索结果 | ~0.7s |
| `tools` | 经 `/v1/messages` 的**服务端搜索工具** | 需要支持该工具的模型 | 模型写好的答案 + 引用 | ~8s |

`api` 模式**不经过任何模型**，所以任何 LLM、任何 harness 都能用——它只负责把网页检索结果取回来，答案由调用方的模型自己写。

- 版本：`2.0.0`
- Python 3.10+，**零第三方依赖**（仅标准库）
- 只支持 `search`，没有读链命令

---

## 目录

- [两种模式怎么选](#两种模式怎么选)
- [快速开始](#快速开始)
- [命令行用法](#命令行用法)
- [配置文件](#配置文件)
- [输出格式](#输出格式)
- [运行日志](#运行日志)
- [退出码](#退出码)
- [终端编码](#终端编码)
- [安装](#安装)
- [费用](#费用)
- [部署（开发场景）](#部署开发场景)
- [开发与测试](#开发与测试)
- [注意事项](#注意事项)

---

## 两种模式怎么选

**用 `api`**：

- 你已经有别的模型在跑，只需要一个「取回网页检索结果」的工具
- 想省钱、想快——不产生模型 token 费用
- 模型不支持 DeepSeek 的 `deepseek_web_search` 服务端工具

**用 `tools`**：

- 你希望一条命令直接拿到写好的答案 + 引用
- 你的模型支持 Anthropic Messages 格式的服务端搜索工具
- 愿意为「省一步」付模型 token 费用

一句话：`api` 是检索原语，`tools` 是检索+写作的成品。

**代价差多少**（同一查询「DeepSeek 最近开源了什么」实测）：

| | `api` | `tools` |
|---|---|---|
| 单次费用 | ¥0.005 | ¥0.0263 |
| 耗时 | 0.5s | 9.0s |
| 费用构成 | Search API 按次，固定 | 输入 8439 + 缓存读 5376 + 输出 1150 tokens |

约 **5 倍费用、18 倍延迟**。注意这笔钱不是搜索费——自 2026-11-18 起服务端搜索工具调用本身不再单独计费，`tools` 的 ¥0.0263 基本全是模型 token。`tools` 的账单随模型读多少页浮动（另一次抓 4 页是 ¥0.0250），`api` 则每次固定，与查询无关。

---

## 快速开始

### 1. 准备 `.env`

```ini
# api 模式最少只需要这一行
API_KEY=sk-xxxxxxxxxxxxxxxx

# tools 模式需要这个基础地址
BASE_URL=https://your-gateway.example.com/

# 可选：api 模式单独用另一个 key，留空则回落到 API_KEY
# SEARCH_API_KEY=

# 可选：tools 模式的模型
# MODEL=deepseek-v4-flash
```

### 2. 跑一次

```powershell
$py  = "$env:USERPROFILE\.dsh\skills\dsh-search\.venv\Scripts\python.exe"
$cli = "$env:USERPROFILE\.dsh\skills\dsh-search\scripts\dsh_search_cli.py"

& $py $cli search "今天的A股行情" --count 5 --pretty
```

---

## 命令行用法

```text
dsh-search search <QUERY> [选项]
dsh-search --version
```

### 选项

| 选项 | 适用模式 | 说明 | 默认 |
|---|---|---|---|
| `--count <N>` | **api** | 结果条数 1-50 | `10` |
| `--model <名>` | tools | 覆盖模型名 | `deepseek-v4-flash` |
| `--max-tokens <N>` | tools | 输出 token 上限 | `4096` |
| `--lean` | tools | 精简模式，上限降到 800 并追加「不超过 300 字」 | 关闭 |
| `--timeout <秒>` | 两者 | 网络超时，须为正数 | `60` |
| `--pretty` | 两者 | 可读输出（否则 JSON） | 关闭 |
| `--env <路径>` | 两者 | 指定 `.env`，须存在且为普通文件 | 自动查找 |
| `--base-url <URL>` | tools | 覆盖 `BASE_URL` | — |
| `--api-key-stdin` | 两者 | 从 stdin 读 key | 关闭 |

> **模式不匹配的选项会被明确拒绝**（退出码 2），不静默忽略。在 `api` 模式下传 `--model`、`--max-tokens`、`--lean`、`--base-url` 都会报错；在 `tools` 模式下传 `--count` 也会报错。

> **不提供 `--api-key`**：命令行参数会出现在进程列表里。用 `.env`，临时场景用 `--api-key-stdin`。

### 示例

```powershell
# api 模式：取回 5 条结果，可读输出
& $py $cli search "Rust 1.90 有什么新特性" --count 5 --pretty

# api 模式：JSON 输出，供程序解析
& $py $cli search "Rust 1.90 有什么新特性" --count 3

# tools 模式：一步拿到写好的答案
& $py $cli search "Rust 1.90 有什么新特性" --pretty

# 从 stdin 传 key
"sk-xxxx" | & $py $cli search "查询" --api-key-stdin
```

---

## 配置文件

### `.env`：凭据

| 键 | 用于 | 必填 |
|---|---|---|
| `API_KEY` | tools 模式的 key；api 模式的回落 key | tools 模式必填 |
| `BASE_URL` | tools 模式的网关地址；api 模式下用于**推导** Search 端点 | tools 模式必填 |
| `SEARCH_API_KEY` | api 模式的 key，留空回落 `API_KEY` | 否 |
| `MODEL` | tools 模式的模型 | 否 |

兼容旧拼写 `BASEURL` / `APIKEY`（同一文件内规范拼写优先）。

**查找顺序**（后者覆盖前者）：

1. `--env` 指定的文件
2. 环境变量
3. skill 目录下的 `.env`
4. 当前工作目录下的 `.env`

### `runtime.conf`：运行时

```
Runtime: python
Command: /home/you/.dsh/skills/dsh-search/.venv/bin/python /home/you/.dsh/skills/dsh-search/scripts/dsh_search_cli.py
Mode: api
SearchApiBaseURL: https://your-gateway.example.com/v1/tools
Log: true
LogDir: logs
LogQuery: true
```

| 键 | 说明 | 默认 |
|---|---|---|
| `Mode` | `api` 或 `tools` | **`api`** |
| `SearchApiBaseURL` | Search API 的 base，插件自己拼 `/search` | 按 `BASE_URL` 的 origin 推导，再缺省用官方 `https://api.deepseek.com/v1/tools` |
| `Command` | 解释器 + CLI 脚本的完整命令行 | — |
| `Log` / `LogDir` / `LogQuery` | 见[运行日志](#运行日志) | `true` / `logs` / `true` |

两个要点：

- `Command` 是这台机器上的真实绝对路径。上面给的是 Linux / macOS 形态；Windows 上解释器是 `<skill>\.venv\Scripts\python.exe`，分隔符用 `\`
- `SearchApiBaseURL` **不要**带 `/search` 后缀，写到 `/v1/tools` 为止
- `Mode` 写错（如 `Mode: banana`）会以**退出码 2** 报配置错误，不会静默回退

**`SearchApiBaseURL` 的推导规则**：留空时取 `BASE_URL` 的 scheme+host（丢弃路径）再拼 `/v1/tools`。例如 `https://gw.example.com/anthropic` → `https://gw.example.com/v1/tools`。所以只要 `BASE_URL` 指向正确的主机，api 模式无需额外配置。

### 经 newapi 转发官方 DeepSeek API

用 [newapi](https://github.com/QuantumNous/new-api) 把官方 key 统一收口是常见做法，但有两个前提：

**① newapi ≥ `v1.0.0-rc.45`**（2026-10-16）。`/v1/tools/search`、`/v1/tools/fetch` 的转发是这个版本才加的（PR #7867）。版本更早时 api 模式会拿到 **404**——不是 key 的问题，是网关没有这条路由。「高级自定义渠道」想用这两个入口路径则需要 `v1.0.0-rc.49` 起；当前最新是 `v1.0.0-rc.52`。

**② base 与 key 必须全部填 newapi 的**，不能一半官方一半网关：

| 位置 | 直连官方 | 经 newapi |
|---|---|---|
| `.env` `BASE_URL` | `https://api.deepseek.com/anthropic` | `https://<你的 newapi>`（不带 `/v1`） |
| `.env` `API_KEY` | DeepSeek 官方 key | newapi 令牌 |
| `.env` `SEARCH_API_KEY`（可选） | 官方 key | newapi 令牌 |
| `runtime.conf` `SearchApiBaseURL` | `https://api.deepseek.com/v1/tools` | `https://<你的 newapi>/v1/tools` |

官方 key 只放在 newapi 后台的渠道配置里，不进 skill 的任何文件。

---

## 输出格式

两种模式输出形状不同，用 `mode` 字段区分。

### api 模式

```json
{
  "mode": "api",
  "query": "DeepSeek V4.1-Flash-1017 有什么更新",
  "count": 3,
  "results": [
    {
      "title": "DeepSeek新模型：更聪明，还更省钱",
      "url": "https://finance.sina.cn/...",
      "snippet": "短摘录，适合展示",
      "summary": "较长摘要",
      "date": "2026-10-16T16:00:00+00:00",
      "site_name": "新浪财经"
    }
  ]
}
```

`--pretty`：

```
检索：DeepSeek V4.1-Flash-1017 有什么更新
共 3 条结果

1. DeepSeek新模型：更聪明，还更省钱
   https://finance.sina.cn/...
   日期：2026-10-16T16:00:00+00:00
   据DeepSeek官方API文档及更新日志，...
```

### tools 模式

```json
{
  "answer": "模型写好的答案正文",
  "citations": [{"title": "来源标题", "url": "https://..."}],
  "usage": {"input_tokens": 1042, "output_tokens": 197},
  "cost": {"total": 0.0037, "input": 0.0021, "cache_read": 0.0, "cache_creation": 0.0, "output": 0.0016},
  "model": "deepseek-v4-flash"
}
```

`--pretty` 末尾会多一行用量与费用。

---

## 运行日志

`runtime.conf` 控制：

- `Log`：是否记录，缺省 `true`；接受 `true/1/yes/on` 与 `false/0/no/off`
- `LogDir`：日志目录，缺省为 skill 目录下的 `logs`；相对路径按 skill 目录解析
- `LogQuery`：是否记录查询正文，缺省 `true`；设为 `false` 时整段「查询=」不出现

文件按日期分：`<LogDir>/YYYY-MM-DD.log`，追加写入。

两种模式共用字段：时间、结果、退出码、**模式**、耗时、查询正文。

| 模式 | 额外字段 |
|---|---|
| `api` | 结果条数 |
| `tools` | 模型、输入/缓存读/输出 token、搜索与抓页次数、引用数、费用、是否精简 |

示例：

```
2026-11-29 10:22:41 search 成功 退出码=0 模式=api 结果数=3 耗时=0.7s 查询=DeepSeek V4.1-Flash-1017 有什么更新
2026-11-29 10:25:09 search 成功 退出码=0 模式=tools 模型=deepseek-v4-flash 输入=1042 缓存读=0 输出=197 搜索=0 抓页=0 引用=0 费用=0.0037元 耗时=2.3s 精简=否 查询=什么是量子纠缠
```

查询正文处理：折叠多余空白、换行转义为 `\n`、超过 **200 字**截断并加 `...`。

**隐私边界**：

- ❌ 不记录答案正文
- ❌ 不记录引用 URL 和标题（只记条数）
- ❌ **绝不写入 API key**（写日志前做密钥替换）

日志写入失败只会静默跳过，不影响正常输出。`logs/` 已在 `.gitignore` 中。

> 日志是 UTF-8。PowerShell 5.1 的 `Get-Content` 直接读会乱码，加 `-Encoding utf8`，或用 PowerShell 7。

---

## 退出码

| 码 | 含义 | 常见原因 |
|---|---|---|
| `0` | 成功 | — |
| `2` | 参数或配置错误 | 缺 key、空查询、`Mode` 非法、模式不匹配的选项、`--count` 越界、`--env` 不可用、`--timeout` 非正数 |
| `3` | 网关/网络错误，或 tools 模式响应无有效文本 | 非 2xx、超时、响应结构异常 |

---

## 终端编码

Windows 控制台常为 GBK（代码页 936）。CLI 已做兼容：遇到底层输出流编码不了的字符（如 emoji）时**降级为 `?` 而不是崩溃**。

这只保证「**不崩溃**」，不保证「**显示正确**」——GBK 控制台本身就表示不了部分中文和 emoji。要正常看到中文，任选其一：

- 用 **PowerShell 7**（`pwsh`），默认 UTF-8
- 先执行 `chcp 65001`
- 设置 `PYTHONIOENCODING=utf-8`

---

## 安装

从仓库克隆后，安装脚本在 `skill/dsh-search/` 下，必须先 `cd` 进去（脚本会自检同目录有没有 `SKILL.md`）：

```bash
git clone https://github.com/denvor/dsh-search.git
cd dsh-search/skill/dsh-search
```

| 平台 | 脚本 |
|---|---|
| Windows | `install.ps1` |
| Linux / macOS | `install.sh` |

脚本会：复制文件 → 处理 `.env` → 按需创建 venv → 生成 `runtime.conf`（写入真实绝对路径）→ 自检。

### 默认安装

```powershell
.\install.ps1
```

```bash
./install.sh
```

默认：装到 `~/.dsh/skills/dsh-search`，在技能目录下建 `.venv`，`Mode: api`。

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

### 安全行为

- **目标已存在 → 自动备份**到 `<目标父目录>/.backups/<目标名>.bak-<时间戳>`，只有 `-Force` / `--force` 才跳过
  - 备份**刻意不放在技能根目录**：DSH 会把技能根下任何含 `SKILL.md` 的子目录当成候选技能，`dsh-search.bak-xxx` 这种兄弟目录会和正式版撞名（同名去重后旧副本被丢弃，但它仍会被扫描，而且一旦正式版缺失就会顶上来）
- **已有 `.env` → 保留不动**（即使目录被重建，也会先暂存再放回）
- **没有 `.env` → 生成模板**并提示填写
- **失败返回退出码 1**

> **`install.ps1` 带 UTF-8 BOM**。这不是可有可无的细节——PowerShell 5.1 读取无 BOM 脚本时按系统 ANSI 解码，中文会变成语法错误，一运行就崩。

### 安装后验证

```powershell
$dest = "$env:USERPROFILE\.dsh\skills\dsh-search"
$cmd = ((Get-Content "$dest\runtime.conf" -Encoding utf8) | Where-Object { $_ -match '^Command:' }) -replace '^Command:\s*', ''
Invoke-Expression "$cmd --version"
```

---

## 费用

### api 模式

不产生模型 token 费用。Search API 本身按调用次数计费，本工具**不计入** `cost` 字段。

### tools 模式

按 DeepSeek peak 价估算，`--pretty` 末尾输出，JSON 的 `cost` 为分项。价格常量在 `dsh_search_cli.py` 顶部（元 / 百万 token），可直接改：

```python
PRICE_INPUT = 2.0        # 输入
PRICE_CACHE_READ = 0.04  # 缓存读
PRICE_OUTPUT = 8.0       # 输出
```

口径：`input_tokens` 不含缓存读；缓存写入按 input 价计；不做跨调用累计，不区分 off-peak。

---

## 部署（开发场景）

仓库内 `skill/dsh-search/` 是**唯一真源**，用户级目录是部署副本。

```powershell
Copy-Item .\skill\dsh-search\* `
          "$env:USERPROFILE\.dsh\skills\dsh-search\" -Recurse -Force
```

部署后校验：

```powershell
(Get-FileHash .\skill\dsh-search\scripts\dsh_search_cli.py).Hash -eq `
(Get-FileHash "$env:USERPROFILE\.dsh\skills\dsh-search\scripts\dsh_search_cli.py").Hash
```

> **改了源码务必重新部署**。曾出现测试全绿但实际运行的是旧副本的情况。

---

## 开发与测试

零第三方依赖，`unittest` 直接跑：

```powershell
python -m unittest discover `
    -s "skill\dsh-search\scripts" `
    -p "test_dsh_search_cli.py"
```

**判断依据看 stderr 里的 `Ran N tests` / `OK` 行**，不要只看 PowerShell 退出码——部分测试会故意触发 argparse 报错，stderr 有输出会让 `$LASTEXITCODE` 看起来是 1。

当前 112 项测试：

| 测试类 | 关注点 |
|---|---|
| `ConfigTest` | `.env` 解析、查找优先级、拼写兼容 |
| `RequestParseTest` | 请求构造、响应解析、引用去重 |
| `CliTest` | tools 模式的参数校验与输出 |
| `CostTest` | 费用计算与格式化 |
| `RuntimeConfTest` | `runtime.conf` 存在性与路径可用性 |
| `LogTest` | 日志目录、分文件、密钥脱敏、写入容错 |
| `QueryLogTest` | 查询正文的转义与截断 |
| `ConsoleEncodingTest` | GBK 输出流下不崩溃 |
| `LogQuerySwitchTest` | `LogQuery` 开关行为 |
| `RuntimeModeTest` | `Mode` / `SearchApiBaseURL` 解析 |
| `DeriveBaseTest` | 从 `BASE_URL` 推导 Search 端点 |
| `ApiCredentialTest` | `SEARCH_API_KEY` 优先级与回落 |
| `ApiSearchTest` | Search API 请求与结果解析 |
| `ApiFormatTest` | api 模式输出格式 |
| `ApiCliTest` | api 模式的参数拒绝与输出 |

---

## 注意事项

- **api 模式不总结**：它只取回结果，答案由调用方模型自己写。
- **tools 模式拿不到原始 HTML**：网页正文经 DeepSeek 加密通道返回，只能得到模型消化后的文本。
- **tools 模式有日期锚点**：`search` 会自动注入「今天是 YYYY-MM-DD。」，避免「今天/最近」类问题错锚。
- **两种模式互不影响**：切换 `Mode` 不需要改代码，也不用重新部署，下次调用即生效。
- **只封了 Search，没封 Fetch**：DeepSeek 的 `/v1/tools/fetch` 与 `/v1/tools/search` 同价（¥5/1000 次成功请求）。不封它的理由：① Search 开 `need_content: true` 时每条结果都带正文，而 `count` 不影响计费，一次调用能拿多条正文，比一页一次调用划算；② harness 自带的 `web_fetch` 免费且返回真实 Markdown；③ v1 的 `read`（tools 模式的 `deepseek_read_url`）实测只能拿到模型转述、拿不到原始正文，按 token 计费约 ¥0.026/次。检索归本 skill，抓单页归 `web_fetch`。

---

## 许可与状态

内部工具，个人使用。当前版本 `2.0.0`。
