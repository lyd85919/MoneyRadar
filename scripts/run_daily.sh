#!/usr/bin/env bash
# MoneyRadar 每日低频采集包装脚本（供 systemd user timer 调用）。
#
# 设计要点：
#   * 只调用本地 Python 代码，不调用任何大模型；
#   * 每次运行的完整输出落盘到 data/runs/，便于追溯；
#   * 运行索引追加到 data/runs/history.tsv（时间戳 + 退出码）；
#   * 不做「跑满 N 次就停用」的逻辑 —— 定时器按需长期运行。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="$ROOT/.venv/bin/python"
RUNS_DIR="$ROOT/data/runs"
mkdir -p "$RUNS_DIR"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
log="$RUNS_DIR/collect_${stamp}.log"

run() {
    echo "=== MoneyRadar daily collect ${stamp} (UTC) ==="
    echo "root: $ROOT"
    echo "python: $("$PY" --version 2>&1)"
    echo "--- collect ---"
    "$PY" -m moneyradar collect
    echo "--- digest ---"
    digest_out="$RUNS_DIR/digest_${stamp}.md"
    "$PY" -m moneyradar digest --days 1 --limit 60 --out "$digest_out"
    cp -f "$digest_out" "$RUNS_DIR/digest-latest.md"
    echo "日报已更新：$RUNS_DIR/digest-latest.md"
    echo "--- site ---"
    "$PY" -m moneyradar site --out site/index.html
    echo "--- stats ---"
    "$PY" -m moneyradar stats --days 7
}

set +e
run 2>&1 | tee "$log"
status=${PIPESTATUS[0]}
set -e

printf '%s\t%s\t%s\n' "$stamp" "$status" "$log" >> "$RUNS_DIR/history.tsv"
echo "exit status: $status (log: $log)"
exit "$status"
