// W1 · T-21（phase-4 页面状态契约，0.1.60）：迟到响应序号闸——每次读取绑定
// 递增序号，只有当前序号可更新页面（**含错误与 finally**）；取消旧请求后仍
// 验证序号。纯函数面，取数侧在 await 前取号、写回前闸检。
export interface SequenceGate {
  /** 取下一个序号（发起读取时调用）并声明其为当前 */
  next(): number;
  /** 该序号是否仍是当前（写回/错误/finally 分支前都必须闸检） */
  isCurrent(seq: number): boolean;
}

export function createSequenceGate(): SequenceGate {
  let current = 0;
  return {
    next() {
      current += 1;
      return current;
    },
    isCurrent(seq: number) {
      return seq === current;
    },
  };
}
