---
name: dsh-search
description: 通过 DeepSeek 检索网页，支持两种模式：api 模式直接调用 DeepSeek Search API 只返回检索结果（不依赖任何模型，任何 LLM 都能用，缺省）；tools 模式经 /v1/messages 的服务端搜索工具由模型检索并作答。需要查实时信息、核实事实时使用。
version: 2.0.0
---

# dsh-search

`search` 联网检索，支持两种模式，在 `runtime.conf` 的 `Mode` 里选：

| 模式 | 做什么 | 依赖 | 输出 |
|---|---|---|---|
| `api`（缺省） | 直接调 DeepSeek Search API | 只需要 API key | 原始检索结果 |
| `tools` | 经 `/v1/messages` 的服务端搜索工具 | 需要支持该工具的模型 | 模型写好的答案 + 引用 |

`api` 模式不经过任何模型，所以**任何 LLM 都能用**：它只负责把网页检索结果取回来。

只支持 `search`，没有读链命令。

## 何时触发

- 需要实时信息、新闻、资料检索。
- 核实某个事实或数据。

## 调用

解释器与命令行写在 skill 目录的 `runtime.conf` 里，直接读它，不要自己探测 `python`/`python3`：

```
Runtime: python
Command: /home/you/.dsh/skills/dsh-search/.venv/bin/python /home/you/.dsh/skills/dsh-search/scripts/dsh_search_cli.py
Mode: api
SearchApiBaseURL: https://your-gateway.example.com/v1/tools
Log: true
LogDir: logs
LogQuery: true
```

安装 skill 时须把 `Command` 写成这台机器上**真实存在**的解释器路径和 `dsh_search_cli.py` 的绝对路径。读取方式：

```powershell
$conf = Get-Content "$env:USERPROFILE\.dsh\skills\dsh-search\runtime.conf"
$cmd  = ($conf | Where-Object { $_ -match '^\s*Command\s*:' }) -replace '^\s*Command\s*:\s*', ''
```

拿到 `$cmd` 后，把参数直接接在后面即可：

```powershell
# 检索（默认输出 JSON）
Invoke-Expression "$cmd search '查询内容'"

# 可读输出
Invoke-Expression "$cmd search '查询内容' --pretty"

# 指定结果条数（仅 api 模式）
Invoke-Expression "$cmd search '查询内容' --count 5"
```

若 `runtime.conf` 缺失或其中的解释器不存在，先修 `runtime.conf`，不要回退到 `python`/`python3`（Windows 上 `python3` 常指向应用商店占位别名，会直接失败）。

## 选项

- `--count <N>`：结果条数 1-50（默认 10，**仅 api 模式**）
- `--model <名>`：覆盖模型（**仅 tools 模式**）
- `--max-tokens <N>`：输出上限（**仅 tools 模式**，默认 4096）
- `--lean`：精简模式（**仅 tools 模式**）
- `--timeout <秒>`：超时（默认 60，须为正数）
- `--pretty`：可读输出（默认输出 JSON）
- `--env <路径>`：指定 `.env`（路径必须存在且为文件，否则退出码 2）
- `--base-url`：覆盖 `BASE_URL`（**仅 tools 模式**）
- `--api-key-stdin`：从 stdin 读取 API key（避免 key 出现在进程列表中）
- `--version`：打印版本

> 模式不匹配的选项会被**明确拒绝**（退出码 2），不会静默忽略。例如 api 模式下传 `--model` 会报错。

> 不提供 `--api-key` 参数：命令行参数会暴露在进程列表里。优先使用 `.env`，临时场景用 `--api-key-stdin`。

## 配置

### `.env`：凭据

| 键 | 用于 | 必填 |
|---|---|---|
| `API_KEY` | tools 模式 / api 模式的回落 key | tools 模式必填 |
| `BASE_URL` | tools 模式的网关地址；api 模式下用于推导 Search 端点 | tools 模式必填 |
| `SEARCH_API_KEY` | api 模式的 key，留空回落 `API_KEY` | 否 |
| `MODEL` | tools 模式的模型 | 否 |

兼容拼写 `BASEURL`/`APIKEY`（同文件内规范拼写优先）。查找顺序：`--env` > 环境变量 > skill 目录 `.env` > 当前目录 `.env`。

### `runtime.conf`：运行时

| 键 | 说明 | 默认 |
|---|---|---|
| `Mode` | `api` 或 `tools` | `api` |
| `SearchApiBaseURL` | Search API 的 base，插件自己拼 `/search` | 按 `BASE_URL` 的 origin 推导，再缺省用官方端点 |
| `Log` / `LogDir` / `LogQuery` | 见下节 | 见下节 |

`SearchApiBaseURL` **不要**带 `/search` 后缀，写到 `/v1/tools` 为止。

Mode 写错（如 `Mode: banana`）会以退出码 2 报配置错误，不会静默回退。

### 经 newapi 转发时

若凭据来自 newapi 网关（而非直连 `api.deepseek.com`），两个前提：

1. **newapi ≥ `v1.0.0-rc.45`**。`/v1/tools/search` 的转发是该版本才有的（PR #7867）；更早的版本 api 模式会返回 404。高级自定义渠道要用这两个入口路径需 `v1.0.0-rc.49` 起。
2. **base 与 key 全部用 newapi 的，不能混填**：`BASE_URL=https://<你的 newapi>`（不带 `/v1`）、`API_KEY` 与 `SEARCH_API_KEY` 填 newapi 令牌、`SearchApiBaseURL=https://<你的 newapi>/v1/tools`。DeepSeek 官方 key 只放在 newapi 后台的渠道里。

注意 `BASE_URL` / `API_KEY` 在 `.env` 里，`runtime.conf` 只管 `Mode` 与 `SearchApiBaseURL`。

## 输出

### api 模式（JSON）

```json
{
  "mode": "api",
  "query": "查询内容",
  "count": 3,
  "results": [
    {
      "title": "标题",
      "url": "https://...",
      "snippet": "短摘录",
      "summary": "较长摘要",
      "date": "2026-10-17T16:00:00+00:00",
      "site_name": "站点名"
    }
  ]
}
```

`--pretty` 输出编号列表：标题、URL、日期、短摘录。

### tools 模式（JSON）

```json
{
  "answer": "模型写好的答案",
  "citations": [{"title": "标题", "url": "https://..."}],
  "usage": {"input_tokens": 0, "output_tokens": 0},
  "cost": {"total": 0.0, "input": 0.0, "cache_read": 0.0, "cache_creation": 0.0, "output": 0.0},
  "model": "deepseek-v4-flash"
}
```

两种模式输出形状不同，用 `mode` 字段区分。

## 运行日志

`runtime.conf` 控制：

- `Log`：是否记录，缺省 `true`；接受 `true/1/yes/on` 与 `false/0/no/off`
- `LogDir`：日志目录，缺省为该 skill 目录下的 `logs`；相对路径按 skill 目录解析
- `LogQuery`：是否记录查询正文，缺省 `true`；设为 `false` 时整段「查询=」不出现

文件名按日期分：`<LogDir>/YYYY-MM-DD.log`，追加写入。

每行一条，记录：时间、结果、退出码、**模式**、耗时、查询正文；tools 模式另有模型、token 用量、搜索/抓页次数、引用数、费用；api 模式另有结果条数。

查询正文处理：折叠多余空白、换行转义为 `\n`、超过 200 字截断并加 `...`。

**不记录答案正文**，也**绝不写入 API key**（写日志前会对文本做密钥替换）。日志写入失败不影响主流程。

## 退出码

- `0` 成功
- `2` 参数或配置错误（缺 key、空查询、`Mode` 非法、模式不匹配的选项、`--env` 不可用、数值非法）
- `3` 网关/网络错误，或 tools 模式响应没有有效文本

## 终端编码

Windows 控制台常为 GBK（代码页 936）。CLI 已做兼容：遇到底层输出流编码不了的字符（如 emoji）时降级为 `?` 而不是崩溃。

这只保证「不崩溃」，不保证「显示正确」。要正常看到中文，用 PowerShell 7（`pwsh`）或先执行 `chcp 65001`。

## 费用估算（tools 模式）

tools 模式按 DeepSeek peak 价估算单次费用，`--pretty` 末尾输出一行，JSON 的 `cost` 字段为分项明细。

价格常量位于 `dsh_search_cli.py` 顶部（元 / 百万 token），可直接修改：

```python
PRICE_INPUT = 2.0        # 输入
PRICE_CACHE_READ = 0.04  # 缓存读
PRICE_OUTPUT = 8.0       # 输出
```

api 模式不产生模型 token 费用；Search API 本身按调用次数计费，本工具不计入 `cost`。

## 注意

- api 模式只取回检索结果，**不会**帮你总结；答案由调用方模型自己写。
- tools 模式的网页正文经 DeepSeek 加密通道返回，只能拿到模型消化后的文本，拿不到原始 HTML。
- tools 模式的 `search` 会自动在消息前注入当前日期，使「今天/最近」类问题有正确锚点。

## 源码与部署

唯一真源是仓库内 `skill/dsh-search/`；用户级目录是部署副本。修改后重新部署：

```powershell
Copy-Item .\skill\dsh-search\* "$env:USERPROFILE\.dsh\skills\dsh-search\" -Recurse -Force
```

或直接跑仓库里的 `install.ps1` / `install.sh` 重新安装。
