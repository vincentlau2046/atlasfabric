'use strict';
// U2 drive 驱动器（T-05 监督服务可测内核；AC-05 本体逻辑）。
// 语义：handler 在源态运行，成功即迁移（状态名=该步完成标记）；
// 非致命失败按状态分派：prepared→failed_precheck；rehearsed/draining→cancelled
// （旧服务恢复接入）；backed_up/switching→rolling_back（D2 受控回退）；
// rolling_back handler 失败→recovery_required（仅回退一次）。
// fatal 错误（err.fatal=进程死亡/断电模拟）原样冒泡——状态停在最后持久边界，
// 重启 drive 从该边界续办（已完成步零重放；handler 幂等核对属 T-06 职责）。
// verifying→committed 无 handler：本地硬检查通过即原子落盘决定（不可逆点）。
// terminal 再 drive=幂等空转。

const { loadJob } = require('./upgrade-jobs.cjs');
const { transition, TRANSITIONS } = require('./upgrade-executor.cjs');

function drive(jobsDir, jobId, handlers, now = Date.now()) {
  for (;;) {
    const job = loadJob(jobsDir, jobId);
    if ((TRANSITIONS[job.state] ?? []).length === 0) return job; // 终态幂等空转
    const step = (to, fn) => {
      const outcome = fn();
      transition(jobsDir, jobId, to, `handler:${outcome}`, now);
    };
    try {
      switch (job.state) {
        case 'prepared':
          step('rehearsed', handlers.rehearse);
          break;
        case 'rehearsed':
          // 排空开始=进入 draining 相（状态图：draining 含排空+备份两动作，
          // 相内失败→cancelled 恢复旧服务）；边界先持久化
          transition(jobsDir, jobId, 'draining', '进入排空', now);
          break;
        case 'draining':
          // 相内序：排空→备份；双成功 → backed_up（图：排空与备份通过）
          handlers.drain();
          handlers.backup();
          transition(jobsDir, jobId, 'backed_up', '排空与备份通过', now);
          break;
        case 'backed_up':
          // 进入切换=边界先持久化（switch handler 在 switching 态运行，
          // 失败→rolling_back 合法迁移）
          transition(jobsDir, jobId, 'switching', '进入切换', now);
          break;
        case 'switching':
          step('verifying', handlers.switch);
          break;
        case 'verifying':
          step('committed', handlers.verify);
          break;
        case 'committed':
          step('succeeded', handlers.finalize);
          break;
        case 'rolling_back':
          try {
            step('rolled_back', handlers.rollback);
          } catch (e) {
            transition(jobsDir, jobId, 'recovery_required', `rollback 失败：${e.message}`, now);
          }
          break;
        default:
          return job; // failed_precheck/cancelled/rolled_back/recovery_required=终态
      }
    } catch (e) {
      if (e.fatal) throw e; // 进程死亡模拟/真实致命：状态停在最后持久边界
      const s = job.state;
      if (s === 'prepared') {
        transition(jobsDir, jobId, 'failed_precheck', `precheck 失败：${e.message}`, now);
      } else if (s === 'rehearsed' || s === 'draining') {
        if (typeof handlers.cancel === 'function') {
          try { handlers.cancel(); } catch { /* 尽力退出维护 */ }
        }
        transition(jobsDir, jobId, 'cancelled', `排空/备份失败：${e.message}`, now);
      } else if (s === 'backed_up' || s === 'switching' || s === 'verifying') {
        transition(jobsDir, jobId, 'rolling_back', `切换/验证失败：${e.message}`, now);
      } else {
        throw e; // committed/verifying/rolling_back 等态的失败如实浮出
      }
    }
  }
}

module.exports = { drive };
