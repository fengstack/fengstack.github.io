---
title: "从 glogcenter 迁移到 OpenObserve：选型取舍与三个边界条件 PR 复盘"
description: "复盘日志体系从 glogcenter 迁移到 OpenObserve 的选型动因：补齐 Trace、指标与告警等标准可观测能力，同时避开重型 ELK 的资源与运维开销。记录迁移落地中在 Grafana 直方图、_around 上下文分页和 PromQL quantile 上踩到的三个边界条件坑，以及读 Rust 源码提交三个 PR 的完整过程。"
publishDate: 2026-10-06
updatedDate: 2026-12-10
tags: ["可观测性", "开源实战", "故障排查", "源码剖析", "Rust"]
readTime: "约 8 分钟"
refLink:
  text: "github.com/openobserve/openobserve"
  url: "https://github.com/openobserve/openobserve"
---

早先项目里的日志收集一直用的是 `glogcenter`（之前还顺手给它修过 goroutine 泄漏和集群转发失效两个问题，见 [排查 goroutine 泄漏与集群转发失效：给 glogcenter 提的两个 PR](/post/glogcenter-two-prs/)）。后来因为可观测性需求升级，我们把这套日志采集与查询体系迁到了 [OpenObserve](https://github.com/openobserve/openobserve)。

这篇文章先交代清楚这次迁移的来龙去脉——**为什么离开 glogcenter、为什么没选 ELK，以及为什么落到 OpenObserve**；再记录迁过去之后，在实际跑日志检索、Grafana 看板和指标告警的过程中，读 Rust 源码定位并提交的三个 PR：[#15144](https://github.com/openobserve/openobserve/pull/15144)、[#15143](https://github.com/openobserve/openobserve/pull/15143)、[#15142](https://github.com/openobserve/openobserve/pull/15142)（两个已合并，一个经维护者澄清语义契约后主动撤回）。写完回头看，这三个问题其实都是同一类毛病：**边界条件**。

---

## 一、 为什么要从 glogcenter 迁移到 OpenObserve

### 1. glogcenter 的边界：只有日志，缺标准的遥测与告警体系

`glogcenter` 是 Go 写的轻量级集中式日志中心，部署简单、开箱即用。在项目只需要“把各服务的日志集中收起来搜一搜”的阶段，它很顺手。

但它的定位本身就是纯日志中心——**只有日志**，缺少标准的链路追踪（Trace）、指标监控（Metrics）和告警（Alerting）这些遥测手段。服务多了以后，单靠翻日志排查问题会越来越吃力：线上出现接口变慢或错误率抬头，没法第一时间收到告警，也无法沿着“指标波动 → 告警触发 → Trace 定位耗时节点 → 日志上下文看具体堆栈”把排障链路串起来。我们想要的是覆盖日志、指标、追踪和告警的标准化可观测体系，这已经超出了 `glogcenter` 的能力边界。

### 2. 为什么不选 ELK：太重了

提到升级日志和监控，最先想到的通常是 ELK（Elasticsearch + Logstash + Kibana）。我们评估后直接排除了它，原因很现实：**太重**。

ELK 组件链条长，JVM 系的内存和磁盘开销都不小，部署、调优、索引治理和日常运维都要持续投入精力。更麻烦的是，传统 ELK 依然偏重日志检索；如果要同时补齐标准的指标监控、链路追踪和告警，要么继续叠 Prometheus、Tempo、Alertmanager 一堆独立组件，要么上整套 Elastic Observability，机器资源和运维负担都会进一步放大。

### 3. 为什么选 OpenObserve

最后我们把目标定在了 [OpenObserve](https://github.com/openobserve/openobserve)。它是 Rust 写的开源可观测性平台，在一个体系内同时提供 **Logs、Metrics、Traces 和告警**，资源占用低、部署轻量，同时也兼容 PromQL 和 Grafana 等常见生态工具。

三个方案的取舍放在一起看会更直观：

| 评估维度 | glogcenter | ELK | OpenObserve |
| :--- | :--- | :--- | :--- |
| **遥测覆盖能力** | 仅日志 | 以日志为主，补齐指标/Trace/告警需额外叠组件 | 日志、指标、追踪、告警一体覆盖 |
| **资源与部署开销** | 极轻，开箱即用 | 重，组件多，内存、磁盘与调优成本高 | 轻，Rust 实现，资源占用低 |
| **标准生态兼容** | 偏自建日志查询接口 | 依赖 Elastic 自有生态 | 兼容 PromQL、Grafana 插件等标准生态 |
| **团队结论** | 缺 Trace/指标/告警，无法满足演进诉求 | 太重，资源与运维投入不划算 | 兼顾轻量与完整可观测能力，作为迁移目标 |

迁移后的能力变化，以及后续踩到的三个问题所在的位置，大致如下：

```text
迁移前：glogcenter（纯日志收集）
  [业务服务] ──► glogcenter ──► 仅支持日志检索（无标准 Trace / 指标 / 告警）

迁移后：OpenObserve（一体化可观测性平台）
  [业务服务] ──► OpenObserve
                    ├── 日志检索与上下文 (_around)   ──► 踩坑 #2 (PR #15143)
                    ├── Grafana 看板与直方图查询     ──► 踩坑 #1 (PR #15144)
                    ├── PromQL 指标统计与告警规则    ──► 踩坑 #3 (PR #15142)
                    └── Trace 链路追踪
```

选型本身很顺利，但真正把日志上下文查询、Grafana 看板和 PromQL 告警一条条接起来之后，开始陆续碰到一些藏在边界上的问题。

---

## 二、 迁移落地踩到的三个边界条件坑

### 问题一：对接 Grafana 时直方图不渲染（#15144）

#### 现象

迁移后通过官方 Grafana 插件查日志分布时，遇到一条很常见的直方图查询：

```sql
SELECT histogram(_timestamp) AS x, count(*) AS y
FROM t GROUP BY x ORDER BY x LIMIT 100000
```

这条语句被 OpenObserve 判定为 `is_histogram_eligible=false`，于是**官方 Grafana 插件拒绝把它渲染成直方图**。这就陷入了两难：不加 `LIMIT` 会被默认 limit 截断结果；加了 `LIMIT`，直方图渲染又被禁用。

#### 根因：一票否决

翻到 `is_eligible_for_histogram`（`src/config/src/utils/sql/eligible_for_histogram.rs`）：它对任何带 `LIMIT` 的查询直接判不合格，没有区分这条查询本身是不是已经在查 `histogram(...)`。按当时的直觉，直方图的输出行数由 `histogram(_timestamp[, interval])` 决定，`LIMIT` 在这里只是为了防止被默认上限截断，并不会改变直方图语义。

#### 方案与验证

我把规则改成：只有**不使用** `histogram(...)` 的查询才因 `LIMIT` 被否决。实现上写了一个小访问器（`HistogramDetector`），在 AST 里检查是否存在名为 `histogram` 的 `Expr::Function`。这样 Grafana 插件的查询形态能保住，而 `DISTINCT` / CTE / `JOIN` / `UNION` / 普通 `LIMIT` 仍然保持不可用，现有测试一个没动。

验证结果：Grafana 插件形态和 5 分钟间隔变体都保持 eligible，`SELECT * FROM t LIMIT 100` 依旧 ineligible；`cargo test -p config --lib` 3857 个测试全过。总共改动 1 个文件，+51 −2。

→ [PR #15144](https://github.com/openobserve/openobserve/pull/15144)

#### 结果：经维护者澄清契约后撤回

这个 PR 最后没有合并，而是我主动关闭了。维护者解释说，这里排除 `LIMIT` 是**有意为之**：`is_histogram_eligible` 表达的并不是「这条查询本身是不是直方图」，而是「Logs 页能否把这条查询重写成时间分布图」。那张图是靠 `convert_to_histogram_query` 把原 SQL 改写为 `SELECT histogram(_timestamp), count(*) …` 得到的，所以它和 `DISTINCT` / CTE / `JOIN` / `UNION` 一样，遇到 `LIMIT` 就必须拒绝。

维护者举了一个反例，直接一锤定音：

```sql
SELECT histogram(_timestamp) AS x, * FROM t LIMIT 10
```

这条语句同样包含 `histogram(...)`，但显然不能被重写成时间分布图。看明白这个契约之后，我认同原设计，主动撤回了 PR。

---

### 问题二：查日志上下文，`_around` 传 `size=1` 返回 2000 行（#15143）

#### 现象

从 `glogcenter` 迁过来后，日常排障高频用到的一个能力是看某条日志的前后上下文。调用 OpenObserve 的上下文接口 `POST /api/{org}/{stream}/_around?key=...&size=1` 时，本来只想拿 1 行，实际**前后每个方向都返回了约 1000 行（合计约 2000 行）**；而且传 `size=0` 或负数时，接口也不报错，直接静默成功。

#### 根因：没有下限，0 触发了「默认 limit」回退

看源码 `src/api/search/src/search/around.rs`：逻辑里直接把用户传入的 `around_size` 对半分，再分别传给前、后两个子查询，中间没有下限保护。`size=1` 对半整除得到 `0`，而下游搜索层把非正数的 `size` 解释成「使用默认 limit（1000）」，于是两个子查询双双膨胀成各 1000 行。传负数也是同样的路径，被静默当成默认值放行了。

#### 方案：钳制 + 校验 + 顺手修一个溢出

把拆分逻辑抽成一个独立函数 `around_subquery_sizes(around_size)`，处理三件事：

- `size <= 0` 直接返回 HTTP 400（`InvalidParams`），不再静默吞错；
- 每半边的下限钳到 `1`，保证 `0` 永远传不到搜索层；
- 顺手把「向上取整的对半计算」从 `(size + 1) / 2` 换成无溢出的 `size / 2 + size % 2`——原写法在 `i64::MAX` 上会溢出。

单测覆盖了 `0 / -5 -> 错误`、`1 -> (1, 1)`、`2 -> (1, 1)`、`3 -> (2, 1)`、`10 -> (5, 5)`，以及 `i64::MAX` 不溢出；`cargo test -p openobserve-api-search --lib` 226 个测试全过。接口响应结构不变，唯一的行为变化是非法的 `size <= 0` 从「静默给默认 limit」变成「返回 400」——这是更合理的语义。这个 PR 还顺带关联修复了仓库里的一个既有 issue。

→ [PR #15143](https://github.com/openobserve/openobserve/pull/15143)（已合并）

---

### 问题三：指标与告警里 `quantile` 遇 `+Inf` 返回 `NaN`（#15142）

#### 现象

迁到 OpenObserve 的一个核心诉求就是补齐标准指标监控与告警。在接入 PromQL 做分位数统计和告警规则时，对一个包含 `+Inf` 样本的序列执行 `quantile(0.75, m)`：OpenObserve 返回 `NaN`，而 Prometheus 返回 `+Inf`。直方图分位数查询和告警条件都依赖 Prometheus 语义，两边结果对不上。

#### 根因：插值公式在无穷边界上翻车

定位到 `src/promql/src/common.rs`，里面的线性插值公式写的是：

```rust
lower + (upper - lower) * fraction
```

在有限浮点数里这没问题，但边界一旦出现无穷，就会变成 `Inf + (Inf - Inf) * w = Inf + NaN * w = NaN`。而 Prometheus 官方用的公式是：

```rust
lower * (1 - fraction) + upper * fraction
```

同样输入下，计算过程是 `Inf * 0.5 + Inf * 0.5 = Inf`，无穷值可以正常传播。

#### 方案：对齐 Prometheus 的公式

把插值计算改写为 Prometheus 形式。对于有限值，结果**逐位相同**（只是代数项重排）；只有边界为无穷时行为发生变化——从返回 `NaN` 变为正确传播 `±Inf`（当索引恰好落在端点、即 `w == 0` 时，`Inf * 0` 在两种公式下都会得到 `NaN`，这点保持不变，与 Prometheus 一致）。

测试严格按 RED/GREEN 推进：修复前 `Some(NaN)` 与期望 `Some(inf)` 断言失败，确认复现；修复后通过，并补上断言保证有限输入的结果逐位不变。`cargo test -p promql --lib` 630 个测试全过。改动 1 个文件，+22 −1。

→ [PR #15142](https://github.com/openobserve/openobserve/pull/15142)（已合并）

---

## 三、 三个问题的共同模式

把这三个问题放在一起看，本质上是同一类缺陷的三种表现：

- **#15144**：把「存在 LIMIT」看作对直方图的误杀，其实忽略了判断函数背后的重写契约——*语义边界没对齐*；
- **#15143**：「非正数」在边界上被下游翻译成「回退默认值」，而不是「非法输入」——*边界默认值吞掉了错误*；
- **#15142**：实数域上等价的代数恒等式，放到浮点 `±Inf` 边界上并不等价——*恒等式有适用范围*。

边界条件类 bug 有个共同特征：主路径一切正常，常规单元测试大多全绿，直到真实迁移后的查询语句、接口参数或指标样本恰好踩到边界，问题才会露出来。这也是值得花时间定位并提 PR 的原因——不修，下一个用相同查询或指标的人还会踩一遍。

---

## 四、 给 Rust 开源项目提 PR 的几点体会

- **先证明，再动手**。每个 PR 我都先写一个失败的测试（RED），确认对根因的判断没有偏差，再改实现让测试变绿（GREEN）。#15142 里 `Some(NaN)` vs `Some(inf)` 这一条断言，比写一大段文字更有说服力。
- **改之前先摸清原有契约**。#15144 的撤回很值：看到一段判断“像是误伤”时，不能只看函数名猜测意图，还要顺着调用链确认它原本服务的是哪条路径。
- **Scope 越小越好**。三个 PR 都只动了 1 个文件，并在说明里明确列出「哪些行为变了、哪些严格不变」（#15142 甚至明确说明有限值逐位相同）。改动范围收敛，评审者的沟通和验证成本会低很多。
- **兼容性变化要主动挑明**。#15143 把「静默给默认 limit」改成「返回 400」，在 PR 描述里主动写清楚响应结构未变、为什么要收紧这个语义，比等维护者追问顺畅得多。
- **对齐既有生态是最直接的正确性依据**。#15142 之所以推进顺利，是因为 Prometheus 语义本身就是文档承诺的标准；修复不是在争论「谁的设计更好」，而是在恢复与既定标准的一致。

---

## 写在最后

从 `glogcenter` 迁到 `OpenObserve`，核心目的是用团队扛得住的资源开销，把日志、指标、追踪和告警收拢进一套标准的可观测体系。迁移过程中碰到的几个边界问题，也借着读 Rust 源码的机会反馈回了社区。三个 PR 的最终进展如下：

- [PR #15142 — quantile 插值对齐 Prometheus 的无穷语义](https://github.com/openobserve/openobserve/pull/15142)（已合并）
- [PR #15143 — _around 分页 size 的钳制与校验](https://github.com/openobserve/openobserve/pull/15143)（已合并）
- [PR #15144 — 带 LIMIT 的 histogram 查询保持 eligible](https://github.com/openobserve/openobserve/pull/15144)（经维护者澄清契约后主动撤回）

项目地址：[github.com/openobserve/openobserve](https://github.com/openobserve/openobserve)

相关阅读：[排查 goroutine 泄漏与集群转发失效：给 glogcenter 提的两个 PR](/post/glogcenter-two-prs/)
