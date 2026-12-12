# Arcadegent 前端设计规范

> 版本：v0.3.1 · 状态：已确认
> 适用：`apps/web/` 全部界面，包括地图、抽屉、弹层与对话界面
> 来源：基于 [Frontend Rules That Get AI to Build Clean Interfaces](https://zacharyzhang.com/blog/ai-frontend-design-rules) 的五个模块，结合本项目最终确认的 paper + sage + 暖色点缀方案调整。

这份规范用于约束 AI 与人类产出的界面：先保证干净、克制、可验收，再谈风格。它不覆盖聊天正文、地图瓦片和数据内容本身，只约束页面框架、组件与交互。

---

## 0. 适用原则

- 新代码必须遵守；修改既有页面时“改到哪、收敛到哪”，不要求一次性重构。
- **颜色只从第 2 节色板取用**，不新增、不近似、不临时发挥。落地时将色板写入 `styles.css` 的 token，组件使用语义类，禁止在组件里硬编码色号。
- 全站为浅色纸感界面。`ink` 只用于文字、图标和 1px 描边；**禁止深色大面积填充**：不出现深色导航、页脚、卡片、弹层、代码块或深色填充按钮。
- 与可访问性冲突时优先保证可读性；解决方式是调整字号、字重、对比色角色，不是引入黑色或深色背景。
- 视觉验收以浏览器真实渲染结果为准，不以代码里写的数值为准（见第 6 节）。

---

## 1. 布局与信息层级

- **禁止盒中盒**：卡片内部不得再嵌卡片；同一视觉分组最多一层容器（`card` 或 `border` 二选一，不要叠加）。
- **禁止装饰性分割线**：不用横线、竖线把页面切碎；相邻条目靠间距或极浅分隔线区分，二选一。
- **禁止说明性小字**：不在标题、标签、按钮旁添加副标题、slogan、辅助说明或“解释这个界面”的文案。层级用对齐、间距和字号表达。
- 分组优先使用留白与对齐，不用边框和底色。
- 地图页同一时刻只允许一个主浮层（popup / 抽屉 / 面板）；打开详情抽屉时不再叠加二级卡片或第二个浮层。
- 弹层、抽屉、Toast 复用现有层级与 `isolation` 策略，禁止新造 `z-[9999]` 之类的魔法值。
- **关键数据不按钮化**：库存、距离、数量等关键数据使用行内 `strong` 强调，不加底、不做胶囊、不做成按钮。
- **状态标签与操作按钮分离**：“营业中”这类状态用无边框暖色胶囊；可点击的筛选 chip 才使用交互样式，两者不要混用。

**例外**：表单校验、错误提示、空状态、数据口径说明、地图版权/来源、AI 对话正文属于必要信息，不受“禁止说明文字”约束。例外文案控制在单行或一个短句内。

---

## 2. 色彩、色板与留白

### 2.1 色板（唯一允许的颜色来源）

| 色板名 | 色号 | 角色 | 建议 token | 使用说明 |
| --- | --- | --- | --- | --- |
| `paper` | `#F6F3DE` | 页面背景 | `--background` | 全站唯一页面底色，**纯色、不渐变** |
| `paperLight` | `#FCFAF0` | 卡片、面板、输入框、浮层 | `--card` / `--popover` | 最亮表面；大面积不使用纯白 `#FFFFFF` |
| `ink` | `#121A18` | 标题、强文本、链接、焦点、1px 描边 | `--foreground` / `--heading` / `--ring` | 深色只用于文字、图标和细线，不用于大面积填充；对 sage 约 9.4:1 |
| `muted` | `#5B6F68` | 正文、次要文字、默认图标 | `--body` / `--muted-foreground` | 全站正文色；对 paper / paperLight 均达到 AA |
| `sage` | `#A9C68C` | 主按钮底部阴影、图表、进度、装饰 | `--sage` | 不承载文字，不用于关键操作 |
| `sageSoft` | `#DCE8CA` | 边框、输入框、选中背景、主按钮 hover | `--border` / `--input` / `--accent` | 浅色结构色 |
| `sageGhost` | `#EAF1DD` | 主按钮底色、hover 背景、浅表面 | `--sage-ghost` / `--muted` | 低强度交互底色 |
| `highlight` | `#DC9B2C` | 暖色强调边框、图标边框、装饰 | `--highlight` | **不用于纸色上的文字**，不用于大面积填充 |
| `highlightSoft` | `#FFF4DD` | 暖色标签底、按钮图标底 | `--highlight-soft` | 与 `highlight` 配套 |
| `highlightForeground` | `#8A6426` | 关键数据文字、标签文字、暖色图标 | `--highlight-foreground` | 与 `highlight` 配套 |

补充约束：

- 不使用纯黑 `#000000`、中性近黑 `#181818` 及深灰、深蓝、深紫、深棕、深青色块或文字；`ink #121A18` 是唯一允许的深色文字/描边色（带绿色底调），且不用于大面积填充。不使用纯白 `#FFFFFF` 做大面积背景。
- 正文 `muted` 选用 `#5B6F68`：对 `paper` 约 4.8:1、对 `paperLight` 约 5.1:1，满足 WCAG AA；`#6E7C69` 在同样背景下只有约 4.0–4.2:1，未采用。
- `highlight #DC9B2C` 是暖色**结构色**，不直接作为文字色；暖色文字只用 `highlightForeground #8A6426`。
- 不新增语义不明的颜色。删除、错误等状态暂时用 `ink` 文字 + 图标 + 明确文案表达，独立语义色待评审。
- 页面和地图外围使用 `paper` 纯色，卡片/面板使用 `paperLight`；地图瓦片、第三方图片和品牌 Logo 不受色板限制，其上的自制控件仍须遵守本规范。

### 2.2 配色规则

- **90 / 10 配色**：约 90% 的视觉面积使用 `paper`、`paperLight`；`sage`、`sageSoft`、`sageGhost` 与暖色三件套合计约占 10%。
- sage 是主强调色系，暖色是点缀；暖色不构成第三种大面积品牌色。暖色填充元素同屏建议不超过 2–3 处；暖色文字可随关键数据出现，但不得聚集成大片暖色区域。
- **禁止渐变**：页面、卡片、按钮、文字、边框、遮罩全部使用纯色，不使用 `linear-gradient`、`radial-gradient`、mesh 或多色重叠。
- **禁止深色大面积填充**：没有深色导航、页脚、表头、卡片、弹层、代码块或深色填充按钮；主按钮也不使用深色底。
- **阴影**：卡片/列表可使用极浅的 sage 色调阴影（如 `0 8px 24px rgb(98 139 76 / 0.08)`，仅作低透明度派生色，不视为色板色）；主按钮使用 `0 4px 0 var(--sage)` 的底部硬阴影；禁止黑色或深色阴影。
- **文字对比度**：
  - `ink` 对 `paper` 约 15.8:1、对 `sage` 约 9.4:1；
  - `muted` 对 `paper` 约 4.8:1、对 `paperLight` 约 5.1:1，达到 WCAG AA 4.5:1；
  - `highlightForeground` 对 `highlightSoft` 约 4.9:1，可用于暖色标签文字；
  - `ink` 对 `sageGhost` 约 15.3:1，主按钮文字清晰；
  - `highlight #DC9B2C` 对 `paper` 约 2.1:1，**永远不用于文字**。

### 2.3 留白

- 在常见网页密度基础上放大留白：
  - 组件内边距不小于 16px，卡片/面板建议 20–24px；
  - 区块间距不小于 32px；
  - 相邻可点击元素间距不小于 8px；
  - 宁可留空，不用无意义内容填满。

---

## 3. 字体、网格与图标

- **字体**：沿用 `--font-sans`（PingFang SC / 系统字体栈），不引入 Geist 或额外的网络字体，保证中文渲染与零字体请求。代码使用 `--font-mono`。
- **文字颜色**：页面标题、区块标题、卡片标题、会话列表的会话概要标题使用 `ink`；聊天 Markdown 的 `strong` / `b` 标记也使用 `ink` 并加粗到 700。正文与次要信息使用 `muted`；关键数据与状态标签文字使用 `highlightForeground`。不使用纯黑、深灰或降低不透明度制造灰字。
- **字号与字重**：
  - 页面标题：24–28px / 700（移动端可 22–24px）；
  - 区块标题：18px / 700；
  - 卡片或列表标题：16px / 600；
  - 正文：16px / 400；高密度列表可用 14px / 400–500；
  - 辅助信息：14px / 400；
  - 状态标签：12px / 500，仅表状态；
  - 关键数据：14–16px / 600，行内强调，不加背景和容器。
- **行高**：标题 1.25–1.35，正文 1.5–1.75。
- **4px 网格**：所有间距、尺寸、圆角半径必须是 4px 的整数倍。禁止 7px、13px 之类任意值，也禁止用 `[13px]` 绕过网格（图标内部 SVG 坐标除外）。
- **圆角**：按层级取 8 / 12 / 16px；大型浮层或特殊展示可用 24px。同一页面不超过三档；主按钮 12px，按钮内暖色图标 8px；胶囊形仅用于状态标签、筛选 chip 和头像。
- **图标**：统一使用 `lucide-react`，不混用第二套图标库，不用 emoji 充当图标。
  - 默认色 `muted`，激活态 `ink`；
  - 字形默认 18px，`strokeWidth={1.5}`；
  - 视觉上放进 24×24 的透明容器居中，保证一排图标基线一致；
  - 可选尺寸仅 16 / 18 / 20 / 24px；
  - 主按钮内的暖色图标容器为 28×28、8px 圆角、`highlightSoft` 底、1px `highlight` 边框、18px 字形、`highlightForeground` 颜色；
  - 移动端可点击图标的热区不小于 44×44px（视觉尺寸可以更小）。
- **触控目标**：移动端按钮与行内操作热区不小于 44×44px；桌面端不小于 32×32px。
- **代码块**：聊天中的代码块使用 `sageGhost` 背景 + `ink` 文字，不使用深色代码块。
- **链接**：使用 `ink` 文字 + 2px `sage` 下划线，hover 时加 `sageGhost` 背景；不要用 `sage` 或 `highlight` 直接作为浅底上的正文链接色。

---

## 4. 核心组件

### 4.1 主按钮（按压感圆角按钮）

- 12px 圆角，`sageGhost` 底色，1px `ink` 边框，`ink` 文字。
- 底部 `0 4px 0 sage` 硬阴影；hover 抬升 1px、阴影变为 5px；active 下压 4px、阴影归零。
- 不使用深色填充，不使用渐变，不使用模糊阴影。
- 主按钮内的图标放进暖色小容器：`highlightSoft` 底 + 1px `highlight` 边框 + `highlightForeground` 图标。

```css
.button-primary {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 48px;
  padding: 12px 20px;
  border: 1px solid #121A18;
  border-radius: 12px;
  background: #EAF1DD;
  color: #121A18;
  font-size: 16px;
  font-weight: 600;
  box-shadow: 0 4px 0 #A9C68C;
  transition: transform 120ms ease-out, box-shadow 120ms ease-out,
    background-color 160ms ease-out;
}

.button-primary:hover {
  background: #DCE8CA;
  transform: translateY(-1px);
  box-shadow: 0 5px 0 #A9C68C;
}

.button-primary:active {
  transform: translateY(4px);
  box-shadow: 0 0 0 #A9C68C;
}

.button-primary:focus-visible {
  outline: 2px solid #121A18;
  outline-offset: 3px;
}

.button-primary-icon {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border: 1px solid #DC9B2C;
  border-radius: 8px;
  background: #FFF4DD;
  color: #8A6426;
}
```

### 4.2 状态标签

- 状态标签（如“营业中”）是**无边框暖色胶囊**，不是按钮。
- `highlightSoft` 底色 + `highlightForeground` 文字，12px / 500，999px 圆角。
- 不使用边框、阴影、hover/active 状态；不可点击的状态标签不应表现得像按钮。
- 例外：图标右下角数量徽标使用 `highlightSoft` 底 + 1px `highlight` 边框 + `highlightForeground` 文字，并保留 `ring-card` 外圈，避免被复杂图标背景吞掉。

```css
.tag-warm {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 4px 12px;
  border: 0;
  border-radius: 999px;
  background: #FFF4DD;
  color: #8A6426;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
}
```

### 4.3 关键数据

- 库存、距离、数量等关键数据使用行内 `strong`，颜色 `highlightForeground`，字重 600。
- **不加底色、不加内边距、不做胶囊、不做按钮、不做成独立卡片**。
- 示例：“距离 1.2 km · **3 台空闲** · 更新时间 12:40”

```css
.meta strong {
  color: #8A6426;
  font-weight: 600;
}
```

### 4.4 次级按钮、输入框、卡片与列表

- 次级按钮：`paperLight` 底、1px `sageSoft` 边框、12px 圆角、`ink` 文字；hover 背景 `sageGhost`；默认无阴影。
- 输入框：`paperLight` 底、1px `sageSoft` 边框、12px 圆角、`ink` 输入文字；hover 边框 `sage`；focus 使用 `sage` 边框 + `sageGhost` 光晕 + 2px `ink` 焦点轮廓。
- 卡片：`paperLight` 底、1px `sageSoft` 边框、16px 圆角，可带极浅 sage 阴影；卡片内不再嵌套卡片。
- 列表：容器 `paperLight`；行 hover/focus 使用 `sageGhost`；行内次级操作默认隐藏，hover、focus 或触摸时出现；行标题 `ink`，行辅助信息 `muted`，行内关键数量使用 `highlightForeground` + 600。

---

## 5. 交互与菜单

- **按意图显示控件**：列表行内的次级操作（编辑、复制、删除等）默认隐藏，在 hover、键盘 focus、点击该行或进入该区域时出现。
  - 移动端没有 hover：主操作常显，次级操作收进“更多”菜单，禁止只靠 hover 才能触达关键入口。
  - 键盘用户必须能通过 Tab 到达并看到所有操作。
- **桌面多级菜单**（仅在实现多级菜单时适用）：同时实现打开延迟（约 150–200ms）、关闭延迟（约 300–400ms）和安全三角——指针从父项移向子菜单时，以指针当前位置与子菜单上下角构成三角形，指针在三角形内不切换菜单。
- **浮层与地图**：抽屉、弹层打开后按 Esc 可关闭，焦点返回触发元素；不得遮挡地图的必要控件和版权信息。
- **状态反馈**：hover 用 `sageGhost`，选中用 `sageSoft`，主按钮/焦点用 `ink` 与底部 sage 阴影；不使用颜色作为唯一状态信号，需同时有图标、文案或边框变化。
- **按钮按压反馈**：主按钮 hover 上抬 1px、active 下压 4px；反馈必须真实可见，不能只靠改色。
- **动效**：120–250ms、ease-out；遵守 `prefers-reduced-motion`（全局已有处理，不得绕过）。

---

## 6. 渲染验收

代码写完不等于界面完成。以下检查必须在真实浏览器中完成：

- 以浏览器真实渲染为准，检查对齐、换行、溢出、留白、重叠、滚动与安全区。
- 至少检查 375px（手机）、768px（平板/窄窗）和 1440px（桌面）三种宽度。
- 确认页面背景为 `paper #F6F3DE` 纯色，没有残留渐变、径向光晕或浅色之外的背景。
- 确认没有深色大面积填充；`ink` 只出现在文字、图标和 1px 描边中。
- 检查主按钮的默认、hover、active、focus 四态：12px 圆角、1px ink 边框、底部 sage 阴影、按压位移。
- 检查“营业中”标签为无边框暖色胶囊；检查“3 台空闲”等关键数据是行内 `strong`，没有变成胶囊或按钮。
- 地图相关改动需验证：浮层开合、标记选中态、抽屉与地图控件的遮挡关系。
- 网络请求状态码为 2xx，控制台无报错，无前端长期阻塞。
- 修复所有偏离 4px 网格的间距、非必要的嵌套边框、溢出的文字和被裁切的图标。
- 验收截图与说明归档到 `data/report/`；大型 feat/样式改动的 Lighthouse 报告按仓库约定一并保存。

---

## 7. AI 高频反模式速查

- 卡片套卡片，每层再加边框与阴影；
- 每个标题下面配一句解释性小字；
- 紫蓝渐变、发光描边、彩色阴影“科技感”；
- 深色填充按钮、深色导航/页脚/代码块；
- `body` 或卡片上叠加渐变、径向光晕；
- 8-bit / 像素风按钮作为默认风格（本项目已明确不采用）；
- 把 `highlight #DC9B2C` 直接当文字色；
- 把“3 台空闲”这类关键数据做成胶囊、徽标或按钮；
- 把状态标签做成看起来可点击的按钮；
- 一个页面混用三套图标或两套组件库；
- 随手写 `13px`、`18px` 间距，破坏 4px 网格；
- 关键操作只存在于 hover 中，移动端不可用；
- 菜单指针一划过就跳，子菜单抓不住；
- 只读代码数值就宣布“完成”，不打开页面截图检查。

---

## 8. 工程落地约定

- 使用语义类：`bg-background`、`bg-card`、`text-foreground`、`text-heading`、`text-muted-foreground`、`border-border`、`text-primary` 等；新增颜色必须先进 `styles.css` 的 token。
- 迁移 `styles.css` 时按下表替换旧 token：

```css
--background: #F6F3DE;        /* paper */
--foreground: #121A18;        /* ink：标题/强文本 */
--heading: #121A18;           /* ink：标题/强文本 */
--body: #5B6F68;              /* muted：正文 */
--card: #FCFAF0;              /* paperLight */
--card-foreground: #121A18;
--popover: #FCFAF0;
--popover-foreground: #121A18;
--primary: #121A18;           /* 链接/焦点/描边；不用于深色填充按钮 */
--primary-foreground: #FCFAF0;
--secondary: #EAF1DD;         /* sageGhost */
--secondary-foreground: #121A18;
--muted: #EAF1DD;             /* 注意：shadcn 的 muted 是表面色 */
--muted-foreground: #5B6F68;  /* 色板中的 muted 映射到这里 */
--accent: #DCE8CA;            /* sageSoft */
--accent-foreground: #121A18;
--border: #DCE8CA;
--input: #DCE8CA;
--ring: #121A18;
--sage: #A9C68C;
--sage-soft: #DCE8CA;
--sage-ghost: #EAF1DD;
--highlight: #DC9B2C;
--highlight-soft: #FFF4DD;
--highlight-foreground: #8A6426;
--button-primary-bg: #EAF1DD;
--button-primary-border: #121A18;
--button-primary-shadow: #A9C68C;
--code-block: #EAF1DD;
--code-block-foreground: #121A18;
```

- 同时删除 `--background-end`；不要引入 `--title-shadow` 或 `sageDeep` token；移除 `body` 上的径向/线性渐变，改为：

```css
body {
  color: #5B6F68;         /* muted：正文 */
  background: #F6F3DE;    /* paper */
}
```

- `--foreground` 现在表示 ink 强文本；正文使用 `--body`。组件里的 `text-foreground` 用于标题/强文本，正文继承 `body` 颜色，次要文字使用 `text-muted-foreground`。
- PWA 配置：`manifest.webmanifest` 的 `background_color` 使用 `paper #F6F3DE`，`theme_color` 使用 `sage #A9C68C`；`index.html` 的 `theme-color` 保持一致。修改 manifest 时同步递增 `sw.js` 的缓存版本，避免旧客户端继续使用旧配置。
- `--primary` 不再代表“深色填充主按钮”。现有使用 `bg-primary` 的填充按钮，迁移时改为第 4.1 节的 `.button-primary` 配方；不要把 `--primary` 当作大面积背景。
- 现有 `--destructive` 深红与新方案冲突，初版先不用于新界面；待确认破坏性语义的表达方式后再定。
- 优先复用 `components/ui/` 与 Radix primitives；新增基础组件前先确认现有组件能否覆盖。
- 不引入新的 UI 组件库、字体服务或图标库，除非在任务中明确说明理由并获得确认。
- 既有页面与新规范冲突时，在触碰该页面时顺手收敛，并在改动说明中注明范围。
- 地图瓦片、第三方图片和品牌 Logo 不受色板限制；其上的自制控件与标记必须使用本规范色板。

---

## 9. 评审清单

- [ ] 没有盒子套盒子，分组最多一层容器
- [ ] 没有解释性副标题与装饰性分割线
- [ ] 页面背景为 `paper #F6F3DE` 纯色，无渐变、无径向光晕
- [ ] 卡片/面板为 `paperLight`，没有大面积纯白
- [ ] 标题 `ink`、正文 `muted`，无纯黑文字
- [ ] 会话列表的会话概要标题使用 `ink`，时间等辅助信息保持 `muted`
- [ ] 聊天 Markdown 的 `strong` / `b` 标记使用 `ink` 700，正文保持 `muted`
- [ ] 没有深色大面积填充；`ink` 只用于文字、图标和 1px 描边
- [ ] 主按钮为 12px 圆角、1px ink 边框、sageGhost 底、底部 4px sage 硬阴影
- [ ] 主按钮 hover 上抬、active 下压，按压反馈真实可见
- [ ] “营业中”类状态标签为无边框暖色胶囊
- [ ] 图标数量徽标为暖色浅底 + 1px highlight 边框 + ring-card 外圈
- [ ] “3 台空闲”类关键数据为行内 strong，没有胶囊、底色或按钮感
- [ ] `highlight #DC9B2C` 只作装饰/边框，暖色文字统一用 `#8A6426`
- [ ] sage 与暖色均来自色板，面积约 10%
- [ ] 中文系统字体，字号与字重符合层级
- [ ] 所有间距与尺寸落在 4px 网格
- [ ] 圆角不超过三档；主按钮 12px，暖色图标容器 8px
- [ ] 图标统一 lucide、18px / 1.5 stroke、24×24 框
- [ ] 次级操作可键盘触达，移动端不依赖 hover
- [ ] 375 / 768 / 1440 宽度真实渲染通过，截图已归档

---

## 附录：与原文的取舍

| 原文规则 | 本项目处理 | 原因 |
| --- | --- | --- |
| 全文使用 Geist 字体 | 保留系统中文栈 | 避免网络字体与中文回退问题，沿用现有 token |
| 单一强调色 | sage 主强调 + 暖色小面积点缀 | 保留品牌辨识度，暖色只用于标签、关键数据和按钮图标 |
| 90% 中性黑/白/灰 | 90% paper / paperLight | 项目为浅色纸感界面，不用大面积深色 |
| Reicon 图标库 | 使用 lucide-react | 已有依赖，避免引入第二套图标体系 |
| 禁止一切渐变 | 严格执行，无例外 | `body` 也改为 `paper` 纯色 |
| 标题统一 18px | 增加页面级标题层级 | 18px 不适合作为页面主标题，组件内标题仍按 18px |
| 桌面菜单规则 | 仅在存在多级菜单时适用 | 本项目以移动端与地图交互为主 |
| Apple 极简参考 | 保留结构原则，色彩换成 paper + sage + 暖色 | 符合本项目品牌方向 |
| 8-bit / 像素风按钮 | 不采用 | 经预览确认不适合本项目；主按钮改为圆角、细边框与底部硬阴影 |
| 深色主按钮 | 不采用 | 主按钮使用 sageGhost 浅底 + ink 细边框 + sage 底部阴影 |

### 设计决策记录

- v0.1：按博客规则适配现有青绿 + 琥珀品牌色。
- v0.2：尝试纯 sage 纸感方案，取消深色文字和暖色；对比度不足，未采用。
- v0.3（当前）：paper / paperLight 表面，ink 标题，muted 正文；sage 作主强调，暖色三件套作小面积点缀；背景无渐变；主按钮采用圆角细边框 + 底部硬阴影的按压手感；像素风已否决。

初版先定“不犯错”的底线；后续可在此之上做单页风格探索与视觉打磨。
