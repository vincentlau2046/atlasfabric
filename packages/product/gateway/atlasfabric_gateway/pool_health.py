"""R1 · T-10（FR-10）——统一健康投影（只读，同一观察时点一次性派生）。

状态优先级表（phase-2 R1）：已停用 > 冷却 > 可试探 > 异常 > 健康 > 未知。
每候选：{state, scope, reason_code, evidence, observed_at, last_success_at,
remaining_ms, probe_in_flight}；未知时间 null。准入仍由 select_pool 决定，
本投影零写权限（反复读取不改写任何状态——AC-10/AC-11 托底）。
scope 语义：endpoint=端点键冷却（401/403/熔断，连坐同端点全部模型）；
target=目标键隔离（404，仅该物理模型）。多重冷却以全部解除为可试探前提，
scope 展示剩余更长的键。
"""

from __future__ import annotations


def derive_candidate_health(cand: dict, evidence: dict, *,
                            now: float, wall: float,
                            accounts: dict | None = None) -> dict:
    """单候选健康投影。evidence = CooldownStore.evidence_snapshot() 输出；
    now=单调观察时点，wall=墙钟观察时点（observed_at）。
    accounts={total, cooled}（OAuth 账号域证据，可选——账号级 429 冷却按账号
    记录，不改变候选状态：准入仍由 select_pool 决定，账号面仅作证据附注）。"""
    fp = cand.get("fingerprint")
    tg = cand.get("target_fingerprint")
    keys = [k for k in (fp, tg) if k and k in evidence]
    evs = [evidence[k] for k in keys]

    def ev(field):
        return evs[0][field] if len(evs) == 1 else (
            max((e[field] for e in evs if e[field] is not None), default=None)
            if field.startswith("last_failure") or field == "until_mono"
            else max((e[field] for e in evs if e[field] is not None), default=None))

    base = {
        "scope": None,
        "reason_code": None,
        "evidence": None,
        "observed_at": wall,
        "last_success_at": max((e["last_success_at"] for e in evs
                                if e["last_success_at"] is not None), default=None),
        "remaining_ms": 0,
        "probe_in_flight": any(e["probe_in_flight"] for e in evs),
    }

    if cand.get("enabled") is False:
        return {**base, "state": "disabled", "reason_code": "candidate_disabled"}

    cooling = [(k, e) for k, e in zip(keys, evs)
               if e["until_mono"] is not None and e["remaining_ms"] > 0]
    if cooling:
        # 多重冷却：剩余更长的键决定 scope 与 remaining（全部解除才可试探）
        key, e = max(cooling, key=lambda kv: kv[1]["remaining_ms"])
        scope = "target" if key == tg else "endpoint"
        kinds = sorted({e["last_failure_kind"] for e in evs
                        if e["last_failure_kind"]})
        return {**base, "state": "cooling", "scope": scope,
                "reason_code": "cooldown_active",
                "evidence": {"keys": sorted({("target" if k == tg else "endpoint")
                                             for k, _ in cooling}),
                             "failure_kinds": kinds},
                "remaining_ms": int(max(e["remaining_ms"] for _, e in cooling))}

    expired = any(e["until_mono"] is not None and e["remaining_ms"] == 0
                  for e in evs)
    if base["probe_in_flight"] or expired:
        # 曾冷却且已到期（无其他阻断）→ 可试探；探测在途注明试探中
        return {**base, "state": "probe_eligible", "scope": None,
                "reason_code": "cooldown_expired"}

    # 未冷却：看最近证据（同键最近的失败/成功谁更新谁说了算）
    last_fail = max((e["last_failure_mono"] for e in evs
                     if e["last_failure_mono"] is not None), default=None)
    last_ok = max((e["last_success_mono"] for e in evs
                   if e["last_success_mono"] is not None), default=None)
    if last_fail is not None and (last_ok is None or last_fail > last_ok):
        kind = max(evs, key=lambda e: (e["last_failure_mono"] is not None,
                                       e["last_failure_mono"] or 0))["last_failure_kind"]
        result = {**base, "state": "unhealthy", "scope": None,
                  "reason_code": "recent_failure",
                  "evidence": {"failure_kind": kind}}
        if accounts is not None:
            result["evidence"]["accounts"] = accounts
        return result
    if last_ok is not None:
        result = {**base, "state": "healthy", "scope": None,
                  "reason_code": "recent_success"}
        if accounts is not None:
            result["evidence"] = {"accounts": accounts}
        return result
    return {**base, "state": "unknown", "scope": None, "reason_code": None}
