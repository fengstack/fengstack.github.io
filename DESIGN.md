# DESIGN.md · Editorial Technology Publication × Minimal Developer Portfolio Design System

> **项目定位**：`fengstack` 个人技术品牌主页与深度工程博客（`https://blog.yunitytech.top/`）
> **目标用户**：软件架构师、后端/全栈工程师、AI Native 研发实践者与技术招聘/开源协作者（覆盖桌面端深度阅读与移动端/平板端碎片阅读）
> **技术栈**：Astro 5.x (SSG) + TypeScript 5.7 + Tailwind CSS 3.4 + CSS Custom Properties + Shiki + Mermaid

---

## 1. 四大官方设计规范融合与选型决策

本项目在调研 **Apple Human Interface Guidelines (HIG)**、**Google Material Design 3 (M3)**、**Microsoft Fluent 2** 与 **IBM Carbon Design System** 后，结合「现代技术出版物 × 极简工程师个人品牌」的定位，确立了以下主辅融合架构：

| 维度 | 核心参考规范 | 在本项目中的职责与落地原则 |
| :--- | :--- | :--- |
| **视觉层级、留白与克制感** | **Apple HIG** (主锚点 · 40%) | **Content Deference（内容退让装饰）**：强衬线标题与正文的明确字号/字重阶梯、充足的负空间（Structural Whitespace）、零内联卡片投影、语义化明暗自适应色彩、安全区保护（`env(safe-area-inset-*)`）与 `44×44px` 触控热区基线。 |
| **响应式断点与表面色阶** | **Material Design 3** (25%) | **Adaptive Breakpoints & Tonal Surface Elevation**：以吨位表面阶梯（`bg → surface → surface-hover → surface-active`）替代阴影表达层级；遵循 Compact/Medium/Expanded/Large/Extra-Large 五段响应式重构规律与 `680px` 最佳阅读行宽。 |
| **4px 间距体系、圆角与状态机** | **Microsoft Fluent 2** (20%) | **4px Global Spacing Ramp & State Grammar**：所有内外边距与组件尺寸锚定 `4px` 基准倍步（含 `2px`/`6px` 微调步进）；严格定义 `Rest → Hover → Active → Focus-Visible → Selected` 五态反馈曲线与形状圆角等级；仅悬浮层使用 `shadow-elevated`。 |
| **栅格结构与高密度信息展示** | **IBM Carbon** (15%) | **2x Grid Editorial Model & Technical Density**：`12` 列非对称编辑栅格（`7:5` Masthead、`5:7` 开源账本）、`1px` 建筑感发丝线网格（Hairline Matrix）、三线表（Booktabs）、`tabular-nums` 等宽数字对齐与高密度代码块/PR 账本的局部密度隔离。 |

### 为什么不直接套用单一消费级 App 或企业控制台规范？
- **不纯用 Carbon 全屏控制台风格**：博客与品牌主页需要阅读呼吸感，若全站采用高密度 14px 紧凑网格，会破坏长文深度阅读体验（故仅在表格、PR 账本、专题矩阵与 TOC 局部吸收 Carbon 密度秩序）。
- **不纯用 Material 3 大圆角卡片堆砌**：过多 `16px–24px` 圆角和投影会让技术博客显得臃肿；改用 M3 的**色调表面提升（Tonal Surface）**搭配 Apple HIG 的**极简发丝线分割（Hairline Rules）**。

---

## 2. Design Tokens 全量规范

所有 Design Tokens 以 CSS Custom Properties 定义在 `src/styles/global.css` 的 `:root` 与 `[data-theme="dark"]` 中，并映射到 `tailwind.config.mjs`。**严禁在组件或页面中硬编码色值（如 `#000`、`#fff`）、非体系间距或裸阴影。**

### 2.1 色彩系统 (Color Tokens)

采用「温润纸白（Warm Paper）× 五阶中性灰阶 × 深钴蓝（Deep Cobalt）」Light 主题，与「深邃炭墨（Warm Charcoal）× 天青蓝」Dark 主题，全面满足 **WCAG 2.2 AA**（正文文本 ≥ 4.5:1，大标题与 UI 边界 ≥ 3:1）。

| Token | Light 值 | Dark 值 | 语义角色 | 对比度/用途约束 |
| :--- | :--- | :--- | :--- | :--- |
| `--color-bg` | `#FAF9F6` | `#141312` | 主画布背景 | 全局页面底色 |
| `--color-bg-glass` | `rgba(250, 249, 246, 0.9)` | `rgba(20, 19, 18, 0.9)` | 吸顶导航玻璃底色 | 配合 `backdrop-filter: blur(12px)` |
| `--color-fg` | `#1A1917` | `#ECEAE5` | 一级前景色 | 标题、核心数据、强交互文本 |
| `--color-body` | `#33312E` | `#D2CFC8` | 长文正文字色 | 降低纯黑刺眼感，保证长文阅读舒适度 |
| `--color-muted` | `#63605A` | `#9D9992` | 次要描述色 | 摘要、导航默认态、页脚文字 |
| `--color-subtle` | `#68655E` | `#8F8B83` | 辅助元信息色 | 时间戳、阅读时长、Section 序号 |
| `--color-sep` | `#B5B1A8` | `#54504A` | 分隔符色 | `/`、`·`、`|` 等纯视觉分隔符 |
| `--color-accent` | `#255A8E` | `#7CA9D6` | 主品牌强调色 | 链接、激活态指示线、专题标牌 |
| `--color-accent-hover` | `#1A436B` | `#9CC2E8` | 强调色悬停态 | 链接与主按钮 Hover |
| `--color-accent-contrast` | `#FFFFFF` | `#141312` | 强调背景反色文字 | 保证在 `--color-accent` 上的高对比度 |
| `--color-accent-soft` | `rgba(37, 90, 142, 0.09)` | `rgba(124, 169, 214, 0.14)` | 柔和强调底色 | Series 徽章、选中行底色、Tag 悬停 |
| `--color-accent-highlight` | `rgba(37, 90, 142, 0.17)` | `rgba(124, 169, 214, 0.24)` | 高亮标记底色 | 搜索关键词 `<mark>`、按下态底色 |
| `--color-accent-border` | `rgba(37, 90, 142, 0.34)` | `rgba(124, 169, 214, 0.38)` | 强调边框色 | 下划线装饰、Series 徽章边框 |
| `--color-surface` | `#F2F1EC` | `#1D1C1A` | 一级表面色（M3 Surface） | 卡片 Hover、引用块、表头、Index Ruler |
| `--color-surface-hover` | `#E9E7E0` | `#272522` | 表面悬停态 | 控制胶囊 Hover、Index Ruler Hover |
| `--color-surface-active` | `#DFDDD5` | `#302D29` | 表面按下态 | Active/Pressed 状态即时反馈 |
| `--color-line` | `#E2DFD7` | `#2E2C28` | 默认分割线 / 边框 | `1px` 发丝线网格、表格行分割线 |
| `--color-line-hover` | `#CCC8BE` | `#423F39` | 边框悬停强化色 | 图片外框、Mermaid 容器 Hover |
| `--color-tag-bg` | `#ECEAE3` | `#242320` | 标签胶囊底色 | 非激活标签默认底色 |
| `--color-tag-fg` | `#4B4945` | `#B8B4AC` | 标签胶囊文字色 | 标签可读文字 |
| `--color-success` | `#2B6B53` | `#6BB397` | 成功 / 已合并态 | 开源 PR `已合并` 指示点与状态文本 |
| `--color-danger` | `#B43C2E` | `#E57A6B` | 错误 / 警告态 | 搜索加载失败等异常提示 |
| `--color-backdrop` | `rgba(20, 19, 18, 0.46)` | `rgba(10, 9, 8, 0.72)` | 模态遮罩层 | `SearchModal`、Lightbox、代码宽屏遮罩 |

> **Forced Colors Mode（Windows 高对比度）约束**：在 `@media (forced-colors: active)` 下，不依赖背景色或阴影传达边界与焦点，使用 `Highlight`、`CanvasText` 等系统关键字保障焦点环（`:focus-visible`）可见；且绝不单独用颜色表达状态（成功/错误须配文字或圆点/图标）。

---

### 2.2 字体排版阶梯 (Typography Scale)

采用 **Editorial 三字体家族策略**：衬线主标题（`--font-serif`）、无衬线 UI 正文（`--font-sans`）、等宽技术元数据与代码（`--font-mono`，强制开启 `tabular-nums`）。

| Role | Token / Class | 桌面端字号 / 行高 | 移动端字号 / 行高 | 字重 / 字距 | 使用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Display / Hero H1** | `--text-display` | `44.8px (2.8rem)` / `1.16` | `32px (2rem)` / `1.22` | `600` / `-0.02em` | 首页 Masthead 主标语 |
| **Page Title (H1)** | `--text-page-title` | `36px (2.25rem)` / `1.20–1.24` | `24–30px` / `1.24–1.32` | `600` / `-0.02em` | 文章详情页、归档页、专题页 H1 |
| **Section H2** | `--text-section` | `27.2px (1.7rem)` / `1.30` | `24px (1.5rem)` / `1.32` | `600` / `-0.015em` | 首页 01/02/03 章节标题 |
| **Prose H2** | `.editorial-prose h2` | `25.3px (1.58rem)` / `1.34` | `22.4px (1.4rem)` / `1.34` | `600` / `-0.015em` | 博文一级分节标题（底部 `1px` 分割线） |
| **Prose H3** | `.editorial-prose h3` | `20.5px (1.28rem)` / `1.40` | `19.2px (1.2rem)` / `1.40` | `600` / `-0.01em` | 博文二级子标题 |
| **Prose Body** | `.editorial-prose` | `16.7px (1.045rem)` / `1.86` | `16px (1rem)` / `1.80` | `400` / `0.005em` | 博文正文（最大行宽 `680px`） |
| **UI Body / Card Desc** | `--text-ui` | `14px (0.875rem)` / `1.65` | `14px (0.875rem)` / `1.65` | `400–500` | 导航、列表摘要、表格单元 |
| **Compact / Meta** | `--text-meta` | `12px (0.75rem)` / `1.50` | `12px (0.75rem)` / `1.50` | `400–500` (`mono`) | 日期、阅读时间、面包屑、标签 |
| **Overline / Eyebrow** | `--text-overline` | `11px` / `1.40` | `11px` / `1.40` | `600` / `0.14em` (`mono`) | `01 / RECENT DISPATCHES` 章节索引 |
| **Code Block** | `.editorial-prose pre` | `14.1px (0.88rem)` / `1.65` | `14.1px` (`text` 块 `12px`) | `400` (`mono`) | Shiki 代码块与 ASCII 架构图 |

---

### 2.3 间距体系 (4px Global Spacing Ramp · Fluent 2 × Carbon)

统一采用 `4px`（`0.25rem`）基准倍数步进，拒绝任意非标像素值（如 `14px`、`18px`、`22px`、`30px`）；仅在图标内边距、发丝线偏移时允许 `2px` / `6px` 微调步进。

| Token | Value (`rem` / `px`) | Tailwind 对应 | 典型语义用途 |
| :--- | :--- | :--- | :--- |
| `--space-0_5` | `0.125rem` / `2px` | `0.5` | 边框高光偏移、微标签内距（Micro） |
| `--space-1` | `0.25rem` / `4px` | `1` | 紧凑图标与文字间距、Inline Code 垂直内距 |
| `--space-1_5` | `0.375rem` / `6px` | `1.5` | 标签组内部间隙、按钮内部小图标间隔 |
| `--space-2` | `0.5rem` / `8px` | `2` | 按钮/胶囊间标准间距、表单项间距 |
| `--space-3` | `0.75rem` / `12px` | `3` | 紧凑卡片内边距、Meta 元素横向间距 |
| `--space-4` | `1rem` / `16px` | `4` | 段落垂直间隔基础、小组件内距、移动端页面边距 |
| `--space-5` | `1.25rem` / `20px` | `5` | 列表行垂直内距（`py-5`）、TOC 面板内距 |
| `--space-6` | `1.5rem` / `24px` | `6` | 全局容器左右安全留白（`.wrap-container` `px-6`）、标准卡片内距 |
| `--space-7` | `1.75rem` / `28px` | `7` | 宽屏卡片内距（`sm:p-7`）、时间线列表项间距 |
| `--space-8` | `2rem` / `32px` | `8` | 区块标题与内容区隔、Carbon 默认栅格 Gutter |
| `--space-10` | `2.5rem` / `40px` | `10` | 关联阅读分隔距、双栏移动端堆叠间距 |
| `--space-12` | `3rem` / `48px` | `12` | 子页面顶部容器内距（`py-12`） |
| `--space-16` | `4rem` / `64px` | `16` | 文章正文与 TOC 桌面栏间距（`lg:gap-[64px]`）、页头高度（`64px`） |
| `--space-20` / `--space-24` | `5rem` / `80px` · `6rem` / `96px` | `20` / `24` | 首页各 Act（幕）之间的强呼吸感章节间隔 |

---

### 2.4 栅格、容器与响应式断点 (Grid & Breakpoints · M3 × Carbon)

融合 **Material Design 3 五段视口分类** 与 **Tailwind 默认断点**，确保桌面端、平板端与移动端无缝重构：

| 断点区间 | 分类（M3 对照） | Tailwind 前缀 | 核心布局行为 |
| :--- | :--- | :--- | :--- |
| `< 640px` (`375px` 基准) | **Compact（移动端）** | 默认（无前缀） | 单栏垂直流；隐藏桌面导航、显示汉堡抽屉菜单；文章目录折叠为 `<details>`；触控控件 ≥ `44px`（或胶囊 ≥ `36px`）；容器左右内距 `24px`。 |
| `640px – 767px` | **Medium（大屏手机/小平板）** | `sm:` | 专题矩阵由 1 列升为 2 列；404 卡片升为 2 列；按钮/胶囊可切换至桌面紧凑尺寸；搜索触发器显示文字与快捷键提示。 |
| `768px – 1023px` | **Medium / Expanded（平板竖屏）** | `md:` | 展开顶栏桌面导航（隐藏汉堡按钮）；首页近期写作行由垂直堆叠切换为 `188px + 1fr + auto` 三段横排；专题汇总页切为 2 列；相关推荐切为 3 列。 |
| `1024px – 1279px` | **Expanded / Large（平板横屏/笔记本）** | `lg:` | 首页 Masthead 切为 `12` 列非对称 `7:5`；开源实践切为 `5:7`；专题矩阵在首页升为 `3` 列；博文页切为 `minmax(0, 740px) + 240px` 双栏（正文 + 吸顶 TOC），间隔 `64px`。 |
| `≥ 1280px` (`1440px` 基准) | **Large / Extra-Large（桌面宽屏）** | `xl:` | 全站内容收敛于 `.wrap-container`（`max-width: 1160px`）并居中；文章容器收敛于 `max-width: 1060px`（`PostLayout`）或 `.wrap-article`（`740px`），外侧保留宽裕纸张留白。 |

#### 关键容器最大宽度 Tokens
- `--container-site`: `1160px` (`.wrap-container`, `padding-inline: 1.5rem`)
- `--container-post-shell`: `1060px` (博文详情页：`740px` 内容区 + `64px` 间距 + `240px` 目录 + 容差)
- `--container-breakout`: `740px` (`.wrap-article`、代码块、数据表、Mermaid 图表、图注框的最大突破宽度)
- `--container-measure`: `680px` (`.editorial-prose` 文本段落最佳阅读宽度，中文约 `38–42` 字/行)

---

### 2.5 圆角、阴影与层级 (Shape & Elevation · Fluent 2)

遵循 **Flat Editorial Framing（扁平出版物装帧）**：

| Token | Value | 适用组件 |
| :--- | :--- | :--- |
| `--radius-none` | `0px` | 发丝线网格卡片（`.editorial-grid-card`）、底部线条搜索框、三线表 |
| `--radius-xs` | `2px` | 搜索高亮 `<mark>`、文字链接焦点微圆角 |
| `--radius-sm` | `4px` | 行内代码 `code`、`.editorial-figure` 内嵌图片、键盘 `<kbd>`、Heading `#` 锚点 |
| `--radius-md` (`DEFAULT`) | `6px` | 头像/Logo 图标容器（`rounded`）、基础卡片与按钮过渡态 |
| `--radius` (`md`) | `8px` | 引用块右侧圆角、代码块外框 `.code-block-wrapper`、列表悬停行 `.editorial-row`、图片外框、`.media-lightbox`、`SearchModal` |
| `--radius-lg` (`lg`) | `12px` | 大尺寸容器与拓展面板 |
| `--radius-pill` | `9999px` | 行动按钮（`.btn-pill-primary` / `.btn-pill-ghost`）、控制胶囊（`.ui-pill-control`）、标签与 PR 芯片（`.ui-tag` / `.ui-chip`）、返回顶部悬浮钮 |

**阴影策略（Zero-Shadow Inline Principle）**：
- 页面内所有卡片、图片、图表框、代码块 **严禁使用 `box-shadow`**，层级完全通过 `1px solid var(--color-line)` 边框与 `--color-surface` 色阶差区分。
- `--color-shadow-elevated`（Light: `0 24px 64px rgba(20, 19, 18, 0.18)` / Dark: `0 24px 72px rgba(0, 0, 0, 0.52)`）**仅用于脱离文档流的模态与悬浮层**：
  - `#searchModal` 主对话框（`z-50`）
  - `#mediaLightbox` 图片/Mermaid 放大预览弹窗（原生 Top Layer `showModal()`）
  - `.code-block-wrapper.is-expanded` 宽屏代码块浮层（`z-60`）

---

### 2.6 组件尺寸、动效与状态契约 (Component Sizing & Motion)

| 组件 | 高度 / 尺寸约束 | 状态反馈契约 |
| :--- | :--- | :--- |
| **Site Header (`#siteHeader`)** | 固定高度 `64px` (`h-16`)，`sticky top-0 z-40` | `scrollY > 8` 或移动菜单展开时附加 `data-scrolled="true"`，激活 `1px` 底边框与 `blur(12px)` 毛玻璃底色。 |
| **主行动按钮 (`.btn-pill-*`)** | 移动端 `min-height: 44px` (`2.75rem`)；`sm:` 及以上 `40px` (`2.5rem`) | `Rest → Hover (--color-accent) → Active (scale(0.98)) → Focus-Visible (2px outline, 3px offset)`。 |
| **顶栏控制胶囊 (`.ui-pill-control`)** | 移动端与平板端 `40×40px` (`h-10`)；桌面端（`lg:`）`36×36px` (`lg:h-9`)；`pointer: coarse` 强制 ≥ `40px` | 统一使用 `surface / line / accent` 悬停契约；触控端确保不低于 `40px` 热区。 |
| **标签/过滤胶囊 (`.tag-pill`, `.ui-tag`, `.ui-chip`)** | 行内可点击标签/芯片强制 `min-height: 26px`（≥ WCAG 2.5.8 `24px` 底线）；筛选胶囊移动端 `min-height: 36px`、桌面端 `32px` | 激活态使用 `bg-fg text-bg border-fg` 强对比反转。 |
| **移动端目录折叠栏 (`.mobile-toc-details`)** | `<summary>` 严格 `min-height: 48px`（M3 触控标准） | 展开时 `.summary-chevron` 旋转 `180deg`。 |
| **返回顶部悬浮按钮 (`#backToTopBtn`)** | `44×44px` (`h-11 w-11`)，安全边距 `right: max(1.5rem, env(safe-area-inset-right))` | `scrollY > 400` 显隐，禁用时隐藏。 |
| **统一动效曲线** | `--duration-ui: 180ms`；`--ease-ui: cubic-bezier(0.22, 1, 0.36, 1)` | 遵循 `@media (prefers-reduced-motion: reduce)` 关闭位移动效与缩放微弹。 |
| **跨页面视图过渡** | `@view-transition { navigation: auto; }` | 仅在 `prefers-reduced-motion: no-preference` 下启用 MPA 平滑交叉淡入过渡。 |

---

### 2.7 页面架构与组件模式 (Page Architecture & Editorial Patterns)

- **全站无障碍跳过链接 (`.skip-link`)**：位于 `<body>` 首元素，默认视觉隐藏，键盘 `Tab` 聚焦时在左上角浮出，直达 `#mainContent`。
- **顶栏出版物报头 (`Header.astro`)**：`64px` 吸顶毛玻璃栏；桌面端展示品牌徽记 + 主导航（带活动态强调底线）+ 搜索胶囊（`⌘K`）+ 明暗切换；移动端展开全宽 48px 触控抽屉。
- **三栏编辑部版权页脚 (`Footer.astro`)**：Carbon 栅格结构，桌面端分为「品牌落款与工程方向」「站内导航」「开源与订阅（GitHub / RSS / Sitemap / Email）」三栏；移动端自动居中收敛堆叠。
- **首页四幕式建筑排版 (`index.astro`)**：
  1. **Act 1 · 报头与刊首版（7:5 非对称网格）**：左侧强衬线 Display 标语与双 CTA；右侧「刊首特辑板」采用双层 tonal surface（上层刊首精选、下层四格实时数据标尺）。
  2. **Act 2 · 近期写作目录（01 / Recent Dispatches）**：`180px` 等宽时间/专题左侧轨道 + 正文摘要 + 阅读时长导引。
  3. **Act 3 · 专题与技术版图（02 / Topics & Core Domains）**：`1px` 发丝线 `3×2`（桌面）/ `2×3`（平板）矩阵，统一对齐头部序号与英文域副标题，底部呈现独立微标签芯片。
  4. **Act 4 · 开源与社区实践（03 / Open Source & Engineering Proof）**：`5:7` 自研项目与上游社区 PR 账本（含图标托盘与状态文字+圆点双重指示）。
- **博文归档时间轴 (`post/index.astro`)**：按年份分组/标尺化的检索台 + 实时匹配计数 + 折叠高/低频标签过滤墙。

---

## 3. 设计、开发与视觉审查防线（不可违背的红线）

1. **防横向溢出底线**：任何视口（最小测试到 `320px`–`375px`）不得出现页面级 `documentElement.scrollWidth > clientWidth`。超宽数据表必须由 `.table-wrapper` 包裹、代码块由 `pre` 横向滚动、Mermaid 图由 `.mermaid-svg-wrap` 承载；绝不在 `html`/`body` 上用 `overflow-x: hidden` 掩盖溢出。
2. **禁止文字截断标题**：正文 H1/H2/H3 标题禁止使用单行 `truncate` 截断（面包屑末端与短索引关键词除外）。
3. **禁止破坏受保护资产**：`public/CNAME`、`public/robots.txt`、`public/BingSiteAuth.xml`、微信及 IndexNow 校验文件禁止修改。
4. **必须双主题 + 三端实机渲染验证**：任何样式或组件改动后，必须经过 `npm run check && npm run build && npm run seo:check`，并执行 `python3 scripts/visual-audit.py` 在 Desktop (`1440×900`)、Tablet (`768×1024`)、Mobile (`375×812`) 的 Light/Dark 模式下实际渲染截图与检查。
