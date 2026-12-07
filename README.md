# newsearch

给 [DSH](https://github.com/deepseek-ai)（DeepSeek Harness）用的网页检索 skill：通过 DeepSeek 的检索能力查实时信息，**两种模式**在配置文件里切换。

| 模式 | 做什么 | 依赖 | 输出 | 速度 |
|---|---|---|---|---|
| `api`（缺省） | 直接调 DeepSeek **Search API** | 只需要一个 API key | 原始检索结果 JSON | ~0.7s |
| `tools` | 经 `/v1/messages` 的**服务端搜索工具** | 需要支持该工具的模型 | 模型写好的答案 + 引用 | ~8s |

`api` 模式**不经过任何模型**，所以任何 LLM、任何 harness 都能用——它只负责把网页检索结果取回来，答案由调用方的模型自己写。

- 版本 `2.0.0`，Python 3.10+，**零第三方依赖**（只用标准库）
- 只做搜索，不做正文抓取
- 111 项单元测试

---

## 安装

| 平台 | 脚本 |
|---|---|
| Windows | [`skill/newsearch/install.ps1`](skill/newsearch/install.ps1) |
| Linux / macOS | [`skill/newsearch/install.sh`](skill/newsearch/install.sh) |

脚本必须和 `SKILL.md` 放在同一目录（它会自检），所以从 `skill/newsearch/` 里执行：

```powershell
cd skill\newsearch
.\install.ps1
```

```bash
cd skill/newsearch
./install.sh
```

默认装到 `~/.dsh/skills/newsearch`，在技能目录下建 `.venv`，`Mode: api`。

安装器做的事：复制文件 → 处理 `.env` → 按需创建 venv → 生成 `runtime.conf`（写入真实绝对路径）→ 自检。

> 目标已存在时会自动备份到 `<目标父目录>/.backups/`，并且不会覆盖你原有的 `.env`。

### 常用参数

| PS1 | SH | 说明 | 默认 |
|---|---|---|---|
| `-Python` | `--python` | `venv` \| `system` \| 解释器路径 | `venv` |
| `-Dest` | `--dest` | 安装目标 | `~/.dsh/skills/newsearch` |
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
Command: /home/you/.dsh/skills/newsearch/.venv/bin/python /home/you/.dsh/skills/newsearch/scripts/newsearch_cli.py
Mode: api
SearchApiBaseURL: https://your-gateway.example.com/v1/tools
Log: true
LogDir: logs
LogQuery: true
```

> `Command` 是这台机器上的真实绝对路径。Windows 上解释器是 `<skill>\.venv\Scripts\python.exe`，路径分隔符用 `\`；上面是 Linux / macOS 的形态。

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
skill/newsearch/
  SKILL.md                 技能定义（DSH 靠它判断何时触发）
  README.md                完整文档
  install.ps1              Windows 安装器（带 UTF-8 BOM，PS 5.1 必需）
  install.sh               Linux / macOS 安装器
  runtime.conf             运行配置（安装时生成）
  scripts/
    newsearch_cli.py       CLI 本体
    test_newsearch_cli.py  111 项单元测试
```

---

## 文档

两种模式怎么选、输出格式、退出码、费用口径、开发与测试，见 [`skill/newsearch/README.md`](skill/newsearch/README.md)。

## 测试

```powershell
python -m unittest discover -s skill/newsearch/scripts -p "test_newsearch_cli.py"
```

---

## 说明

- 检索本身由 DeepSeek 的 Search API / 服务端搜索工具完成。本仓库不含检索实现，只负责调用与格式化。
- `tools` 模式的费用按 DeepSeek peak 价常量估算（可在 `newsearch_cli.py` 顶部改），是参考值，不是账单承诺。
