#!/usr/bin/env bash
# -*- coding: utf-8 -*-
# CR-F08 收工巡验一键脚本：
#   1) 全新播种 /tmp/cr08_jingmai_data（CERT-景迈03 齐套主链 + 正本/草稿影）
#   2) 以 CANRETORT_DATA 指向该库，在 13807 启动真实 backend/main.py
#   3) cr08_patrol_http.py 真机巡页（蒸汽八页/资产/八 API）+ HTTP 决策全流程
#   4) cr08_cross_reconcile.py 跨表账实联剔
#   日志落 tests/cr_f08_*.log；结束自动关停服务。
# 用法：bash scripts/cr08_patrol.sh
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${CR08_PY:-/tmp/cr08venv/bin/python}"
PORT="${CR08_PORT:-13807}"
DATA="${CR08_DATA:-/tmp/cr08_jingmai_data}"
BASE="http://127.0.0.1:${PORT}"

if [ ! -x "$PY" ]; then
  echo "未找到解释器 $PY；请先创建 venv 并安装依赖，或用 CR08_PY=/path/python 覆盖。"
  exit 2
fi

mkdir -p "$ROOT/tests"
echo "[patrol] ROOT=$ROOT PY=$PY PORT=$PORT DATA=$DATA"
rm -rf "$DATA"

echo "[patrol] 1/4 播种景迈03世界"
"$PY" "$ROOT/scripts/cr08_world.py" --data-dir "$DATA" 2>&1 | tee "$ROOT/tests/cr_f08_seed.log" || exit 1

echo "[patrol] 2/4 启动真机服务 $BASE"
CANRETORT_DATA="$DATA" CANRETORT_PORT="$PORT" \
  "$PY" "$ROOT/backend/main.py" > "$ROOT/tests/cr_f08_server.log" 2>&1 &
SRV_PID=$!
cleanup() {
  kill "$SRV_PID" 2>/dev/null || true
  wait "$SRV_PID" 2>/dev/null || true
}
trap cleanup EXIT

READY=0
for _ in $(seq 1 80); do
  if curl -fsS "$BASE/login" -o /dev/null 2>/dev/null; then READY=1; break; fi
  if ! kill -0 "$SRV_PID" 2>/dev/null; then
    echo "[patrol] 服务进程提前退出，见 tests/cr_f08_server.log"
    tail -40 "$ROOT/tests/cr_f08_server.log" || true
    exit 1
  fi
  sleep 0.5
done
if [ "$READY" != "1" ]; then
  echo "[patrol] 服务等待超时，见 tests/cr_f08_server.log"
  tail -40 "$ROOT/tests/cr_f08_server.log" || true
  exit 1
fi
echo "[patrol] 服务就绪 (pid=$SRV_PID)"

echo "[patrol] 3/4 真机巡页 + HTTP 决策走查"
"$PY" "$ROOT/scripts/cr08_patrol_http.py" --base-url "$BASE" 2>&1 | tee "$ROOT/tests/cr_f08_patrol.log"
PATROL_RC=${PIPESTATUS[0]}

echo "[patrol] 4/4 跨表账实联剔"
"$PY" "$ROOT/scripts/cr08_cross_reconcile.py" --data-dir "$DATA" 2>&1 | tee "$ROOT/tests/cr_f08_reconcile.log"
RECON_RC=${PIPESTATUS[0]}

echo "[patrol] 汇总 PATROL_RC=$PATROL_RC RECON_RC=$RECON_RC"
if [ "$PATROL_RC" -ne 0 ] || [ "$RECON_RC" -ne 0 ]; then
  echo "[patrol] 巡验存在失败项"
  exit 1
fi
echo "[patrol] 全部巡验通过"
exit 0
