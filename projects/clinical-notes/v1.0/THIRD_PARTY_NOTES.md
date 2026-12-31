# GitHub 调研、许可与本地化说明

调研时间：2026-11-24。

本轮只借鉴公开项目的工程思想和接口边界，没有复制其源代码、模型权重或受限数据。新增代码是独立的 Python 标准库实现。

## v0.7 中医药权威资源

- `TCM-CACM-52`：三学会52个中西医结合诊疗方案。只编目标题和抽取与练习病例相关的短条目；原PDF不进入算法包。
- `TCM-NHC-2024`：综合医院中医药工作指南（2024版）。只保留中西医协同、病历、会诊、护理和质量安全的短摘要。
- `TCM-WHO-ACU`：WHO针灸实践基准，CC BY-NC-SA 3.0 IGO。只保留安全和禁忌边界。
- `TCM-WHO-CPLBP`：WHO慢性原发性腰痛指南，CC BY-NC-SA 3.0 IGO。只使用公开推荐表中的推荐方向、条件和证据确定性。

详细字段、版本、URL、哈希和权利状态见 `tcm_resources/sources.json`；可携带引用快照见同目录 `CITATIONS.md`。

## v0.8 现代医学资源

- `MED-NHC-RECORD-2010`：《病历书写基本规范》，用于首次病程记录结构和质量底线。
- 三学会五个相关指南的现代诊断与处理部分用于现代医学短条目，原PDF不打包。
- WHO成人慢性原发性腰痛指南只使用公开推荐表。
- 详细登记见 `medical_resources/sources.json`。

## v1.0 现代医学补充

- `MED-CAP-2018`：《成人社区获得性肺炎基层诊疗指南（2018年）》，补充诊断标准、鉴别诊断、严重程度和转诊评估。
- 采用临沂市卫生健康委员会官网公开转载页面作为可访问来源，并登记期刊 DOI；原刊未显示统一开放再分发许可，因此只保存短结构化摘要，不打包原文。
- 详细登记见 `medical_resources/sources.json`；引用见 `CITATIONS.md`。

## OpenMed

- 引用编号：`[CIT-001]`、`[CIT-002]`、`[CIT-003]`。
- 仓库：https://github.com/maziyarpanahi/openmed
- 许可证：Apache License 2.0。
- 本轮参考的公开材料：
  - `skills/summarizing-clinical-notes/SKILL.md`：先去标识、逐条引用来源跨度、拒绝无来源声明。
  - `skills/enforcing-nophi-logging/SKILL.md`：日志只保留类别、计数、偏移和哈希，不记录原始 PHI。
  - `skills/deidentifying-clinical-text/SKILL.md`：去标识应经过验证，正则只能覆盖高置信度结构化标识符。
  - `docs/clinical/timeline-buckets.md`：否定、主体和历史/近期/假设时间应分开保留。
- 本地化：
  - `privacy_guard.py` 自行实现少量中文高置信度标识符规则和结构化汇总。
  - `claim_ledger.py` 自行实现声明、事实、知识和原文跨度账本。
  - 未安装 OpenMed、未下载其模型、未使用其数据，也不声称达到其模型能力。

## CBLUE / ChineseBLUE

- 引用编号：`[CIT-004]`。
- 仓库：https://github.com/tinglion/CBLUE_chip24
- 参考价值：中文医疗实体识别、关系抽取、诊断归一化和格式检查的任务设计。
- 本轮未使用其数据集、预训练模型、代码或标签。原页面不足以单独确认所有数据与模型的再分发条件，因此不纳入算法包。

## 中文 BM25 工程思路

- 引用编号：`[CIT-005]`。
- 参考页面：https://github.com/waitpersistence/ai-agent-book
- 可借鉴点：中文无分词依赖时，可用字符单/双/三字形构造词表进行本地 BM25。
- 本地化：v0.4 已独立实现二元组和三元组筛选；本轮未复制该仓库代码。

## 使用边界

- 规则和账本通过测试不等于匿名化完成或医学正确。
- 任何外部项目的新版本、模型、数据集和许可证都可能变化，正式提交前须重新核验。
- 若后续直接复制或修改 Apache-2.0 等代码，还需按对应许可证附带版权、许可证文本和修改说明。
