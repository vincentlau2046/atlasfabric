# 请求日志（实施计划 Task 3）：SQLite 元数据账——无请求体、无密钥。
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

from .config import now_iso

# S3f（安全评审第七批 #1）：损坏摘要置空的日志计数面——固定无内容文案，
# 绝不携带存储原文（诊断不外泄）。
_log = logging.getLogger(__name__)


def _sql_cutoff(from_ts: str | None) -> str | None:
    """窗口 cutoff 与存储 ts 同轴规范化（S3b-2，安全评审四批 #4）：存储形态
    = now_iso() 的 +00:00 后缀，展示/入参形态 = Z 后缀——'+'(0x2B) < 'Z'(0x5A)
    使恰在边界秒写入的存储行被字典序排除（day/month 边界窗放大该既有瑕疵）。
    SQL 比较前把 Z 形 cutoff 归一为 +00:00 形（与存储同字节轴）；展示时间戳
    （from_ts 响应字段）不经本函数，保持 Z 形不变。"""
    if from_ts is None or not from_ts.endswith("Z"):
        return from_ts
    return from_ts[:-1] + "+00:00"


# by_pool 窗读行上限（S3b-3，安全评审四批 #1 轻缓解）：写锁内物化 + 逐行
# JSON 解析的成本界——超限按 rowid 取最近 N 行（诚实降级，truncated 标志入
# /api/metrics 响应）；独立读连接重构延后（ledger 记账，重审窗口 = O5 用量
# 观测实测负载）。
POOL_ROWS_MAX = 20000

# pool_summary v1 形白名单（S3e-3，安全评审六批 #4）：读取沿收口——写入面
# record() 不过滤（json.dumps 透传 writer 给定形态），手改 DB / writer 版本
# 漂移的遗留键不得经 /api/requests 响应外泄。三层：顶层 / 目标身份 / 逐
# attempt 记录（build_pool_summary v1 全字段）。
# R3 · T-15（0.1.56 FR-15）附加键：request_id（关联号=行 id，落账回戳）、
# candidate_order（选择代候选全序）、retry_wait_ms/total_elapsed_ms（等待与
# 总耗时）、truncated/attempts_total（轨迹截断）——旧摘要行缺键如实缺省。
_POOL_SUMMARY_V1_KEYS = frozenset({
    "v", "pool", "protocol", "config_revision", "requested_model",
    "first_attempted", "final_target", "attempt_count", "retry_count",
    "fallback_count", "outcome", "attempts",
    "request_id", "candidate_order", "retry_wait_ms", "total_elapsed_ms",
    "truncated", "attempts_total"})
_POOL_SUMMARY_TARGET_KEYS = frozenset({
    "candidate_id", "provider", "requested_model_id", "actual_model_id"})
_POOL_SUMMARY_ATTEMPT_KEYS = frozenset({
    "ordinal", "candidate_id", "route", "status", "error", "committed",
    "ok", "admitted", "duration_ms", "stream", "ttft_ms", "tokens_in",
    "tokens_out", "usage_known", "wait_ms", "switch"})
_POOL_SUMMARY_ORDER_KEYS = frozenset({
    "candidate_id", "disposition", "reason"})

# R3 · T-17 读取沿长度钳制（与写面同规纵深）：配置面字符串（candidate_id /
# provider / 模型名 / route）越形存储不外泄。
_SUMMARY_STR_CAP = 120


def _cap_str(value):
    if not isinstance(value, str):
        return value
    return value if len(value) <= _SUMMARY_STR_CAP else value[:_SUMMARY_STR_CAP]


def _pool_summary_read_shape(summary):
    """读取沿 v1 形白名单（S3f 类型化投影）：输入必须是 v1 dict——非 dict
    或 v != 1 返回 None（fail-closed，recent 摘要位置置空，不透传原始存储
    值）；已知键逐层保留、未知键剥离（遗留 caller-supplied 字段不外泄）；
    嵌套 attempts/candidate_order 非 dict 条目置 None（不透传原始标量）。"""
    if not isinstance(summary, dict) or summary.get("v") != 1:
        return None
    out = {k: v for k, v in summary.items() if k in _POOL_SUMMARY_V1_KEYS}
    for key in ("first_attempted", "final_target"):
        target = out.get(key)
        if isinstance(target, dict):
            out[key] = {k: _cap_str(v) for k, v in target.items()
                        if k in _POOL_SUMMARY_TARGET_KEYS}
    attempts = out.get("attempts")
    if isinstance(attempts, list):
        out["attempts"] = [
            {k: _cap_str(v) for k, v in a.items()
             if k in _POOL_SUMMARY_ATTEMPT_KEYS}
            if isinstance(a, dict) else None for a in attempts]
    order = out.get("candidate_order")
    if isinstance(order, list):
        out["candidate_order"] = [
            {k: _cap_str(v) for k, v in o.items()
             if k in _POOL_SUMMARY_ORDER_KEYS}
            if isinstance(o, dict) else None for o in order]
    return out

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  route TEXT NOT NULL,
  model TEXT,
  upstream TEXT,
  status INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL,
  request_bytes INTEGER NOT NULL,
  response_bytes INTEGER NOT NULL,
  error TEXT,
  ttft_ms INTEGER,
  tokens_in INTEGER,
  tokens_in_cached INTEGER,
  tokens_out INTEGER
)
"""

# 有序迁移表：(目标 user_version, 待加列, 列类型)。ALTER 非幂等 → 执行前按 table_info 判列存在。
_MIGRATION_COLUMNS: list[tuple[int, str, str]] = [
    (2, "ttft_ms", "INTEGER"),
    (2, "tokens_in", "INTEGER"),
    (2, "tokens_in_cached", "INTEGER"),
    (2, "tokens_out", "INTEGER"),
    # v4（P2 D5）：审计列——命中（或尝试）的 key 名；401 无身份行为 NULL
    (4, "key_name", "TEXT"),
    # v5（块4 T5/N7）：pool_summary v1（JSON：动作表计数/目标身份/固定码，
    # C1 纪律无上游原文）——池请求一行一摘要
    (5, "pool_summary", "TEXT"),
    # v6（块10 O4 S6）：provider 归属列——云端转发的 provider 记账（直路
    # cloud 分支与池云候选 outcome 同面写入，S3 注入点同面顺手落）。存量行
    # NULL → 聚合面归 (unknown) 组（/api/metrics/providers）。
    (6, "provider", "TEXT"),
    # v7（0.1.41 T3/Q38-7）：记账 direction 枚举列——responses 面 native/
    # bridge 可辨（responses_native/responses_bridge），chat/anthropic 面
    # 写面值；未达传输的 responses 行与存量行 NULL（不造假值）。
    (7, "direction", "TEXT"),
]

# v3：窗口查询时间索引（终审 Important——/metrics 抓取在写锁内，全表 SCAN 实测
# 10 万行持锁 78ms 阻塞记账）。CREATE INDEX IF NOT EXISTS 幂等。
_MIGRATION_INDEXES: list[tuple[int, str]] = [
    (3, "CREATE INDEX IF NOT EXISTS idx_requests_ts ON requests(ts)"),
]


class RequestLog:
    SCHEMA_VERSION = 7

    def __init__(self, db_path: Path):
        # mode 0700：RequestLog 早于根布局初始化构造时父目录仍受控（正常流 data/ 已由
        # 布局层 0700 建好，此处只兜底）。
        db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._write_lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        with self._write_lock:
            self._conn.execute(_SCHEMA)
            self._migrate()
            self._conn.commit()
        # 加固（0.1.10 ③）：请求元数据账与 data/ 同隐私类——文件本体 0600
        # （sqlite 以 umask 落 0644；幂等，既有库二次打开自愈）。
        os.chmod(db_path, 0o600)

    def _migrate(self) -> None:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version >= self.SCHEMA_VERSION:
            return
        existing = {r[1] for r in self._conn.execute("PRAGMA table_info(requests)").fetchall()}
        # R-O4-4（块10 O4 S6）：迁移原子化——DDL 显式事务包裹，中途失败
        # 整体回滚（库不被半写：旧行/列/user_version 原样保留，fail-closed
        # 重开即收敛重迁移）。sqlite3 legacy 模式下 DDL 走 autocommit，
        # 逐条 ALTER 半途失败会留下已提交的半列——显式 BEGIN IMMEDIATE
        # 消除该窗口；PRAGMA user_version 同事务推进（库头写事务性回滚）。
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            for target, column, decltype in _MIGRATION_COLUMNS:
                if column not in existing:
                    self._conn.execute(f"ALTER TABLE requests ADD COLUMN {column} {decltype}")
            for target, stmt in _MIGRATION_INDEXES:
                self._conn.execute(stmt)
            self._conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
        except BaseException:
            self._conn.rollback()
            raise
        self._conn.commit()

    @staticmethod
    def _clamp_token(value) -> int:
        """token/TTFT 存储钳制：SQLite INTEGER 上限内、非负；越界取界、负值取 0，
        极端值不得丢整条请求行（终审 Important）。"""
        try:
            v = int(value)
        except (TypeError, ValueError):
            return 0
        if v < 0:
            return 0
        return min(v, 1 << 62)

    def record(self, route: str, model: str | None, upstream: str | None,
               status: int, duration_ms: int, request_bytes: int,
               response_bytes: int, error: str | None = None, *,
               ttft_ms: int | None = None, tokens_in: int = 0,
               tokens_in_cached: int = 0, tokens_out: int = 0,
               key_name: str | None = None,
               pool_summary: dict | None = None,
               provider: str | None = None,
               direction: str | None = None) -> None:
        with self._write_lock:
            cur = self._conn.execute(
                "INSERT INTO requests (ts, route, model, upstream, status, duration_ms, request_bytes, response_bytes, error,"
                " ttft_ms, tokens_in, tokens_in_cached, tokens_out, key_name, pool_summary, provider, direction) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (now_iso(), route, model, upstream, int(status), int(duration_ms),
                 int(request_bytes), int(response_bytes), error,
                 None if ttft_ms is None else self._clamp_token(ttft_ms),
                 self._clamp_token(tokens_in), self._clamp_token(tokens_in_cached),
                 self._clamp_token(tokens_out), key_name,
                 json.dumps(pool_summary, ensure_ascii=False)
                 if pool_summary is not None else None,
                 provider, direction),
            )
            if pool_summary is not None:
                # R3 · T-15：请求关联号回戳——摘要内 request_id = 行 id（同源
                # 跳转主键；同事务回写，落账原子）。
                stamped = dict(pool_summary)
                stamped["request_id"] = cur.lastrowid
                self._conn.execute(
                    "UPDATE requests SET pool_summary = ? WHERE rowid = ?",
                    (json.dumps(stamped, ensure_ascii=False), cur.lastrowid))
            self._conn.commit()

    def total(self) -> int:
        with self._write_lock:
            cur = self._conn.execute("SELECT COUNT(*) FROM requests")
            return int(cur.fetchone()[0])

    _ROW_COLS = ("ts", "route", "model", "upstream", "status", "duration_ms",
                 "request_bytes", "response_bytes", "error", "ttft_ms",
                 "tokens_in", "tokens_in_cached", "tokens_out", "key_name",
                 "pool_summary", "provider", "direction")

    @staticmethod
    def _row_to_dict(row) -> dict:
        """行 → 响应字典（recent/get 共用投影）：rowid 首列映射为 id（R3 ·
        T-15 关联号——摘要 request_id 与行主键同源）；pool_summary 走读取沿
        白名单投影（损坏置空 + 无内容日志计数，S3f 纪律不变）。"""
        d = dict(zip(("id",) + RequestLog._ROW_COLS, row))
        if d.get("pool_summary"):
            try:
                # S3e-3（安全评审六批 #4）+ S3f（七批 #1 类型化投影
                # fail-closed）：读取沿 v1 形白名单——遗留/漂移键在
                # 响应沿剥离；解析失败/形态越界（非 dict / v != 1 /
                # attempts 非法条目）→ 摘要位置置 None，不透传原始
                # 存储值（落盘迁移延窗记账）
                d["pool_summary"] = _pool_summary_read_shape(
                    json.loads(d["pool_summary"]))
            except ValueError:
                # S3f：损坏摘要不再原样透出——置空 + 无内容日志计数
                d["pool_summary"] = None
                _log.warning("pool_summary 损坏已置空（读取沿 fail-closed）")
        return d

    def recent(self, limit: int = 50) -> list[dict]:
        # ORDER BY rowid（非 id）：v0 夹具库经启动迁移无显式 id 列（迁移仅
        # ALTER 补列），rowid 对两种表形语义一致（T8 e2e 步 30 暴露的 0.1.8
        # 起潜伏缺陷——首列 PRIMARY KEY 库形 id≡rowid 别名，无 id 库形用隐式 rowid）。
        with self._write_lock:
            cur = self._conn.execute(
                "SELECT rowid, " + ", ".join(self._ROW_COLS) +
                " FROM requests ORDER BY rowid DESC LIMIT ?",
                (int(limit),),
            )
            return [self._row_to_dict(row) for row in cur.fetchall()]

    def get(self, request_id: int) -> dict | None:
        """R3 · T-15：单行详情（关联号=行 id）——/api/requests/<id> 数据源。
        同 recent 投影（白名单 + 损坏置空）；不存在返回 None。"""
        try:
            rid = int(request_id)
        except (TypeError, ValueError):
            return None
        with self._write_lock:
            cur = self._conn.execute(
                "SELECT rowid, " + ", ".join(self._ROW_COLS) +
                " FROM requests WHERE rowid = ?", (rid,))
            row = cur.fetchone()
        return self._row_to_dict(row) if row is not None else None

    def window_rows(self, from_ts: str | None) -> list[dict]:
        """按窗口起点取行（from_ts=None → 全历史），供 /api/metrics 聚合。"""
        with self._write_lock:
            if from_ts is None:
                cur = self._conn.execute(
                    "SELECT ts, model, status, duration_ms, ttft_ms, tokens_in, tokens_in_cached, tokens_out, error "
                    "FROM requests ORDER BY rowid ASC")
            else:
                cur = self._conn.execute(
                    "SELECT ts, model, status, duration_ms, ttft_ms, tokens_in, tokens_in_cached, tokens_out, error "
                    "FROM requests WHERE ts >= ? ORDER BY rowid ASC",
                    (_sql_cutoff(from_ts),))
            cols = ["ts", "model", "status", "duration_ms", "ttft_ms", "tokens_in", "tokens_in_cached", "tokens_out", "error"]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def window_stats(self, from_ts: str | None) -> dict:
        """/metrics 抓取快路径（终审 Important）：SQL 直聚，不物化全史行、
        不算不导出的分位数——形状与 aggregate_metrics 输出对齐（by_model 无分位字段）。"""
        with self._write_lock:
            where = "" if from_ts is None else "WHERE ts >= ?"
            params = () if from_ts is None else (_sql_cutoff(from_ts),)
            err = "CASE WHEN status >= 400 OR error IS NOT NULL THEN 1 ELSE 0 END"
            cur = self._conn.execute(
                "SELECT COUNT(*),"
                f" COALESCE(SUM({err}), 0),"
                " COALESCE(SUM(tokens_in), 0), COALESCE(SUM(tokens_in_cached), 0),"
                " COALESCE(SUM(tokens_out), 0),"
                " COALESCE(SUM(CASE WHEN status BETWEEN 200 AND 299 THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN status BETWEEN 400 AND 499 THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN status BETWEEN 500 AND 599 THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN status NOT BETWEEN 200 AND 599 THEN 1 ELSE 0 END), 0)"
                f" FROM requests {where}", params)
            (total, errors, tin, tic, tout, s2, s4, s5, sother) = cur.fetchone()
            cur = self._conn.execute(
                "SELECT model, COUNT(*),"
                f" COALESCE(SUM({err}), 0),"
                " COALESCE(SUM(tokens_in), 0), COALESCE(SUM(tokens_in_cached), 0),"
                " COALESCE(SUM(tokens_out), 0), COALESCE(SUM(duration_ms), 0)"
                f" FROM requests {where} GROUP BY model ORDER BY COUNT(*) DESC, model ASC", params)
            by_model = [{"model": m if m is not None else "(unknown)", "requests": n, "errors": e,
                         "tokens_in": ti, "tokens_in_cached": tic, "tokens_out": to,
                         "duration_sum_ms": d}
                        for (m, n, e, ti, tic, to, d) in cur.fetchall()]
            by_status = {"2xx": s2, "4xx": s4, "5xx": s5}
            if sother:
                by_status["other"] = sother  # 与 aggregate_metrics 同形：仅在出现时含 other 键
            return {
                "totals": {"requests": total, "errors": errors,
                           "error_rate": round(errors / total, 6) if total else 0.0,
                           "tokens_in": tin, "tokens_in_cached": tic, "tokens_out": tout},
                "by_model": by_model,
                "by_status": by_status,
            }

    def daily_series(self, days: int, *, now: float | None = None) -> list[dict]:
        """Q08 T1b（0.1.43，#1 收口）：本地时区自然日逐日序列——连续 days
        天（1..30），空日补 0，无身份标签（任何遥测权限形态可见，与 totals
        同权）。行桶按行 ts 的本地日期归置（fromisoformat→astimezone 本地）；
        cutoff=本地首日零点的 UTC 形（与存储轴同轴）。只读零副作用。"""
        days = max(1, min(int(days), 30))
        now_t = time.time() if now is None else now
        today = date.fromtimestamp(now_t)
        start_local = datetime.combine(today - timedelta(days=days - 1),
                                       datetime.min.time())
        cutoff = start_local.astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S+00:00")
        buckets: dict[str, dict] = {}
        for i in range(days):
            d = (today - timedelta(days=days - 1 - i)).isoformat()
            buckets[d] = {"date": d, "requests": 0, "errors": 0, "tokens_in": 0,
                          "tokens_in_cached": 0, "tokens_out": 0}
        with self._write_lock:
            cur = self._conn.execute(
                "SELECT ts, status, error, tokens_in, tokens_in_cached, tokens_out"
                " FROM requests WHERE ts >= ?", (cutoff,))
            for (ts, status, error, tin, tic, tout) in cur.fetchall():
                try:
                    d = datetime.fromisoformat(ts).astimezone().date().isoformat()
                except ValueError:
                    continue   # 畸形 ts 不炸序列（如实丢行）
                b = buckets.get(d)
                if b is None:
                    continue   # 时钟漂移落到窗外（如实丢弃）
                b["requests"] += 1
                if (status or 0) >= 400 or error:
                    b["errors"] += 1
                b["tokens_in"] += tin or 0
                b["tokens_in_cached"] += tic or 0
                b["tokens_out"] += tout or 0
        return [buckets[(today - timedelta(days=days - 1 - i)).isoformat()]
                for i in range(days)]

    # by_pool 窗读行上限（S3b-3，安全评审四批 #1 轻缓解）：行上限常量
    # POOL_ROWS_MAX（模块级）；本方法超限取最近 N 行 + truncated 标志，
    # 独立读连接重构延后（ledger 记账）。
    def window_pool_rows(self, from_ts: str | None) -> tuple[list[dict], bool]:
        """pool_summary 行窗读（块11 O5 缺口3 by_pool 数据源）：仅取池摘要
        非空行；pool_summary 解析为 dict，损坏行跳过（recent 同纪律，诊断面
        不炸）。与 by_model 的 window_rows 数据源分离（R-O5-6 双表独立）。

        S3b-3：行数上限 POOL_ROWS_MAX——超限按 rowid 取最近 N 行并返回
        truncated=True（诚实降级；恰 N 行经 LIMIT N+1 探测不误标）；出参
        保持 rowid ASC（时间序）。返回 (rows, truncated)。"""
        with self._write_lock:
            where = ("WHERE pool_summary IS NOT NULL" if from_ts is None
                     else "WHERE ts >= ? AND pool_summary IS NOT NULL")
            params = () if from_ts is None else (_sql_cutoff(from_ts),)
            cur = self._conn.execute(
                "SELECT pool_summary, duration_ms, ttft_ms, tokens_in, tokens_out "
                f"FROM requests {where} ORDER BY rowid DESC LIMIT ?",
                (*params, POOL_ROWS_MAX + 1))
            rows: list[dict] = []
            for ps, dur, ttft, tin, tout in cur.fetchall():
                try:
                    summary = json.loads(ps)
                except ValueError:
                    continue
                if not isinstance(summary, dict):
                    continue
                rows.append({"pool_summary": summary, "duration_ms": dur,
                             "ttft_ms": ttft, "tokens_in": tin,
                             "tokens_out": tout})
        truncated = len(rows) > POOL_ROWS_MAX
        if truncated:
            rows = rows[:POOL_ROWS_MAX]
        rows.reverse()  # rowid DESC 取最近 → 出参还原时间序（ASC）
        return rows, truncated

    def window_provider_stats(self, from_ts: str | None) -> list[dict]:
        """provider 归属聚合（块10 O4 S6）：/api/metrics/providers 窗口直聚
        （SQL 直聚不物化全史行——window_stats 同纪律）。provider 列 v6 起
        记账；存量行 NULL → (unknown) 组。429 计数单列（rate_limited）。"""
        with self._write_lock:
            where = "" if from_ts is None else "WHERE ts >= ?"
            params = () if from_ts is None else (_sql_cutoff(from_ts),)
            cur = self._conn.execute(
                "SELECT COALESCE(provider, '(unknown)'), COUNT(*),"
                " COALESCE(SUM(CASE WHEN status = 429 THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(tokens_in), 0), COALESCE(SUM(tokens_in_cached), 0),"
                " COALESCE(SUM(tokens_out), 0)"
                f" FROM requests {where} GROUP BY provider"
                " ORDER BY COUNT(*) DESC, 1 ASC", params)
            cols = ["provider", "requests", "rate_limited", "tokens_in",
                    "tokens_in_cached", "tokens_out"]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
