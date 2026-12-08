// ustar name/prefix 拆分（确定性重 pack 的纯函数，见 build-product.mjs）。
// ustar 头：name ≤100 字节、prefix ≤155 字节、拆分点必须在「/」上，读方按
// prefix + "/" + name 还原。返回 {prefix, name}（prefix 为空串表示不拆），
// 无合法切点返回 null（调用方负责 fail）。
// 修复（0.1.9 发布链）：旧实现 lastIndexOf("/", len-100) 只在 [0, len-100]
// 窗口内找切点，窗口外存在合法切点时误报「路径过长」——现自串尾向前回退，
// 取最后一条满足 name ≤100 且 prefix ≤155 的边界；回退只会使 name 变长，
// 故一旦 prefix 进入限内而 name 超限即可判定无解。
// 注：与旧实现一致按 JS 字符长度计（本包路径为 ASCII）；非 ASCII 路径的
// 字节长度上界由白名单审计与包内容约束兜底，不在本函数扩面。
export function ustarSplit(rel) {
  if (rel.length <= 100) return { prefix: "", name: rel };
  let cut = rel.lastIndexOf("/");
  while (cut > 155) cut = rel.lastIndexOf("/", cut - 1);
  if (cut <= 0 || rel.length - cut - 1 > 100) return null;
  return { prefix: rel.slice(0, cut), name: rel.slice(cut + 1) };
}
