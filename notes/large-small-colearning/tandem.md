# Tandem: Riding Together with Large and Small Language Models for Efficient Reasoning

## Metadata

- ID：LS-002
- Authors：Zichuan Fu, Xian Wu, Guojing Li, Yejing Wang, Yijun Chen, Zihao Zhao, Yixuan Luo, Hanyu Yan, Yefeng Zheng, Xiangyu Zhao
- Year / Venue：2026，ACL 2026 Findings（arXiv 2604.23623）
- Paper：https://arxiv.org/abs/2604.23623
- Code：https://github.com/Applied-Machine-Learning-Lab/ACL2026_Tandem
- Tags：large-small collaboration, inference-time coordination, efficient reasoning, early stopping
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v1）与公开元数据整理，未核对正文、表格和成本核算细节。

## TL;DR

Tandem 让 LLM 当“协调者”，只生成少量关键推理提示，由 SLM 执行完整推理并回答；再用成本感知的终止机制决定 LLM 何时停止生成。

## 为什么收录

推理时的大-小协同代表：把昂贵的 token 预算花在少量“关键提示”上，而不是让大模型完整推一遍。和元认知里的预算控制、早停也有直接接口。

## 摘要级导读

- 动机：显式 step-by-step reasoning 提高质量但生成成本高。
- 方法：LLM 产生一小段关键推理 insight；这些 insight 引导 SLM 完成完整推理并给出最终答案。用 cost-aware termination 自适应地判断指导是否充分、提前停止 LLM 生成。
- 作者报告：在数学推理和代码生成基准上，相比单独使用 LLM 推理，计算成本约降低 40%，同时表现不差或更好；在一个领域训练的这些 sufficiency classifier 可不经再训练迁移到其他领域。
- 代码已公开。

## 精读时重点质疑

1. 约 40% 成本降低的基线具体是什么？是否计入 SLM 的推理、重试和额外分类器开销，是否在相同 token/FLOPs 预算下比较？
2. LLM 给的“关键推理提示”有多具体，是否泄露答案或解题步骤？给 SLM 等量通用提示或纯 token 预算时是否也能达到相似效果？
3. cost-aware termination 的充分性分类器如何训练与校准？误判会带来什么错误传播？跨领域不重训的迁移结论统计上是否稳健？
4. 只测数学推理和代码生成；与 cascade、speculative decoding、固定路由等成本-精度方法相比如何？是否有数据污染风险？
5. “优于或相当于 standalone LLM” 的模型对（LLM/SLM 大小）是什么？只测一个尺寸对的结论能外推吗？

## Connections

- 综述语境：[LS-001](lm-sm-domain-collaboration-survey.md)（inference-time collaboration）
- 联合训练参照：[LS-003 MCCE](mcce.md)、[LS-004](dual-knowledge-transfer-qa.md)
- 早停/不确定性控制：[MC-003 From Passive Metric to Active Signal](../metacognition/uncertainty-as-active-signal-survey.md)

## 下一步

核对实验设置与成本定义；把 Tandem 与“同预算的 LLM-only”“SLM-only + 提示”和 cascade 基线放在同一张表里比较。
