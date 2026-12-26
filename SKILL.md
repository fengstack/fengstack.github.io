---
name: frontend-design-system
description: >-
  Unified frontend design system and visual QA workflow synthesizing Apple HIG,
  Google Material Design 3, Microsoft Fluent 2, and IBM Carbon Design System.
  MUST be invoked before creating or modifying any UI, layout, CSS, or frontend
  component: reads DESIGN.md tokens, enforces 4px spacing and responsive
  breakpoints, renders pages across desktop/tablet/mobile viewports, inspects
  screenshots, and auto-fixes layout, whitespace, hierarchy, or overflow issues.
---

# SKILL.md · 跨平台前端设计规范与视觉闭环工作流

> 适用于 **Codex**、**Claude Code**、**Muse** 与 **Antigravity**。
> 完整设计规范与 Token 真相源见仓库根目录 [`DESIGN.md`](./DESIGN.md)；四大官方规范对比参考见 [`.agents/skills/frontend-design-system/references/design-systems-matrix.md`](./.agents/skills/frontend-design-system/references/design-systems-matrix.md)（若 `.agents/` 未同步，可直接参考下文选型矩阵）。

---

## 1. 四大官方设计规范选型与融合矩阵

在创建或重构任何前端项目前，Agent 必须先分析项目的**产品定位、目标用户与技术栈**，从以下四大规范中选择主锚点并固化为 `DESIGN.md`：

| 官方设计规范 | 核心能力与工程准则 | 适用场景与在本项目中的角色 |
| :--- | :--- | :--- |
| **Apple Human Interface Guidelines (HIG)**<br>`developer.apple.com/design/human-interface-guidelines` | **视觉层级与内容退让**：强排版阶梯、充足负空间（Whitespace）、语义化明暗系统色、安全区（`env(safe-area-inset-*)`）、`44×44pt` 触控目标与零多余装饰。 | **内容出版物 / 个人品牌 / C 端优雅界面主锚点**。<br>在本项目中占 **40%**：决定整体阅读呼吸感、扁平装帧与触控基准。 |
| **Google Material Design 3 (M3)**<br>`m3.material.io/foundations/layout` | **响应式重构与吨位表面**：Compact (`<600`) / Medium (`600–839`) / Expanded (`840–1199`) / Large (`1200–1599`) / Extra-Large (`≥1600`) 五段断点、1–3 Pane 支架、Tonal Surface 色阶、`48×48dp` 触控舒适区。 | **跨端自适应 Web App / 卡片与多窗格应用**。<br>在本项目中占 **25%**：驱动三端布局重构、`bg → surface` 色阶与 `680px` 行宽控制。 |
| **Microsoft Fluent 2**<br>`fluent2.microsoft.design/layout` | **4px 间距体系与交互状态机**：严格 `4px` 倍步（`2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64`）、`@container` 容器响应、圆角等级、`Rest/Hover/Active/Focus/Selected` 状态语法与浮层双层阴影。 | **组件库精度、微交互与表单/弹窗规范**。<br>在本项目中占 **20%**：规范全站 `4px` 间距、`180ms` 交互曲线与弹窗投影隔离。 |
| **IBM Carbon Design System**<br>`carbondesignsystem.com/building-blocks/...` | **2x Grid 与高密度信息秩序**：Editorial Model vs. Product/High-Density Model、`12` 列非对称栅格（`7:5`/`5:7`）、`1px` 发丝线网格、三线表（Booktabs）、`tabular-nums` 等宽数字、高密度模块与外围留白的平衡。 | **复杂数据展示、企业控制台、技术文档与账本型模块**。<br>在本项目中占 **15%**：规范主题矩阵、PR 账本、代码头与技术表格。 |

---

## 2. 标准六步闭环工作流 (Design → Develop → Render → Screenshot → Review → Fix)

每次开发新页面或修改前端样式、组件、布局时，**必须按顺序完整执行以下 6 个步骤**：

```text
[1. 读取 DESIGN.md 与选型]
         ↓
[2. 按 Design Tokens 编码]
         ↓
[3. 类型检查 + 生产构建]  ──▶  npm run check && npm run build && npm run seo:check
         ↓
[4. 三端真实渲染与截图]    ──▶  python3 scripts/visual-audit.py --out /tmp/visual-audit
         ↓
[5. 多模态视觉与 DOM 审查]  ──▶  审视 Desktop(1440) / Tablet(768) / Mobile(375) + Light/Dark
         ↓
   是否有视觉/溢出/对齐缺陷？
     ├── 是 ──▶ [6. 主动定位修复源码] ──▶ 回到步骤 [3] 重新验证
     └── 否 ──▶ 校验全部 PASS，交付 / 提交 Git
```

### Step 1 · 强制前置阅读 (Design)
- 在编辑任何 `.astro` / `.css` / `.tsx` / `.vue` / `tailwind.config.*` 文件前，**必须先读取 `DESIGN.md`**。
- 若当前任务引入新组件或新页面，先对照 `DESIGN.md` 第 2 节确认其：
  - 容器最大宽度与响应式断点行为；
  - 色彩 Token（Light / Dark / Forced Colors）；
  - `4px` 步进内外边距与圆角等级；
  - 交互五态与最小触控尺寸。

### Step 2 · Token 化开发 (Develop)
- 严禁硬编码 `#000`、`#fff` 或脱离 `DESIGN.md` 的任意像素值；统一使用 CSS Variables 与 Tailwind 语义 Token。
- 严格遵守防溢出与排版红线：
  - 宽表格必须包裹在可横向滚动容器（`.table-wrapper`）中；
  - 长 URL / 行内代码使用 `overflow-wrap: anywhere`，正文使用 `overflow-wrap: break-word`；
  - 标题使用 `text-wrap: balance`，绝不对正文章节标题做截断；
  - 触控端主按钮/图标按钮热区 ≥ `40–44px`；所有链接芯片/标签胶囊高度 ≥ `24px`（WCAG 2.5.8）。

### Step 3 & Step 4 · 真实渲染与三端截图 (Render & Screenshot)
执行本地构建与自动渲染审计脚本（基于无头 Chromium / Playwright 驱动真实静态产物 `dist/`）：

```bash
npm run check && npm run build && npm run seo:check
python3 scripts/visual-audit.py --out /tmp/visual-audit
```

覆盖矩阵：
- **桌面端 (Desktop)**：`1440×900`（Light & Dark）
- **平板端 (Tablet)**：`768×1024`（Light · Touch）
- **移动端 (Mobile)**：`375×812`（Light & Dark · 2x DPR Touch）
- **动态交互态**：站内搜索弹窗（`#searchModal`）与移动端抽屉菜单（`#mobileMenu`）

### Step 5 · 视觉审查标准 (Visual Review)
必须亲自查看生成的截图图片（而非只看脚本退出码），重点排查：
1. **横向溢出**：任何视口均不可出现 `scrollWidth > clientWidth` 或元素越出屏幕右边界。
2. **元素错位**：多行标题与前置小图标是否错位（应顶部对齐 `items-start`）？多列网格卡片头部基线是否齐平？页脚窄屏是否居中对称？
3. **截断与重叠**：移动端副信息（如阅读时长、标签、搜索输入框 placeholder）是否被意外省略为残字（如 `约 1...`）？是否存在原生与自定义双关闭按钮重叠（`× ×`）？
4. **留白与视觉层级**：章节之间留白是否显著大于卡片内部留白？Dark 模式下文本、边框、Logo 托盘与图表是否清晰？
5. **触控热区**：平板/手机端按钮与可点击标签是否达到最低无障碍与人体工学尺寸？

### Step 6 · 主动修复与闭环重验 (Auto-Fix & Re-Verify)
发现任何上述问题时，**不得仅口头提示建议**，必须直接修改源码修复根因，并重新执行 Step 3–Step 5 直到 `visual-audit.py` 输出 `Issues: 0, Warnings: 0` 且所有截图目视审查无瑕疵。

---

## 3. 多 Agent 工具接入说明

- **Antigravity**：已在工作区 `.agents/skills/frontend-design-system/` 与全局 Skill 库中注册为 `frontend-design-system`，并在 `AGENTS.md` 中设为前端任务必读规范。
- **Codex / Claude Code / Muse**：自动扫描仓库根目录 `AGENTS.md`、`SKILL.md`、`DESIGN.md` 及 `.agents/skills/frontend-design-system/SKILL.md` 并触发本工作流；也可在提示词中直接引用 `@DESIGN.md`、`@SKILL.md` 或 `/frontend-design-system`。
