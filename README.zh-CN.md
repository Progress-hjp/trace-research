# TraceResearch

**一个以证据为先的研究 Agent 循环：计划 → 起草 → 审计 → 修复。**

TraceResearch 是一个小型、可检查的研究 Agent：它把语言模型放进一个确定性的验证门槛中。给定研究问题和冻结的来源快照后，它会生成结构化草稿，调用 [CiteGuard](https://github.com/Progress-hjp/citeguard) 检查证据链，把问题反馈给模型进行有上限的修订，只有引用检查通过才把结果标为 PASSED。

![TraceResearch 演示：错误的引文数字被捕获、修复并重新审计](docs/demo.gif)

## 它解决什么问题

让模型“注意准确、引用来源”并不是验证架构。第二份模型意见也不是确定性门槛。TraceResearch 把职责分开：模型负责计划、写作和修订，**最终是否通过由 CiteGuard 的离线检查决定，而不是由模型自称 supported 决定**。

## 快速运行（确定性离线演示）

只需要 Python 3.10 或更新版本，无第三方依赖。

```sh
git clone https://github.com/Progress-hjp/trace-research.git
cd trace-research
python scripts/trace_research.py run \
  --question-file examples/who-activity/question.md \
  --sources examples/who-activity/sources.json \
  --backend scripted \
  --script examples/who-activity/script.json \
  --out runs/who-activity-demo
```

结果：

```text
TraceResearch 1.1.0 - PASSED
Model calls: 3 | revisions used: 1
  attempt 1 [draft]: audit_failed: QUOTE_NOT_FOUND
  attempt 2 [repair]: passed
Final audit: pass - 7 claims, 7 supported, 7 citations, 2 sources
```

示例使用两份真实的 WHO 公开页面的冻结快照，共 7 条断言。脚本化的第一版草稿故意写错引文中的数字（把 `Thirty-one` 写成 `Thirty-two`）；CiteGuard 以 `QUOTE_NOT_FOUND` 拒绝，修复阶段改正后第二次通过。**`--backend scripted` 是确定性测试替身，不是语言模型**；它证明计划、渲染、审计、反馈、修订、停止规则和产物生成可以离线跑通。CI 会在临时目录重跑并逐字节比较已提交的示例输出。

## 接入真实模型

内置的 OpenAI 兼容适配器不依赖第三方包，循环本身也不绑定模型：

```sh
export OPENAI_API_KEY="你的密钥"
export OPENAI_BASE_URL="https://api.openai.com/v1"   # 可选，按服务商设置
python scripts/trace_research.py run \
  --backend openai \
  --model "你的模型名" \
  --question-file examples/who-activity/question.md \
  --sources examples/who-activity/sources.json \
  --out runs/my-research-run
```

API 密钥只从环境变量读取，不会写入提示词、输出文件或 `run.json`。其他兼容服务可通过 `--base-url` 和 `--api-key-env` 配置；localhost 服务可无密钥。HTTP 传输和完整循环已通过本地 mock OpenAI 服务器的测试，但本版本**没有宣称任何真实模型的质量或成功率指标**。

## 评测模型或验证评测工具

`scripts/evaluate.py` 可以把一组案例送入同一条 Agent 循环，并生成 `evaluation.json` 与易读的 `evaluation.md`。内置诊断集包含 4 个基于来源的简报任务：1 个使用真实 WHO 快照，3 个使用明确标注为虚构的政策文档，以覆盖不同领域词汇。检查项包括最终 gate 是否通过、首次通过、修复后通过、blocked、运行错误、平均调用/修订次数，以及来源、最少 supported 断言数量和关键词组覆盖率。关键词覆盖只是**内容覆盖的代理指标，不是语义评分**。

```sh
python scripts/evaluate.py --out reports/scripted-baseline
```

已提交的脚本化基线结果：`Gate pass: 4/4 | first pass: 3 | after repair: 1 | blocked: 0 | runtime errors: 0`，rubric coverage `4/4`。这是对评测工具和脚本化替身的验证，**不是真实模型成绩**。接入真实模型：

```sh
export OPENAI_API_KEY="你的密钥"
python scripts/evaluate.py --backend openai --model "你的模型" --repeats 3 --out reports/your-model-run
```

真实端点会额外记录 harness 计时，并在服务商返回 usage 时记录 token 用量；当前仓库尚无真实模型评测报告。具体协议和报告注意事项见 [evaluation-protocol.md](docs/evaluation-protocol.md)。不要把一次有利运行写成普遍结论，也不要把 blocked 结果排除。

## 运行结果

| 文件 | 含义 |
| --- | --- |
| `report.md` | 最终研究简报；引用标记由断言台账生成。 |
| `claims.json` | 断言、支持等级、精确引文、可选位置说明。 |
| `sources.json` | 本次运行的冻结来源快照。 |
| `plan.json` | 计划阶段输出；无效时记录可见警告。 |
| `question.md` | 规范化后的问题。 |
| `audit.json` / `audit.md` | 最终 CiteGuard 审计；失败时也会说明原因。 |
| `run.json` | 后端描述（不含密钥）、检查器版本、模型调用数、每次尝试的结果与问题码、最终计数。 |

- 退出码 `0`：最终 CiteGuard 审计通过，状态 `passed`。
- 退出码 `1`：耗尽了修订次数仍有错误，状态 `blocked`，`final` 为 `null`，审计保留。
- 退出码 `2`：配置、模型后端或检查器运行失败。

默认 `--max-revisions 2` 最多允许三轮起草/修复；无效 JSON 或结构错误也会消耗一次修订。耗尽的 `blocked` 不会被伪装成已批准报告。

## 验证与边界

- 仓库包含 **53 项标准库测试**：JSON 提取、schema 校验、引用标记清洗、引文数字漂移修复、`partial` 标签修复、未知来源修复、预算耗尽、连续两次失败后成功、计划回退、后端错误、禁用非空输出目录、已提交演示逐字节确定性、环境变量密钥不泄漏、mock HTTP 全流程、CLI，以及评测集的 manifest/rubric/repeats/usage/计时。
- CI 在 Python 3.10、3.12、3.13 上运行测试和无网络演示。
- **不包含开放网络检索**：你必须提供冻结的 `sources.json`，来源选择与抓取在外部完成。
- **不是自动判真**：CiteGuard 只能检查引文是否精确、覆盖是否齐全与结构一致性；模型给出的语义支持标签仍需要人复核。来源被伪造、断章取义等风险仍在。
- **不保证抵抗所有 Prompt Injection**：提示词把快照标为不可信数据并禁止执行其中指令，但离线检查器不执行来源文本，不等于实时模型绝不会被影响。
- 仅支持文本快照、`/chat/completions` 和单循环有界修订；无 PDF/OCR、浏览器、搜索记忆或自我改进。诊断集很小，不代表开放领域研究质量。

完整设计、产物与限制见英文 [README](README.md)。MIT 许可证；内置的 CiteGuard 检查器为固定版本 v1.1.0，许可证见 `vendor/CITEGUARD_LICENSE`。
