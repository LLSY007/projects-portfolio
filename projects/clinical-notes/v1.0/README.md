# 临床智录 v1.0 算法包

住院首次病程记录智能生成。系统以患者原始资料为事实边界，以固定版本医学知识为依据，生成可追溯、需医生审核的病例特点、拟诊讨论和诊疗计划草稿。中医药协同模块独立运行，不改变正式输出 Schema。

本版本完成 v0.8 的提交前独立审查、证据压力测试、检索留出验证、知识来源审计、中医药安全回归和正式 CLI 失败处理。它不是临床系统，也不代表真实 Qwen、医学专家或比赛评分已经验证。

## 正式运行

Python 3.11，无第三方运行依赖。

```sh
python main.py
```

程序从 `main.py` 同目录读取：

- `input.json`：赛方输入病例数组。
- `.env`：正式字段仅 `MODEL_NAME`、`ENDPOINT`。
- 输出 `output.json`、`run_log.json`；另有 `output.review_bundles.json` 供本地审查，不参与正式结果判定。

兼容显式路径调用：

```sh
python main.py --input input.json --output output.json
```

如果评测环境已设置同名环境变量，程序不会用 `.env` 覆盖。请求只发送：

```json
{"model":"...","messages":[],"stream":false}
```

程序不要求 API Key，不读取或发送 `Authorization`，不访问赛方端点之外的网络资源，不使用预制病历或内置假模型回退。

## 输入输出

输入病例保留 `case_id`、`record_cutoff`、`sources[].source_id`、`sources[].content`。可选历史字段 `knowledge` 仅用于兼容旧测试。

输出保持病例数量、顺序和 `case_id`。单例失败保留：

```json
{"case_id":"...","status":"failed","medical_record":null,"error":{"code":"...","message":"..."}}
```

成功记录的 `medical_record` 只含：

- `case_features`
- `diagnostic_discussion`
- `plan`
- `evidence`
- `review_items`

`evidence` 只写逐字来源引文，`kind` 为 `fact` 或 `inference`。正式结果文件不混入 Markdown、日志或运行说明。

退出码：`0` 任务完成，`1` 写文件失败，`2` 配置或输入错误。

## 处理流程

```text
读取 input.json 和 .env
→ 截止点与来源结构检查
→ 隐私预检
→ 用户提供知识 + 固定版本现代医学知识检索
→ 单次核心模型调用
→ 严格 JSON 合同
→ 患者当前事实/否定/截止点/诊断语义检查
→ 证据账本与临床问题矩阵
→ 中医药 auto 规则适配
→ 中医药追加内容最终统一安全审查
→ output.json + review bundle + run_log.json
```

每个成功路径病例默认 1 次模型调用；中医药模块不增加模型调用。输入错误、隐私阻断和本地前置失败不调用模型。没有自动重试。

## v1.0 关键修复

- 知识条目出现病名不再被当作患者诊断证据。
- 家族史、既往史和已治愈事件不进入本次患者诊断支持。
- “疾病？待查”只有在诊断本身保留疑诊措辞时才能作为草稿支持。
- 诊断、计划、待核事项中的截止点后日期均被阻断。
- 检索查询过滤就近否定的已知症状，禁忌证中的疾病名不当作正向命中。
- 低分和相对低分医学知识不填满提示词；最多保留 3 条高分现代医学条目。
- 中医药自动触发只使用患者当前阳性事实和经当前阳性事实支持的诊断。
- 中医药追加后必须重过 Schema、剂量/路线/操作、重复计划、急症优先和医生复核检查。
- 正式 CLI 移除 API Key、温度、种子和任意额外参数注入。
- HTTP 超时、不可达、非法 JSON、空响应、协议不支持、服务错误和限流分别记录明确错误码。
- 单例失败不阻断后续病例。

## 知识资源

现代医学：

- 11 条主动知识，9 份来源。
- 覆盖病历规范、社区获得性肺炎、哮喘、耐药肺结核、PCI/CABG术后心绞痛、萎缩性胃炎癌前病变、脑梗死康复、慢性腰痛、用药安全及急危重症。
- 每条均登记适用范围、诊断依据、鉴别、检查/处理原则、禁忌和来源定位。

中医药：

- 12 条主动知识，9 份来源。
- 五类：中医辨证、中西医结合、非药物疗法、中药安全、康复护理。
- 三学会 52 个方案只保留目录元数据，不等同于 52 条可检索知识。

逐条审计结果见 `experiments/knowledge_audit_results.json`。CACM 公开指南采用 `public_reference_only`，WHO 资料为 `CC-BY-NC-SA-3.0-IGO`；本包不复制原指南全文。

## 检索验证

实现为中文 2/3-gram BM25、医学同义词、标题/登记锚点加权、否定过滤、负向语境抑制和相对分数门控。

v1.0 独立留出合成查询共 13 条：

- baseline：Recall@5 `0.9231`，Precision@5 `0.8385`，MRR `0.90`。
- 同义词增强：Recall@5 `1.0000`，Precision@5 `0.7692`，MRR `0.95`。

这些是人工合成检索指标，不是真实医学准确率。错误与误召回样例保存在 `experiments/retrieval_v1_results.json`。

## 测试

全量 Python 3.11 离线测试：

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest -q \
  strict_generation.py test_main.py test_semantic_guard.py \
  test_medical_knowledge.py test_knowledge_retriever.py \
  test_privacy_guard.py test_claim_ledger.py test_prompt_bundle.py \
  test_tcm_engine.py test_tcm_modes.py test_retrieval_eval.py \
  test_clinical_problem_matrix.py test_v1_evidence_stress.py \
  test_v1_tcm_safety.py test_v1_cli_contract.py test_v1_knowledge_audit.py
```

完整验收记录见 `docs/v1.0_验收报告.md`。本轮冻结记录为 111 项测试通过；最终ZIP解压后需再次复跑。

## 合成验收病例

`examples/run_v1_acceptance_demo.py` 使用本地假 Qwen HTTP 服务，经正式 CLI 生成：

- `examples/v1_acceptance_output.json`
- `examples/v1_acceptance_output.review_bundles.json`
- `examples/v1_acceptance_run_log.json`
- `examples/v1_acceptance_evidence_map.json`

所有文件明确标为 `local_mock_http_fixture`，不是 Qwen 真实输出。可直接交给非编程人员查看的说明在 `docs/队长产品验收材料.md`。

## 工作台

双击 `ui/review_workbench_standalone.html` 离线打开，或用本地静态服务器加载。页面顶部“加载内置审核包”显示 v1.0 合成病例；也可导入 `*.review_bundles.json`。页面展示患者资料、生成病历、临床问题、证据、来源、中医药候选、安全核对、质检和运行状态。

页面只读本地 JSON，不上传文件，不调用外部服务。

## 当前边界

以下事项未验证：

- 赛方内网 Qwen 的模型名、端点、响应兼容性、参数、限流和调用预算。
- 正式病例上的事实准确率、临床质量、漏诊风险和医生修改量。
- 真实医学专家评价、比赛评分和提交通道回执。
- 官方队伍编号/名称及由此决定的正式 ZIP 文件名。
- 官方结果包 `results.json`/`output.json` 最终命名是否与赛题附件内部表述一致。

本版本不能替代医生审核，不用于真实诊疗决定。不得把本地夹具、合成检索指标或规则通过率描述成真实模型表现或医疗准确率。
