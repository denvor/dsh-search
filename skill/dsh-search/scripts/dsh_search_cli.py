"""dsh-search CLI —— 通过 DeepSeek 检索网页。

api 模式直接调 Search API，只回检索结果；tools 模式经 /v1/messages 的
服务端搜索工具，由模型检索并作答。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

DEFAULT_MODEL = "deepseek-v4-flash"
__version__ = "2.0.0"

# 两种工作模式：
#   api   —— 直接调 DeepSeek Search API，只返回检索结果，不经过任何模型（缺省）
#   tools —— 通过 /v1/messages 的服务端工具，由模型检索并作答
MODE_API = "api"
MODE_TOOLS = "tools"
MODES = (MODE_API, MODE_TOOLS)
DEFAULT_MODE = MODE_API

# SearchApiBaseURL 未配置时的兜底端点
DEFAULT_SEARCH_API_BASE = "https://api.deepseek.com/v1/tools"
# 每次检索的条数（Search API 允许 1..50）
DEFAULT_COUNT = 10
COUNT_MAX = 50

DEFAULT_MAX_TOKENS = 4096
# 精简模式的输出上限：输出是单价最高的部分
LEAN_MAX_TOKENS = 800

# 价格：元 / 百万 token（DeepSeek peak 价）
PRICE_INPUT = 2.0
PRICE_CACHE_READ = 0.04
PRICE_OUTPUT = 8.0
_PRICE_DIVISOR = 1_000_000

_ENV_KEY_ALIASES = {"BASEURL": "BASE_URL", "APIKEY": "API_KEY"}


class MissingConfigError(Exception):
    """缺少必要配置（BASE_URL / API_KEY）。"""


@dataclass
class Config:
    base_url: str
    api_key: str
    model: str


@dataclass
class RuntimeSettings:
    """runtime.conf 里的模式相关配置。"""

    mode: str
    search_api_base_url: str | None


@dataclass
class SearchHit:
    """Search API 返回的单条结果。"""

    title: str
    url: str
    snippet: str
    summary: str
    date: str | None
    site_name: str | None


def parse_env_file(path: str) -> dict[str, str]:
    """解析 .env：忽略空行与 # 注释，按首个 `=` 拆分，去除值首尾成对引号。"""
    values: dict[str, str] = {}
    try:
        fh = open(path, encoding="utf-8-sig")
    except OSError as exc:
        raise MissingConfigError(f"无法读取配置文件 {path}：{exc}") from None
    with fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, raw = line.partition("=")
            key = key.strip()
            val = raw.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                values[key] = val
    return values


def _canonical(values: dict[str, str]) -> dict[str, str]:
    """归一化键名（BASEURL→BASE_URL、APIKEY→API_KEY）；同文件内规范拼写优先。"""
    out: dict[str, str] = {k: v for k, v in values.items() if k not in _ENV_KEY_ALIASES}
    for alias, canon in _ENV_KEY_ALIASES.items():
        if alias in values and canon not in values:
            out[canon] = values[alias]
    return out


def _pick(values: dict[str, str], *names: str) -> str | None:
    for name in names:
        val = values.get(name)
        if val:
            return val
    return None


def default_search_dirs() -> list[str]:
    """默认的 .env 候选目录：当前目录在前，skill 目录在后（后者优先覆盖）。"""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    skill_dir = os.path.dirname(script_dir)
    return [os.getcwd(), skill_dir]


# 测试通过替换此变量注入临时目录，避免触碰真实 skill/.env
SEARCH_DIRS: list[str] | None = None


def load_env_values(env_path: str | None = None) -> dict[str, str]:
    """合并 .env 与环境变量：`--env` 文件 > 环境变量 > skill 目录 .env > 当前目录 .env。"""
    dirs = SEARCH_DIRS if SEARCH_DIRS is not None else default_search_dirs()

    merged: dict[str, str] = {}
    for directory in dirs:
        candidate = os.path.join(directory, ".env")
        if os.path.isfile(candidate):
            merged.update(_canonical(parse_env_file(candidate)))
    if env_path:
        if not os.path.isfile(env_path):
            raise MissingConfigError(f"--env 指定的文件不存在或不是普通文件：{env_path}")
        merged.update(_canonical(parse_env_file(env_path)))

    for key, val in os.environ.items():
        canon = _ENV_KEY_ALIASES.get(key, key)
        if canon in ("BASE_URL", "API_KEY", "SEARCH_API_KEY", "MODEL"):
            merged[canon] = val
    return merged


def load_config(
    cli_base_url: str | None = None,
    cli_api_key: str | None = None,
    env_path: str | None = None,
) -> Config:
    """tools 模式配置：按 CLI 参数 > 环境变量 > --env 文件 > skill 目录 .env > 当前目录 .env 查找。"""
    merged = load_env_values(env_path)

    base_url = cli_base_url or _pick(merged, "BASE_URL")
    api_key = cli_api_key or _pick(merged, "API_KEY")
    model = _pick(merged, "MODEL") or DEFAULT_MODEL

    if not base_url or not api_key:
        raise MissingConfigError(
            "缺少 BASE_URL 或 API_KEY：请在 .env、环境变量或命令行中提供"
        )
    return Config(base_url=base_url, api_key=api_key, model=model)


def derive_search_api_base(base_url: str) -> str:
    """从 BASE_URL 取 origin 并拼 `/v1/tools`；空值返回空串。"""
    if not base_url:
        return ""
    parsed = urllib.parse.urlparse(base_url.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}/v1/tools"


def resolve_api_credentials(
    settings: RuntimeSettings, env_values: dict[str, str]
) -> tuple[str, str]:
    """api 模式凭据：base 取 SearchApiBaseURL，缺省按 BASE_URL 推导；key 取 SEARCH_API_KEY，回落 API_KEY。"""
    base = settings.search_api_base_url or derive_search_api_base(
        env_values.get("BASE_URL") or ""
    ) or DEFAULT_SEARCH_API_BASE
    key = _pick(env_values, "SEARCH_API_KEY", "API_KEY")
    if not key:
        raise MissingConfigError(
            "缺少 SEARCH_API_KEY 或 API_KEY：请在 .env、环境变量或命令行中提供"
        )
    return base, key


def load_runtime_settings(conf_path: str | None = None) -> RuntimeSettings:
    """读 runtime.conf 的 Mode 与 SearchApiBaseURL；Mode 缺省 api，非法值报配置错误。"""
    path = conf_path if conf_path is not None else default_runtime_conf_path()
    fields = parse_runtime_conf(path)

    raw_mode = (fields.get("mode") or "").strip().lower()
    mode = raw_mode or DEFAULT_MODE
    if mode not in MODES:
        raise MissingConfigError(
            f"runtime.conf 的 Mode 非法：{raw_mode}（应为 {' 或 '.join(MODES)}）"
        )

    base = (fields.get("searchapibaseurl") or "").strip() or None
    return RuntimeSettings(mode=mode, search_api_base_url=base)


# ---- 服务端工具 ----

SEARCH_TOOL = {"type": "deepseek_web_search", "name": "deepseek_web_search"}


class GatewayError(Exception):
    """网关返回非 2xx 或网络层失败。"""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class Citation:
    title: str | None
    url: str | None


@dataclass
class SearchResult:
    answer: str
    citations: list[Citation]
    usage: dict
    model: str


@dataclass
class Cost:
    """单次调用的费用估算（元）。"""

    total: float
    input: float
    cache_read: float
    cache_creation: float
    output: float


def compute_cost(usage: dict) -> Cost:
    """按 peak 价估算费用。input_tokens 不含 cache_read，故分别计价。"""
    if not isinstance(usage, dict):
        usage = {}

    def _tokens(key: str) -> int:
        value = usage.get(key) or 0
        return int(value) if isinstance(value, (int, float)) else 0

    input_cost = _tokens("input_tokens") * PRICE_INPUT / _PRICE_DIVISOR
    cache_creation_cost = (
        _tokens("cache_creation_input_tokens") * PRICE_INPUT / _PRICE_DIVISOR
    )
    cache_read_cost = _tokens("cache_read_input_tokens") * PRICE_CACHE_READ / _PRICE_DIVISOR
    output_cost = _tokens("output_tokens") * PRICE_OUTPUT / _PRICE_DIVISOR
    return Cost(
        total=input_cost + cache_creation_cost + cache_read_cost + output_cost,
        input=input_cost,
        cache_read=cache_read_cost,
        cache_creation=cache_creation_cost,
        output=output_cost,
    )


def _http_post(url: str, headers: dict[str, str], body: dict, timeout: float) -> dict:
    """POST JSON 并返回解析后的 dict；任何失败都抛 GatewayError。"""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        message = raw
        try:
            message = json.loads(raw).get("error", {}).get("message") or raw
        except (json.JSONDecodeError, AttributeError):
            pass
        raise GatewayError(message or f"网关返回 HTTP {exc.code} {exc.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise GatewayError(f"请求失败：{exc}") from None

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise GatewayError(f"网关响应不是合法 JSON：{raw[:200]}") from None
    if not isinstance(parsed, dict):
        raise GatewayError(f"网关响应结构异常：{raw[:200]}")
    return parsed


def send_message(
    cfg: Config,
    content: str,
    tool: dict,
    max_tokens: int,
    timeout: float,
    with_date: bool = False,
    lean: bool = False,
) -> dict:
    """向 /v1/messages 发送一条用户消息并携带一个服务端工具。

    with_date 为真时在用户消息前补上当前日期，否则模型无法锚定「今天/最近」。
    lean 为真时追加简洁作答提示，减少输出 token（输出单价最高）。
    """
    if with_date:
        content = f"今天是 {datetime.date.today().isoformat()}。\n\n{content}"
    if lean:
        content += "\n\n请简洁作答：直接给出要点，不超过 300 字，不要展开细节。"
    url = cfg.base_url.rstrip("/") + "/v1/messages"
    headers = {
        "x-api-key": cfg.api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    body = {
        "model": cfg.model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
        "tools": [tool],
    }
    return _http_post(url, headers, body, timeout)


def search_api(
    base_url: str, api_key: str, query: str, count: int, timeout: float
) -> list[SearchHit]:
    """直接调用 Search API，返回原始检索结果，不经过任何模型。"""
    url = base_url.rstrip("/") + "/search"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body = {"query": query, "count": count, "need_content": False}
    return parse_search_api(_http_post(url, headers, body, timeout))


def parse_search_api(resp: dict) -> list[SearchHit]:
    """把 Search API 响应转成 SearchHit 列表；结构异常抛 GatewayError。"""
    results = resp.get("results")
    if not isinstance(results, list):
        raise GatewayError(f"检索结果结构异常：{json.dumps(resp, ensure_ascii=False)[:200]}")
    hits: list[SearchHit] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        hits.append(
            SearchHit(
                title=item.get("title") or "",
                url=item.get("url") or "",
                snippet=item.get("snippet") or "",
                summary=item.get("summary") or "",
                date=item.get("date"),
                site_name=item.get("site_name"),
            )
        )
    return hits


def parse_response(resp: dict) -> SearchResult:
    """从 Anthropic Messages 响应中提取答案、引用与用量。"""
    answer_parts: list[str] = []
    citations: list[Citation] = []
    seen: set[tuple[str | None, str | None]] = set()
    for block in resp.get("content", []):
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = block.get("text") or ""
        if text:
            answer_parts.append(text)
        for cite in block.get("citations") or []:
            if not isinstance(cite, dict):
                continue
            item = Citation(title=cite.get("title"), url=cite.get("url"))
            if item.title is None and item.url is None:
                continue
            key = (item.title, item.url)
            if key not in seen:
                seen.add(key)
                citations.append(item)
    return SearchResult(
        answer="".join(answer_parts),
        citations=citations,
        usage=resp.get("usage") or {},
        model=resp.get("model") or "",
    )


# ---- 输出与 CLI ----


def format_api_json(query: str, hits: list[SearchHit]) -> str:
    """api 模式输出：查询 + 原始检索结果。"""
    return json.dumps(
        {
            "mode": MODE_API,
            "query": query,
            "count": len(hits),
            "results": [
                {
                    "title": h.title,
                    "url": h.url,
                    "snippet": h.snippet,
                    "summary": h.summary,
                    "date": h.date,
                    "site_name": h.site_name,
                }
                for h in hits
            ],
        },
        ensure_ascii=False,
    )


def format_api_pretty(query: str, hits: list[SearchHit]) -> str:
    """api 模式可读输出：编号结果 + 短摘录 + 日期。"""
    lines = [f"检索：{query}", f"共 {len(hits)} 条结果"]
    for i, h in enumerate(hits, 1):
        lines.append("")
        lines.append(f"{i}. {h.title or '(无标题)'}")
        if h.url:
            lines.append(f"   {h.url}")
        if h.date:
            lines.append(f"   日期：{h.date}")
        if h.snippet:
            lines.append(f"   {h.snippet}")
    return "\n".join(lines)


def format_json(result: SearchResult) -> str:
    """默认输出：结构化 JSON（面向 agent）。"""
    cost = compute_cost(result.usage)
    return json.dumps(
        {
            "answer": result.answer,
            "citations": [{"title": c.title, "url": c.url} for c in result.citations],
            "usage": result.usage,
            "cost": {
                "total": cost.total,
                "input": cost.input,
                "cache_read": cost.cache_read,
                "cache_creation": cost.cache_creation,
                "output": cost.output,
            },
            "model": result.model,
        },
        ensure_ascii=False,
    )


def _format_cost_line(result: SearchResult) -> str:
    usage = result.usage if isinstance(result.usage, dict) else {}
    input_tokens = usage.get("input_tokens") or 0
    cache_read = usage.get("cache_read_input_tokens") or 0
    output_tokens = usage.get("output_tokens") or 0
    cost = compute_cost(usage)
    tokens = f"输入 {input_tokens}"
    if cache_read:
        tokens += f"（缓存读 {cache_read}）"
    return f"用量：{tokens} · 输出 {output_tokens} · 约 {cost.total:.4f} 元"


def format_pretty(result: SearchResult) -> str:
    """可读输出：答案 + 编号来源列表 + 费用。"""
    lines = [result.answer]
    if result.citations:
        lines.append("")
        lines.append("引用来源：")
        for i, c in enumerate(result.citations, 1):
            lines.append(f"{i}. {c.title or '(无标题)'} {c.url or '(无链接)'}")
    lines.append("")
    lines.append(_format_cost_line(result))
    return "\n".join(lines)


# ---- 控制台编码兼容 ----
# Windows 控制台常为 GBK（代码页 936），模型回答里的 emoji 无法编码会直接崩溃。
# 策略：优先让 stdout 以 errors="replace" 重新配置；失败则逐字符降级。


def _is_tty(stream) -> bool:
    """流是否连着真实终端。"""
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def _reconfigure_stdout(stream) -> None:
    """把流重置为「不可编码字符替换为 ?」，并在重定向时固定 UTF-8。

    真实终端不用管编码：Windows 上 Python 走 WriteConsoleW，与代码页无关。
    但只要 stdout 不是终端（管道、重定向到文件），Python 就退回 locale 编码，
    中文 Windows 下是 GBK；而消费方（PowerShell 7、各种 harness、jq、cat）普遍
    按 UTF-8 解码，中文会整片变成乱码。所以重定向时显式用 UTF-8。

    显式设置了 PYTHONIOENCODING 时尊重用户的选择，不覆盖。
    """
    reconfigure = getattr(stream, "reconfigure", None)
    if not callable(reconfigure):
        return
    kwargs = {"errors": "replace"}
    if not os.environ.get("PYTHONIOENCODING") and not _is_tty(stream):
        kwargs["encoding"] = "utf-8"
    try:
        reconfigure(**kwargs)
    except (ValueError, OSError, AttributeError):
        pass


def _as_encodable(text: str, stream) -> str:
    """把 stream 编码不了的字符替换成 ?，保证能写出去。"""
    encoding = getattr(stream, "encoding", None)
    if not encoding:
        return text
    try:
        text.encode(encoding)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(encoding, errors="replace").decode(encoding, errors="replace")


def _safe_print(text: str, stream=None) -> None:
    """输出一行：遇到编码不支持的字符时降级，绝不因 UnicodeEncodeError 崩溃。"""
    target = stream if stream is not None else sys.stdout
    try:
        print(_as_encodable(text, target), file=target)
    except UnicodeEncodeError:
        # 极端情况（流自身不遵循 errors 设置）：丢弃不可编码字符
        safe = text.encode("ascii", errors="replace").decode("ascii")
        print(safe, file=target)


# ---- 运行日志 ----
# 只记元信息（时间、命令、模型、用量、费用、耗时、错误），不记查询正文与答案正文。
# 任何情况下都不写入 API key。

_TRUE_VALUES = ("true", "1", "yes", "on")
_FALSE_VALUES = ("false", "0", "no", "off")


@dataclass
class LogSettings:
    enabled: bool
    dir: str
    query: bool = True


def parse_runtime_conf(path: str) -> dict[str, str]:
    """解析 runtime.conf：`Key: value` 行，键名小写。文件不存在时返回空表。"""
    fields: dict[str, str] = {}
    if not os.path.isfile(path):
        return fields
    try:
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                key, _, value = line.partition(":")
                key = key.strip().lower()
                if key:
                    fields[key] = value.strip()
    except OSError:
        return {}
    return fields


def default_runtime_conf_path() -> str:
    """runtime.conf 位于 skill 目录（scripts 的上一级）。"""
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime.conf"
    )


def _read_switch(fields: dict[str, str], key: str, default: bool) -> bool:
    """读取布尔开关：显式的 false/0/no/off 关，true/1/yes/on 开，其余取默认。"""
    raw = (fields.get(key) or "").strip().lower()
    if raw in _FALSE_VALUES:
        return False
    if raw in _TRUE_VALUES:
        return True
    return default


def load_log_settings(conf_path: str | None = None) -> LogSettings:
    """读 runtime.conf 的 Log / LogDir / LogQuery；缺省开启，目录为 skill 目录下的 logs。"""
    path = conf_path if conf_path is not None else default_runtime_conf_path()
    fields = parse_runtime_conf(path)
    skill_dir = os.path.dirname(os.path.abspath(path))

    enabled = _read_switch(fields, "log", True)
    record_query = _read_switch(fields, "logquery", True)

    log_dir = (fields.get("logdir") or "logs").strip()
    if not os.path.isabs(log_dir):
        log_dir = os.path.join(skill_dir, log_dir)
    return LogSettings(enabled=enabled, dir=log_dir, query=record_query)


def redact(text: str, api_key: str | None) -> str:
    """把文本中出现的 API key 替换为 ***。"""
    if api_key and api_key in text:
        return text.replace(api_key, "***")
    return text


# 日志里查询正文的最大长度
QUERY_LOG_LIMIT = 200


def format_query_for_log(text: str) -> str:
    """整理查询正文以便单行记录：折叠空白、转义换行、超长截断。"""
    if not text:
        return ""
    # 先把各类换行转成 \n 字面量，再折叠其余空白
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")
    normalized = " ".join(normalized.split())
    if len(normalized) > QUERY_LOG_LIMIT:
        normalized = normalized[:QUERY_LOG_LIMIT] + "..."
    return normalized


def log_path(log_dir: str, now: datetime.date | None = None) -> str:
    """当天日志文件路径：<log_dir>/YYYY-MM-DD.log。"""
    day = now if now is not None else datetime.date.today()
    return os.path.join(log_dir, f"{day.strftime('%Y-%m-%d')}.log")


def write_log(log_dir: str, message: str, api_key: str | None = None) -> None:
    """追加一条日志。任何异常都吞掉——日志失败不能影响主流程。"""
    try:
        os.makedirs(log_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} {redact(message, api_key)}\n"
        with open(log_path(log_dir), "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsh-search",
        description="通过 DeepSeek Search API（api 模式）或服务端搜索工具（tools 模式）检索网页。",
    )
    parser.add_argument("--version", action="version", version=f"dsh-search {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("search", help="联网检索")
    p.add_argument("query", metavar="QUERY")
    p.add_argument("--count", type=int, default=None, help=f"结果条数 1-{COUNT_MAX}（仅 api 模式）")
    p.add_argument("--model", help="覆盖模型名（仅 tools 模式）")
    p.add_argument("--max-tokens", type=int, default=None, help="输出上限（仅 tools 模式）")
    p.add_argument("--timeout", type=float, default=60.0)
    p.add_argument("--env", help="指定 .env 路径")
    p.add_argument("--base-url", help="覆盖 BASE_URL（仅 tools 模式）")
    p.add_argument(
        "--api-key-stdin",
        action="store_true",
        help="从 stdin 读取 API key（避免出现在进程列表中）",
    )
    p.add_argument(
        "--lean",
        action="store_true",
        help="精简模式：限制输出长度以降低费用（仅 tools 模式）",
    )
    p.add_argument("--pretty", action="store_true", help="可读输出（默认 JSON）")
    return parser


def main(argv: list[str] | None = None) -> int:
    started = datetime.datetime.now()
    _reconfigure_stdout(sys.stdout)
    _reconfigure_stdout(sys.stderr)
    args = _build_parser().parse_args(argv)
    log = load_log_settings()

    def _log(message: str, key: str | None = None) -> None:
        if log.enabled:
            write_log(log.dir, message, key)

    def _err(message: str) -> None:
        _safe_print(message, sys.stderr)

    def _log_fail(reason: str, code: int, key: str | None = None) -> None:
        _log(f"{args.command} 失败 退出码={code} 模式={settings.mode} 原因={reason}{query_suffix}", key)

    # 运行时设置读失败（Mode 非法）也算配置错误，先兜住再取 query
    try:
        settings = load_runtime_settings()
    except MissingConfigError as exc:
        _err(f"配置错误：{exc}")
        return 2

    query_for_log = format_query_for_log(args.query) if log.query else ""
    # 关闭 LogQuery 时整段不出现，而不是留一个空的「查询=」
    query_suffix = f" 查询={query_for_log}" if log.query else ""

    text = args.query
    if not text.strip():
        _err("错误：查询不能为空")
        _log_fail("空查询", 2)
        return 2

    if args.timeout <= 0:
        _err("错误：--timeout 必须为正数")
        _log_fail("数值非法", 2)
        return 2

    # tools 模式专有的参数在 api 模式下没有意义，明确拒绝而不是静默忽略
    if settings.mode == MODE_API:
        for flag, given in (
            ("--model", args.model is not None),
            ("--max-tokens", args.max_tokens is not None),
            ("--lean", args.lean),
            ("--base-url", args.base_url is not None),
        ):
            if given:
                _err(f"错误：{flag} 仅在 tools 模式可用（当前 Mode: {MODE_API}）")
                _log_fail(f"{flag} 不适用于 api 模式", 2)
                return 2
        if args.count is not None and not 1 <= args.count <= COUNT_MAX:
            _err(f"错误：--count 必须在 1-{COUNT_MAX} 之间")
            _log_fail("count 越界", 2)
            return 2
    elif args.count is not None:
        _err(f"错误：--count 仅在 {MODE_API} 模式可用（当前 Mode: {MODE_TOOLS}）")
        _log_fail("--count 不适用于 tools 模式", 2)
        return 2

    api_key = sys.stdin.readline().strip() if args.api_key_stdin else None
    if args.api_key_stdin and not api_key:
        _err("配置错误：--api-key-stdin 未从 stdin 读到内容")
        _log_fail("stdin未读到key", 2)
        return 2

    if settings.mode == MODE_API:
        return _run_api(
            args, settings, text, api_key, started, _err, _log, _log_fail, query_suffix
        )
    return _run_tools(
        args, text, api_key, started, _err, _log, _log_fail, query_suffix
    )


def _run_api(args, settings, text, stdin_key, started, _err, _log, _log_fail, query_suffix) -> int:
    """api 模式：直接调用 Search API，输出原始结果。"""
    try:
        env_values = load_env_values(args.env)
        base, key = resolve_api_credentials(settings, env_values)
        if stdin_key:
            key = stdin_key
    except MissingConfigError as exc:
        _err(f"配置错误：{exc}")
        _log_fail(f"配置错误 {exc}", 2)
        return 2

    count = args.count if args.count is not None else DEFAULT_COUNT
    try:
        hits = search_api(base, key, text, count, args.timeout)
    except GatewayError as exc:
        _err(f"检索失败：{exc.message}")
        _log_fail(f"检索失败 {exc.message}", 3, key)
        return 3

    elapsed = (datetime.datetime.now() - started).total_seconds()
    _log(
        f"search 成功 退出码=0 模式={MODE_API} 结果数={len(hits)} "
        f"耗时={elapsed:.1f}s{query_suffix}",
        key,
    )
    _safe_print(format_api_pretty(text, hits) if args.pretty else format_api_json(text, hits))
    return 0


def _run_tools(args, text, stdin_key, started, _err, _log, _log_fail, query_suffix) -> int:
    """tools 模式：经 /v1/messages 的服务端工具，由模型检索并作答。"""
    max_tokens = args.max_tokens if args.max_tokens is not None else (
        LEAN_MAX_TOKENS if args.lean else DEFAULT_MAX_TOKENS
    )
    if max_tokens <= 0:
        _err("错误：--max-tokens 必须为正数")
        _log_fail("数值非法", 2)
        return 2

    try:
        cfg = load_config(args.base_url, stdin_key, args.env)
    except MissingConfigError as exc:
        _err(f"配置错误：{exc}")
        _log_fail(f"配置错误 {exc}", 2)
        return 2

    if args.model:
        cfg.model = args.model

    try:
        resp = send_message(
            cfg, text, SEARCH_TOOL, max_tokens, args.timeout, with_date=True, lean=args.lean
        )
    except GatewayError as exc:
        _err(f"网关错误：{exc.message}")
        _log_fail(f"网关错误 {exc.message}", 3, cfg.api_key)
        return 3

    result = parse_response(resp)
    if not result.answer.strip():
        _err("未获得有效回答（响应中没有文本）")
        _log_fail("响应无文本", 3, cfg.api_key)
        return 3

    usage = result.usage if isinstance(result.usage, dict) else {}
    cost = compute_cost(usage)
    elapsed = (datetime.datetime.now() - started).total_seconds()
    server_use = usage.get("server_tool_use") or {}
    _log(
        f"search 成功 退出码=0 模式={MODE_TOOLS} 模型={result.model} "
        f"输入={usage.get('input_tokens') or 0} "
        f"缓存读={usage.get('cache_read_input_tokens') or 0} "
        f"输出={usage.get('output_tokens') or 0} "
        f"搜索={server_use.get('web_search_requests') or 0} "
        f"抓页={server_use.get('web_fetch_requests') or 0} "
        f"引用={len(result.citations)} "
        f"费用={cost.total:.4f}元 耗时={elapsed:.1f}s "
        f"精简={'是' if args.lean else '否'}"
        f"{query_suffix}",
        cfg.api_key,
    )

    _safe_print(format_pretty(result) if args.pretty else format_json(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
