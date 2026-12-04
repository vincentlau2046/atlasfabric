/** 链路树视图（P2 槽位11 段2；legacy treeHtml :121-189 React 化）。
 * 每行完整链「:8999 ── fabric-<角色> ── <候选链：每候选五态灯+名>」+ 态徽标；
 * 四角色固定序 + 额外池追加其后不隐藏（R3）。tier1-only 是「运营窗口只显示
 * 一个模型」的根因 —— 全候选链呈现。有事件的行可点（行内诊断）。 */
import type {
  ModelPoolDef,
  PoolEvent,
  RuntimePool,
} from "./poolLogic";
import {
  candDotClass,
  candidateTarget,
  linkState,
  poolOrder,
} from "./poolLogic";

function TreeDot(props: { rt: import("./poolLogic").PoolRuntimeCandidate | undefined }) {
  return <span className={`mp-dot ${candDotClass(props.rt)}`} />;
}

export function PoolTree(props: {
  def: { revision: number; pools: Record<string, ModelPoolDef> };
  runtime: Record<string, RuntimePool> | null;
  events: Record<string, PoolEvent[]> | null;
  timelineOpen: Record<string, boolean>;
  onToggleTimeline: (pool: string) => void;
}) {
  const { def, runtime, events, timelineOpen, onToggleTimeline } = props;
  const pools = def.pools || {};
  const rtPools = runtime || {};
  const order = poolOrder(pools);
  const rows: React.ReactNode[] = [];
  for (const name of order) {
    const poolDef = pools[name];
    const rtPool = rtPools[name];
    const ls = linkState(poolDef, rtPool);
    const cands = ((poolDef && poolDef.candidates) || []).slice()
      .sort((a, b) => (a.priority || 0) - (b.priority || 0));
    const rtById: Record<string, import("./poolLogic").PoolRuntimeCandidate> = {};
    for (const rc of (rtPool || { candidates: [] }).candidates) rtById[rc.id] = rc;
    let leaf: React.ReactNode;
    if (!cands.length) {
      leaf = <span className="mp-tree-leaf">—</span>;
    } else {
      leaf = (
        <span className="mp-tree-cands">
          {cands.map((c) => {
            const rt = rtById[c.id];
            const off = !rt || !rt.active;
            return (
              <span key={c.id} className={`mp-tree-cand${off ? " mp-tree-cand-dim" : ""}`}>
                <TreeDot rt={rt} />
                {candidateTarget(c)}
              </span>
            );
          })}
        </span>
      );
    }
    const evs = (events && events[name]) || [];
    const hasEvs = evs.length > 0;
    rows.push(
      <div
        key={name}
        className={`mp-tree-row${hasEvs ? " mp-tree-row-diag" : ""}`}
        data-mp-tree-pool={name}
        title={hasEvs ? "点击查看故障时间线" : undefined}
        onClick={hasEvs ? () => onToggleTimeline(name) : undefined}
      >
        <span className="mp-tree-port">:8999</span>
        <span className={`mp-link mp-link-${ls.cls}`} />
        <span className="mp-tree-role">fabric-{name}</span>
        <span className={`mp-link mp-link-${ls.cls}`} />
        {leaf}
        <span className={`mp-tree-state mp-tree-state-${ls.cls}`}>{ls.label}</span>
      </div>,
    );
    // T5：展开态在树行下渲染轴（行内诊断不跳转卡片区）
    if (hasEvs && timelineOpen[name]) {
      rows.push(
        <div key={`${name}-tl`} className="mp-tl mp-tree-tl" data-mp-tree-tl={name}>
          <TimelineDots events={evs} />
        </div>,
      );
    }
  }
  return <div className="mp-tree">{rows}</div>;
}

/** 时间轴事件点（legacy timelineDots :557-569）：30min 窗新在右；title 原生气泡。 */
export function TimelineDots(props: { events: PoolEvent[] }) {
  return (
    <>
      {props.events.map((e, i) => {
        const age = typeof e.age_s === "number" && Number.isFinite(e.age_s) ? e.age_s : 1800;
        const left = Math.max(0, Math.min(100, (1 - age / 1800) * 100));
        const title = `${e.type || ""} · ${e.target || ""}${e.reason ? ` · ${e.reason}` : ""} · ${Math.round(age)}s 前`;
        return (
          <span
            key={`${e.wall_ts}-${e.candidate_id}-${i}`}
            className={`mp-tl-dot mp-tl-${e.type || "cooldown"}`}
            style={{ left: `${left.toFixed(1)}%` }}
            title={title}
          />
        );
      })}
    </>
  );
}
