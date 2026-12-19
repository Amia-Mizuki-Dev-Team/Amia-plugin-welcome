# Amia-plugin-welcome

面向 Gensokyo-NewQQ Release010 的 NoneBot2 入群与离群通知插件。

## 规范遵循

本插件遵循并依照 [Amia-Docs-Technical-Specifications](https://github.com/Amia-Mizuki-Dev-Team/Amia-Docs-Technical-Specifications/releases/tag/spec-v1.2) 进行构建。

- 遵循级别：部分遵循（含例外）
- 规范版本：spec-v1.2
- 例外清单：SPEC-3.1, SPEC-3.2, SPEC-4.5, SPEC-7.1, SPEC-9.1, SPEC-2.3
- 最后核对日期：2026-12-19

例外按 SPEC-13.4 过渡例外形态登记（条款 | 影响角色 | 收敛触发条件 | owner | 期限 | 状态）：

- 生态共性：
  - SPEC-3.1 | 组件仓库与依赖组件 | 生态目录命名整改批次完成重命名与全部调用点迁移 | owner: 生态治理 | 期限: 生态合规整改项目 | 状态: 过渡。仓名含大写与连字符，不符合目录名约束；全生态同形，重命名属破坏性变更，短期无法单仓收敛。
  - SPEC-3.2 | 组件维护者 | 治理确定 NoneBug / pytest 迁移方案 | owner: 生态治理 | 期限: 生态合规整改项目 | 状态: 过渡。`tests/` 以 Python 标准库 unittest 编写；部署 venv 未安装 nonebug，nonebot 2.5.0 亦无官方 nonebot.tests。
  - SPEC-4.5 | 安装执行者 | 治理裁定依赖声明载体归属 | owner: 生态治理 | 期限: 生态合规整改项目 | 状态: 过渡。本仓无 `pyproject.toml` 与 `requirements.txt`；Python 依赖版本锁以部署根为准，属工作区治理裁定。
- 本仓结构性偏离：
  - SPEC-7.1 | 本组件存储 | 存储层收敛整改批次落数据目录 | owner: welcome 维护者 | 期限: 生态合规整改项目 | 状态: 过渡。群级开关以 `notice_state.json` 持久化在仓库目录内，未走统一存储层。
  - SPEC-9.1 | 消息输出 | 契约层统一渲染入口落地 | owner: welcome 维护者 | 期限: 生态合规整改项目 | 状态: 过渡。入群与离群文案在 handler 内手拼 markdown 与键盘。
  - SPEC-2.3 | 上游服务与宿主 | 上游双实现分列验证条件具备 | owner: welcome 维护者 | 期限: 生态合规整改项目 | 状态: 过渡。`compatibility.yml` 为单键结构，未按上游双实现分列登记。

其余不符合项见生态合规整改项目（逐项修复中），不登记为例外。

## 功能

- 监听 OneBot V11 `GroupIncreaseNoticeEvent` 和 `GroupDecreaseNoticeEvent`；
- 保留字符串/OpenID 形式的 `user_id`，不强制转换为整数；
- 入群从 `welcome_memes/` 随机选择图片，离群从 `leave_memes/` 随机选择图片；
- 入群和离群分别使用晓山瑞希风格的随机中文文案；
- Markdown 消息段内嵌 QQ 官方内联键盘按钮，群主/管理员可一键关闭本群对应通知；
- 入群欢迎与退群提示按功能粒度独立开关（设置卡按钮、`welcome` 命令族或旧全句命令），默认开启；
- 图库为空或图片读取失败时仍发送 `@成员 + 文案`；
- 不会把成员头像当作欢迎表情包；
- notice matcher 使用 `block=False`，不会阻断其他插件处理成员事件。

## Release010 消息路径

静态图片（PNG、JPG、JPEG、WebP）会先调用 Gensokyo `/uploadpicv2`，成功后以 Markdown 图片发送：

```text
Markdown @成员
Markdown 图片
随机文案
```

Markdown 图片尺寸从源文件读取，并在最大 `320 × 400` 范围内等比例缩放，不会强行拉伸成长图。

GIF 不嵌入 Markdown 图片，因为 QQ Markdown 卡片通常只显示首帧。GIF 使用原生图片段保留动画，并在同一条消息中追加 Markdown 的 `@成员 + 文案`：

```text
原生 GIF 图片段
Markdown @成员 + 随机文案
```

如果上传接口不可用，静态图片回退为原生图片段；GIF 始终可以使用本地字节回退。降级不会改用成员头像。

所有消息路径（纯 Markdown 卡片，或原生图片段 + Markdown 段的组合）都会在 Markdown 段内嵌内联键盘按钮。

## 按钮与群级开关

通知消息的 Markdown 段内嵌一个 QQ 官方回调按钮（入群为「关闭入群通知」，退群为「关闭退群通知」）：

- 样式：灰色线框（`render_data.style=0`），点击后显示「已关闭」；
- 权限：仅群主/管理员可点（`permission.type=1`），由官方客户端强制执行；
- 交互：点击弹出确认 modal，确认后插件切换本群对应功能并回发一张最新状态卡（以最新下发的卡为准，旧卡按钮自然失效）；
- 回调数据：入群为 `amia_welcome:close:welcome`，退群为 `amia_welcome:close:leave`。

文本命令（仅群主/管理员，SU 不受限；发送即生效，重复操作幂等；非管理员收到权限说明）：

| 命令 | 作用 |
| --- | --- |
| `welcome 设置` | 发送本群状态卡：逐功能列出开关，每功能一枚切换按钮（label 动词开头，点击即切换并回发新卡） |
| `welcome 开 入群欢迎` | 开启本群入群欢迎 |
| `welcome 关 入群欢迎` | 关闭本群入群欢迎 |
| `welcome 开 退群提示` | 开启本群退群提示 |
| `welcome 关 退群提示` | 关闭本群退群提示 |
| `关闭入群通知` / `开启入群通知` | 旧全句命令，等价于 `welcome 关/开 入群欢迎` |
| `关闭退群通知` / `开启退群通知` | 旧全句命令，等价于 `welcome 关/开 退群提示` |

设置卡按钮的回调数据为 `amia_welcome:toggle:welcome` / `amia_welcome:toggle:leave`，与通知卡上的单向关闭按钮区分；两类按钮均走同一条 `interaction` notice 回调链路。

开关状态保存在插件目录下的 `notice_state.json`（结构 `{"<群ID>": {"welcome": true, "leave": true}}`，缺失的群/键一律视为开启；旧版「整群一个布尔」键按整群开/关读取，首次写入时展开为全部功能键，未触碰的功能保持旧值），写入采用临时文件 + `os.replace` 原子替换。路径可通过环境变量 `WELCOME_NOTICE_STATE_FILE` 覆盖。

## 部署要求

- Gensokyo `config.yml` 的 `text_intent` 必须包含 `InteractionHandler`，否则按钮回调根本不会转发给插件（点击无任何效果）；
- 建议开启 `auto_put_interaction: true`（该官方 API 权限需向 QQ 官方申请）。插件内不做 `put_interaction` ack；未开启该配置时，点击按钮后客户端按钮态会转圈超时，但开关状态仍会正常生效；成功切换回发最新状态卡，幂等重复点击、非管理员拒绝（含角色查询异常 fail-closed）、状态文件读写失败（「暂不可用」）均回发群文本提示作为兜底反馈；
- 按钮关闭成功后若本群仍收到通知，核对 interaction notice 的 `group_id` 与成员事件 `group_id` 是否同一 id 空间（对照日志中的 `real_group_id`，缺失时记为 `-`）。

## 图库

默认目录：

```text
Amia-plugin-welcome/
├── welcome_memes/   # 入群表情包
└── leave_memes/     # 离群表情包
```

支持扩展名：

```text
.png .jpg .jpeg .webp .gif
```

目录会递归扫描。空文件和不支持的扩展名会被忽略。

## 配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WELCOME_MEME_DIR` | 插件目录下的 `welcome_memes` | 入群图库目录 |
| `LEAVE_MEME_DIR` | 插件目录下的 `leave_memes` | 离群图库目录 |
| `GENSOKYO_IMAGE_UPLOAD_URL` | `http://127.0.0.1:15630/uploadpicv2` | Gensokyo 图片上传接口；设为空可禁用上传 |
| `WELCOME_NOTICE_STATE_FILE` | 插件目录下的 `notice_state.json` | 群级通知开关状态文件 |

Token、Cookie、数据库、日志和真实聊天数据不得放入图库或提交到仓库。

## 使用

插件加载后无需用户指令。收到成员加入或减少事件时自动发送通知。

当前没有实现：

- 自定义文案文件；
- 区分主动退群与被移除；
- 机器人自身事件过滤。

上述能力不得在未实现前写成已支持。

## 测试

本地运行测试需要安装 `nonebot2`、`nonebot-adapter-onebot`、`pillow`、`httpx`。注意：系统 Python 若同时混装了 nonebot1，会与 nonebot2 的 `nonebot.adapters` 命名空间冲突，请使用干净的 venv 运行：

```powershell
pip install nonebot2 nonebot-adapter-onebot pillow httpx
python -m unittest discover -s tests -v
python -m compileall -q .
git diff --check
```

CI（`.github/workflows/test.yml`）会在编译与运行测试前自动安装上述依赖。

离线测试覆盖字符串/OpenID 身份、原生消息段、Markdown 图片、尺寸比例、GIF 与 Markdown 混合消息、内联键盘按钮结构、群级开关状态读写与坏文件容错、按钮回调解析、文本命令匹配、独立入群/离群图库和空图库降级；分功能开关矩阵另覆盖 `welcome` 命令族解析与防劫持、管理员逐功能开/关、非管理员拒绝、SU 不受限、设置卡与切换按钮结构、旧整群布尔键迁移（读旧写新）、关后发送点静默、状态持久化重载。

真实 QQ 客户端中的 Markdown、GIF 动画、图片上传和成员事件仍必须在对应 Gensokyo Release010 环境实机确认；未执行时保持 `NOT RUN`。

## 兼容状态

自动化证据记录在 `compatibility.yml`。只有实机验证通过的模式才能标记为 `verified`，离线测试不能代替 QQ 客户端验证。

## 代码核验与十月状态（2026-10-14）

入群、退群分别使用 `welcome_memes/` 与 `leave_memes/` 图库，监听 OneBot v11 群成员事件。静态图片与 GIF 的发送路径不同，图片上传失败有回退逻辑；群级开关及权限必须在实际环境中验证。2026-10-01 至 2026-10-14 默认分支未发现新提交。
