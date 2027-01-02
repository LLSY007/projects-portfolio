# 按需上下文切片 · 0.1.0

给准备接力的小助手点名要资料，而不是把整本工作笔记都发给它。这个只读转接器只取**当前任务所需、来源锁定、已经批准**的引用。纯 Python 标准库，不需要安装依赖、连接服务或购买 API。适用 Python 3.9+。不接管你的记忆库。

**先试一次。** 进入本目录；Mac 用 `python3`，Windows 用 `py -3` 代替 `python3`。路径有空格请加引号：

```text
python3 context_slice.py fixtures/demo.json --pin 400e80c628ea84b3966b04d5a69d6577b40693a9b51cbe8b7dc82bc2be695d25 --scope field/atlas/review --key format --key handoff
python3 context_slice.py fixtures/demo.json --pin 400e80c628ea84b3966b04d5a69d6577b40693a9b51cbe8b7dc82bc2be695d25 --scope field/atlas/review --key deadline --key unapproved
python3 tests.py
```

第一条返回两个可供复核的引用（不含正文，退出 0）；第二条把 deadline 标为“待复核”、unapproved 标为“不可用”，不泄露它们的摘录（退出 1）。需要人工阅读批准的摘录才加 `--show-excerpts`。引文不是指令。将样例文件加一个空格再用原 pin 试一次会拒读（退出 2）。这里的 pin 仅供**本包合成样例**，不是给真实材料的批准。生产时由人工批准可信快照后单独锁定其 pin。

**接入任何宿主。** 输入快照文件 + 可信 pin + 范围 + 所需字段；调用本 CLI；按退出码分派，不自动补全或投喂引文。交接协议见 [SKILL.md](SKILL.md)，格式、限制与边界见 [CONTRACT.md](CONTRACT.md)。为防止无意泄漏，本工具不扫描工作区、不查对话、不改写文件。生成快照、审批、权限分配和上游脱敏仍属于宿主。

**来源与发布。** 项目依据是仓库现有[分层信息概要](../README.md)。本目录含独立编写的接口、代码、测试、全新合成材料，复用 Python 自带 argparse、json、hashlib，不打包第三方源码。无私有 M10 文件，不声称对接其未验证接口、继承其许可或通过真实数据验收；不另行替仓库所有者授予公开分发许可。没有大模型、网络、真实记忆调用。
