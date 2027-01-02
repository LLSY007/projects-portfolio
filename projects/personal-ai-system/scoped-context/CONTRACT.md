# 快照与切片契约 1.0

输入是 UTF-8 JSON 文件（最多 1 MiB，512 条）；命令行 pin 是整文件**原始字节**的 SHA-256，从独立可信渠道取得，不能用未受信来源自己给的 pin。在 Windows 也应保留样例原字节，故仓库对样例 JSON 禁用行尾转换。

根对象只有 schema（context-snapshot/1）与 records。每条必须精确具备 id、key、layer、scope、state、source_id、excerpt、excerpt_sha256。标识符为小写 ASCII 字母开头、后跟小写字母/数字/连字符，总长 ≤48。id 全局唯一。L0–L3 对应 0–3 段 scope。只有指定 scope 及其祖先可见；不会读取兄弟或后代。global 表示仅根层。excerpt 是非空摘录（最多 8192 字符），excerpt_sha256 仅绑定此摘录的 UTF-8 原字节，不证明全文、身份或现实真实性。不得使用真实隐私资料制作公开样例。

用户每次指定 1–16 个 key。候选 candidate 不参与决策。没有有效记录是 not_available；多条非候选匹配同 key（即使二者一致），或唯一记录是 revoked / unknown / conflict，均列 needs_review，不输出值。唯一 approved 才进入 selected，重复 key 请求去重。按 key 固定排序。优先安全而非自动处理覆盖和重名。来源标识由输入者事先脱敏。

输出 schema=context-slice/1，包括 scope、selected、needs_review、not_available、status、auto_inject。selected 只含 key、id、layer、scope、source_id、excerpt_sha256，显式开启后才附 quoted_data。退出 0=全部找到（仍待宿主判断），1=部分或全部缺失/冲突，2=拒读、输入或完整性错误（stdout 为空）。这不是对接 M10 的逐字兼容 API，也不依赖 M10；如需对接，另做自有上游导出器。适用小型已授权本地快照；没有用户身份验证、租户隔离、自动持久化、整库爬取，不能作为服务端授权屏障。