/** AF 网关访问密钥客户端（块1 T1 契约修正）。
 * GET /admin/keys 是脱敏读：服务端剥离 key/key_digest（安全评审 #3——识别摘要
 * 不出 HTTP 面），条目只出 id/ref + 安全元数据（name/created_at 可选）。
 * 写路径一律走 /admin/security/* 意图端点（见 api/security.ts）：新增（服务端
 * 生成、一次性回显）、吊销（按 id）。明文不进浏览器数据层：本模块不再提供
 * putKeys 全量替换（脱敏列表无法重建原秘密，旧流程即审计 B5 死结），
 * 也不再提供 maskKey（无明文可掩，掩码列由安全元数据展示取代）。 */
import { apiFetch } from "../client";

export interface RedactedKeyEntry {
  id: string;
  ref: string;
  name?: string;
  created_at?: string;
}

export interface KeysView {
  revision: number;
  keys: RedactedKeyEntry[];
}

export async function fetchKeysView(): Promise<KeysView> {
  const { data } = await apiFetch<KeysView>("/admin/keys");
  return data;
}
