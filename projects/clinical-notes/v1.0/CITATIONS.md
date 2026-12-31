# v1.0 外部引用与项目约束

本文件是 v0.6 内的可携带快照；项目根目录 `../CITATIONS.md` 是主清单。

| 编号 | 来源 | 许可证/状态 | 本项目用途 | 代码或数据复制 |
|---|---|---|---|---|
| `CIT-001` | [OpenMed](https://github.com/maziyarpanahi/openmed) | Apache-2.0 | 借鉴先去标识、结构化非 PHI 日志、来源跨度 | 未复制源码、模型或数据 |
| `CIT-002` | [OpenMed Clinical Note Summarization Skill](https://github.com/maziyarpanahi/openmed/blob/576520381df7500adf4dd42aa3967f44c7096e8a/skills/summarizing-clinical-notes/SKILL.md) | Apache-2.0 | 每个实际声明必须有可定位来源 | 未复制代码 |
| `CIT-003` | [OpenMed No-PHI Logging Skill](https://github.com/maziyarpanahi/openmed/blob/4a3b5899d8f64aef8cffd3178f566750a0a80a72/skills/enforcing-nophi-logging/SKILL.md) | Apache-2.0 | 日志只保留类别、数量和结构化信息 | 未复制代码 |
| `CIT-004` | [CBLUE](https://github.com/tinglion/CBLUE_chip24) | 数据/模型再分发条件未充分确认 | 任务边界参考 | 未使用数据、代码或模型 |
| `CIT-005` | [ai-agent-book offline_retriever](https://github.com/waitpersistence/ai-agent-book/blob/main/chapter3/agentic-rag/offline_retriever.py) | 未直接复用 | 中文字符 n-gram BM25 思路 | 未复制代码 |
| `REQ-001` | 用户当前明确要求 | 项目约束 | 不改变框架、独立模块、提示词分离、大版本 Git、引用单独标识 | 不适用 |
| `TCM-CACM-52` | [三学会52个中西医结合诊疗方案](https://www.cacm.org.cn/2023/05/31/23420/) | 公开供借鉴；统一再分发许可未声明 | 52项目录和5项病例相关短条目 | 原PDF不打包 |
| `TCM-NHC-2024` | [综合医院中医药工作指南（2024版）](https://www.nhc.gov.cn/yzygj/c100068/202409/67ab78c0d8a4466fb8611fd4b0ab23c8.shtml) | 公开行政文件 | 中西医协同、会诊、病历和护理质量 | 只保留短摘要 |
| `TCM-WHO-ACU` | [WHO针灸实践基准](https://www.who.int/publications/i/item/978-92-4-001688-0) | CC BY-NC-SA 3.0 IGO | 知情同意、感染控制、禁忌证 | 短摘要 |
| `TCM-WHO-CPLBP` | [WHO慢性原发性腰痛推荐表](https://www.ncbi.nlm.nih.gov/books/NBK599210/table/fm-ch2.tab1/) | CC BY-NC-SA 3.0 IGO | 腰痛针刺辅助推荐 | 短摘要 |
| `MED-NHC-RECORD-2010` | [病历书写基本规范](https://www.nhc.gov.cn/wjw/gfxwj/201002/79d42b9c8b3f47ee91000d31de116784.shtml) | 公开行政文件 | 首次病程三部分和病历质量底线 | 只保留短规则 |
| `MED-CAP-2018` | [成人社区获得性肺炎基层诊疗指南（2018年）](https://wsjsw.linyi.gov.cn/info/1615/25616.htm) | 官网公开转载；原刊统一再分发许可未确认 | 肺炎诊断、鉴别、严重程度和转诊 | 只保留短结构化摘要，不打包原文 |

外部项目的名称、数据和模型许可可能变化；正式答辩或提交前需再次核验。若以后直接复用外部代码，应按对应许可证附带版权、许可证文本和修改说明。
