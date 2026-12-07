#!/usr/bin/env bash
# dsh-search skill 安装脚本（Linux / macOS）
#
# 把 dsh-search skill 安装到用户级 skill 目录，并根据选择配置 Python 运行时：
#   - venv  ：在技能目录下创建 .venv（默认）
#   - system：使用系统 Python
#   - <路径>：使用指定的 Python 解释器
#
# 用法：
#   ./install.sh                         # 默认：用户级目录 + 技能目录下建 .venv
#   ./install.sh --python system         # 使用系统 Python
#   ./install.sh --python /usr/bin/python3.12
#   ./install.sh --dest ~/mytools/dsh-search --force
#
# 选项：
#   --python <venv|system|路径>  运行时来源，默认 venv
#   --dest <目录>                安装目标，默认 ~/.dsh/skills/dsh-search
#   --mode <api|tools>           工作模式，默认 api
#   --search-api-base-url <URL>  Search API base，写到 /v1/tools 为止；留空则按 BASE_URL 推导
#   --force                      目标已存在时直接覆盖（默认先备份）
#   --no-log                     安装后把 runtime.conf 的 Log 置为 false
#   --skip-verify                跳过安装后自检
#   -h, --help                   显示帮助

set -euo pipefail

# ---------- 输出辅助 ----------
if [ -t 1 ]; then
    C_CYAN=$'\033[36m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'
    C_RED=$'\033[31m'; C_WHITE=$'\033[37m'; C_OFF=$'\033[0m'
else
    C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_WHITE=""; C_OFF=""
fi

step()  { printf '\n%s==> %s%s\n' "$C_CYAN" "$1" "$C_OFF"; }
ok()    { printf '    %s[OK]%s %s\n' "$C_GREEN" "$C_OFF" "$1"; }
warn()  { printf '    %s[警告]%s %s\n' "$C_YELLOW" "$C_OFF" "$1"; }
err()   { printf '    %s[错误]%s %s\n' "$C_RED" "$C_OFF" "$1" >&2; }
fail()  { err "$1"; exit 1; }

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0; }

# ---------- 解析参数 ----------
PYTHON_MODE="venv"
DEST=""
MODE="api"
SEARCH_API_BASE_URL=""
FORCE=0
NO_LOG=0
SKIP_VERIFY=0

while [ $# -gt 0 ]; do
    case "$1" in
        --python)  [ $# -ge 2 ] || fail "--python 需要参数"; PYTHON_MODE="$2"; shift 2 ;;
        --dest)    [ $# -ge 2 ] || fail "--dest 需要参数";   DEST="$2";        shift 2 ;;
        --mode)
            [ $# -ge 2 ] || fail "--mode 需要参数"
            case "$2" in api|tools) MODE="$2" ;; *) fail "--mode 只能是 api 或 tools" ;; esac
            shift 2 ;;
        --search-api-base-url)
            [ $# -ge 2 ] || fail "--search-api-base-url 需要参数"; SEARCH_API_BASE_URL="$2"; shift 2 ;;
        --force)   FORCE=1; shift ;;
        --no-log)  NO_LOG=1; shift ;;
        --skip-verify) SKIP_VERIFY=1; shift ;;
        -h|--help) usage ;;
        *) fail "未知参数：$1（用 --help 查看用法）" ;;
    esac
done

# ---------- 定位源目录 ----------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -f "$SCRIPT_DIR/SKILL.md" ] || fail "找不到 SKILL.md，install.sh 必须放在 skill 根目录（与 SKILL.md 同级）"

printf '%sdsh-search 安装程序%s\n' "$C_WHITE" "$C_OFF"
echo "源目录: $SCRIPT_DIR"

# ---------- 解析目标目录 ----------
[ -n "$DEST" ] || DEST="$HOME/.dsh/skills/dsh-search"
# 展开 ~
case "$DEST" in "~"/*) DEST="$HOME/${DEST#\~/}" ;; esac
echo "目标目录: $DEST"

# ---------- 解析 Python ----------
step "解析 Python 运行时"

# 找一个可用的系统 Python（3.10+）
resolve_system_python() {
    for cand in python3 python; do
        command -v "$cand" >/dev/null 2>&1 || continue
        if "$cand" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3,10) else 1)' >/dev/null 2>&1; then
            echo "$(command -v "$cand")"
            return 0
        fi
    done
    return 1
}

check_python_version() {
    "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null
}

USE_VENV=0
PY_EXE=""

case "$PYTHON_MODE" in
    venv)
        USE_VENV=1
        ok "选择：在技能目录下创建 .venv"
        ;;
    system)
        if ! PY_EXE="$(resolve_system_python)"; then
            cat >&2 <<'EOF'
    未检测到可用的系统 Python 3.10+。

请任选其一：
  1. 安装 Python 3.10 及以上后重试
  2. 改用 venv 模式：  ./install.sh --python venv
  3. 指定解释器路径：  ./install.sh --python /path/to/python3
EOF
            exit 1
        fi
        ok "使用系统 Python：$PY_EXE（$(check_python_version "$PY_EXE")）"
        ;;
    *)
        [ -f "$PYTHON_MODE" ] || fail "指定的 Python 不存在：$PYTHON_MODE"
        [ -x "$PYTHON_MODE" ] || fail "指定的 Python 不可执行：$PYTHON_MODE"
        PY_EXE="$(cd "$(dirname "$PYTHON_MODE")" && pwd)/$(basename "$PYTHON_MODE")"
        V="$(check_python_version "$PY_EXE")" || fail "指定的 Python 无法执行：$PY_EXE"
        case "$V" in
            3.10|3.11|3.12|3.13|3.14|3.1[5-9]|3.[2-9][0-9]) ;;
            *) fail "dsh-search 需要 Python 3.10 及以上，当前为 $V" ;;
        esac
        ok "使用指定 Python：$PY_EXE（$V）"
        ;;
esac

# venv 模式下先确认有 uv 或系统 Python 可用
if [ "$USE_VENV" -eq 1 ]; then
    if ! command -v uv >/dev/null 2>&1; then
        if ! resolve_system_python >/dev/null; then
            cat >&2 <<'EOF'
    未检测到 uv，也没有可用的系统 Python 3.10+，无法创建 venv。

请任选其一：
  1. 安装 uv：  curl -LsSf https://astral.sh/uv/install.sh | sh
  2. 安装 Python 3.10+
  3. 改用系统已装的 Python：  ./install.sh --python system
EOF
            exit 1
        fi
    fi
fi

# ---------- 准备目标目录 ----------
step "准备目标目录"

if [ -e "$DEST" ]; then
    if [ "$FORCE" -eq 0 ]; then
        # 备份不能放成 DEST 的兄弟目录：技能根目录下任何含 SKILL.md 的子目录都会被
        # DSH 当作候选技能扫到，旧副本会和正式版撞名。统一放进 <父目录>/.backups/。
        STAMP="$(date +%Y%m%d-%H%M%S)"
        DEST_PARENT="$(dirname "$DEST")"
        BACKUP_DIR="$DEST_PARENT/.backups"
        BACKUP="$BACKUP_DIR/$(basename "$DEST").bak-$STAMP"
        mkdir -p "$BACKUP_DIR" || fail "无法创建备份目录：$BACKUP_DIR"
        cp -a "$DEST" "$BACKUP" || fail "目标目录已存在且备份失败（可用 --force 跳过备份，不推荐）"
        warn "目标已存在，已备份到：$BACKUP"
    else
        warn "目标已存在，--force 指定直接覆盖（无备份）"
    fi
fi

# 已有 .env 要先暂存：目录整体重建会把它一起删掉，而用户凭据不该被覆盖
PRESERVED_ENV=""
if [ -f "$DEST/.env" ]; then
    PRESERVED_ENV="$(mktemp "${TMPDIR:-/tmp}/dsh-search-env-XXXXXX")"
    cp "$DEST/.env" "$PRESERVED_ENV"
fi

rm -rf "$DEST"
mkdir -p "$DEST"
ok "已创建：$DEST"

if [ -n "$PRESERVED_ENV" ]; then
    mkdir -p "$DEST"
    cp "$PRESERVED_ENV" "$DEST/.env"
    chmod 600 "$DEST/.env" 2>/dev/null || true
    rm -f "$PRESERVED_ENV"
    ok "已保留原有 .env"
fi

# ---------- 复制文件 ----------
step "复制文件"

for f in SKILL.md README.md runtime.conf; do
    if [ -f "$SCRIPT_DIR/$f" ]; then
        cp "$SCRIPT_DIR/$f" "$DEST/"
        ok "$f"
    else
        warn "缺少 $f（跳过）"
    fi
done

[ -d "$SCRIPT_DIR/scripts" ] || fail "缺少 scripts 目录"
mkdir -p "$DEST/scripts"
for f in "$SCRIPT_DIR"/scripts/*.py; do
    [ -f "$f" ] || continue
    cp "$f" "$DEST/scripts/"
    ok "scripts/$(basename "$f")"
done

# ---------- 处理 .env ----------
step "处理网关凭据 .env"

ENV_DST="$DEST/.env"
ENV_SRC="$SCRIPT_DIR/.env"

if [ -f "$ENV_DST" ]; then
    ok ".env 已存在，保留不动"
elif [ -f "$ENV_SRC" ]; then
    cp "$ENV_SRC" "$ENV_DST"
    chmod 600 "$ENV_DST" 2>/dev/null || true
    ok "已从源目录复制 .env"
else
    cat > "$ENV_DST" <<'EOF'
# dsh-search 网关凭据
# 从 newapi 获取，必填（tools 模式用；api 模式仅用 SEARCH_API_KEY 时可不填 BASE_URL）
BASE_URL=
API_KEY=
# api 模式的 Search API key，留空回落到 API_KEY
# SEARCH_API_KEY=
# 可选，缺省 deepseek-v4-flash（仅 tools 模式）
# MODEL=deepseek-v4-flash
EOF
    chmod 600 "$ENV_DST" 2>/dev/null || true
    warn "已生成 .env 模板，请填写 BASE_URL 与 API_KEY"
fi

# ---------- 创建 venv ----------
CLI_PATH="$DEST/scripts/dsh_search_cli.py"

if [ "$USE_VENV" -eq 1 ]; then
    step "创建虚拟环境"
    VENV_DIR="$DEST/.venv"

    if command -v uv >/dev/null 2>&1; then
        ok "使用 uv 创建 venv"
        uv venv "$VENV_DIR" >/dev/null 2>&1 || fail "uv venv 创建失败"
    else
        SYS_PY="$(resolve_system_python)"
        ok "使用 python -m venv 创建"
        "$SYS_PY" -m venv "$VENV_DIR" || fail "python -m venv 创建失败"
    fi

    PY_EXE="$VENV_DIR/bin/python"
    [ -x "$PY_EXE" ] || fail "venv 创建后找不到解释器：$PY_EXE"
    ok "venv 就绪：$PY_EXE"
fi

# ---------- 生成 runtime.conf ----------
step "生成 runtime.conf"

if [ "$NO_LOG" -eq 1 ]; then LOG_LINE="Log: false"; else LOG_LINE="Log: true"; fi

cat > "$DEST/runtime.conf" <<EOF
Runtime: python
Command: $PY_EXE $CLI_PATH
Mode: $MODE
SearchApiBaseURL: $SEARCH_API_BASE_URL
$LOG_LINE
LogDir: logs
LogQuery: true
EOF
ok "已写入 runtime.conf"

# ---------- 自检 ----------
if [ "$SKIP_VERIFY" -eq 0 ]; then
    step "安装自检"

    if VERSION_OUT="$("$PY_EXE" "$CLI_PATH" --version 2>&1)"; then
        ok "版本：$VERSION_OUT"
    else
        warn "--version 执行失败：$VERSION_OUT"
    fi

    TEST_FILE="$DEST/scripts/test_dsh_search_cli.py"
    if [ -f "$TEST_FILE" ]; then
        if TEST_OUT="$("$PY_EXE" -m unittest discover -s "$DEST/scripts" -p "test_dsh_search_cli.py" 2>&1)"; then
            RAN="$(printf '%s\n' "$TEST_OUT" | grep -E '^Ran ' | head -1)"
            ok "单元测试：$RAN OK"
        else
            warn "单元测试未全部通过"
            printf '%s\n' "$TEST_OUT" | tail -15 | sed 's/^/        /'
        fi
    fi
fi

# ---------- 完成 ----------
printf '\n%s安装完成%s\n' "$C_GREEN" "$C_OFF"
echo "  技能目录 : $DEST"
echo "  解释器   : $PY_EXE"
echo "  配置     : $DEST/runtime.conf"

if ! grep -qE '^API_KEY=.+' "$ENV_DST" 2>/dev/null; then
    printf '\n%s下一步：编辑 %s 填入 BASE_URL 与 API_KEY%s\n' "$C_YELLOW" "$ENV_DST" "$C_OFF"
fi

printf '\n%s用法：%s\n' "$C_WHITE" "$C_OFF"
echo "  CMD=\$(grep -E '^Command:' '$DEST/runtime.conf' | sed 's/^Command: *//')"
echo "  eval \"\$CMD search '查询内容' --pretty\""
