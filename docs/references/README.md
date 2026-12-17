# 技术参考文档

本目录集中保存人类阅读的技术参考、运行规则说明、故障经验和验收方法。机器配置和运行时提示词仍保留在仓库根级 `references/`。

## Markdown、图片与资产
- [Markdown 图片链接清洗任务书](Markdown图片链接清洗任务书.md)
- [Markdown 图片链接清洗验收规范](Markdown图片链接清洗验收规范.md)
- [资产提取策略](asset-extraction-strategy.zh.md)
- [图像资产生命周期](figure-asset-lifecycle.zh.md)
- [Frontmatter 质量复核](frontmatter-quality-review.zh.md)
- [知识地图配置说明](knowledge-map-profile.zh.md)
- [命名策略](naming-policy.zh.md)
- [视觉重建配置说明](visual-reconstruction-profile.zh.md)

## PDF、MinerU 与转换
- [PDF 批量处理](lan-pdf-markdown-batch.zh.md)
- [后台任务说明](pdf-background-task.zh.md)
- [PDF 转换吞吐与验收方法](pdf-conversion-throughput.zh.md)
- [PDF 混合正文试验](pdf-hybrid-prose-trial.zh.md)
- [PDF 转 Markdown 实现说明](pdf-to-markdown-implementation.zh.md)
- [MinerU 实测与试用建议](mineru-实测与试用建议.md)
- [MinerU 表格修复](mineru-表格修复.md)
- [开源 PDF 转 Markdown 方案与项目选型](开源PDF转Markdown方案与项目选型.md)

## 路由、质量与治理
- [广告内容策略](advertising-content-policy.zh.md)
- [审计评分标准](audit-rubric.zh.md)
- [执行前预检](execution-preflight.zh.md)
- [失败状态](failure-states.zh.md)
- [已知失败模式](known-failures.zh.md)
- [旧代码状态](legacy-code-status.zh.md)
- [Markdown 质量审计](markdown-quality-audit.zh.md)
- [遗漏门禁记录](omitted-gates.zh.md)
- [模型提供方配置说明](model-provider-configuration.zh.md)
- [质量目标](quality-targets.zh.md)
- [扫描文本识别路由需求](scanned-text-recognition-routing-requirements.zh.md)
- [扫描文本路由策略](scanned-text-routing-policy.zh.md)
- [来源执行器设计](source-runner-design.zh.md)
- [Workflow A 批处理配置](workflow-a-batch-config.zh.md)

## 保留在工程目录的运行资产
- `../../references/profiles/`：运行配置与 profile。
- `../../references/prompts/`：执行器使用的运行时提示词，不作为普通文档迁移。
- `../../references/reader-noise-profile.yaml`：机器读取的规则配置。
