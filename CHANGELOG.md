# Changelog

## [Unreleased] - 2026-12-19

### 分功能通知开关（群主/管理员粒度控制）

- `notice_state.json` 升级为每群按功能键存布尔；旧「整群一个布尔」键按整群开/关读取（读旧写新，未迁移群默认全开，首次写入惰性展开为全部功能键）。
- 新增 `welcome 设置`：发送本群状态卡，逐功能列出开关状态，每功能一枚切换按钮（复用 Gensokyo `interaction` 回调链路，回调数据 `amia_welcome:toggle:<功能>`，label 动词开头且 ≤10 字符）。
- 新增文本命令 `welcome 开|关 入群欢迎|退群提示`；旧四条全句命令与通知卡上的单向关闭按钮保持兼容。
- 权限：仅群主/管理员可操作（SU 不受限）；非管理员不再静默，回发权限说明与下一步。通知本体文案保留瑞希人设，开关交互文案为平实直陈。
- 发送点按功能键判定：关闭即静默跳过（不发送、不查询资料、不回执），逐功能互不牵连。
- 新增 `tests/test_feature_toggles.py` 开关矩阵；README 指令表与状态文件说明同步。

## [Unreleased] - 2026-12-18

### 按钮回调文本回退提示（UX 审计 A5）

- 非管理员点击关闭按钮时不再静默拒绝，改为回发「仅群主或管理员可以关闭本群入群/退群通知」文本提示（成功关闭与幂等重复点击路径原本已有回复）。
- 其余静默 return（非本插件按钮回调、缺少群/用户标识、群级开关关闭时的成员通知跳过）保留静默并在源码注明理由。
- README 部署要求同步更新：说明三类回调路径均有群文本兜底反馈。

## [Unreleased] - 2026-09-04

### 内联键盘按钮与群级通知开关

- Markdown 消息段内嵌 QQ 官方内联键盘按钮（Gensokyo Release010 的 `data.data.keyboard`），替换旧的 `┌─│` 文本模拟按钮。
- 按钮为回调类型（`action.type=1`），仅群主/管理员可点（`permission.type=1`），点击弹出确认 modal。
- 新增 `interaction` notice 处理：按钮回调经双保险角色校验后关闭对应群通知，best-effort 回复确认消息。
- 新增群级通知开关状态文件 `notice_state.json`（可用 `WELCOME_NOTICE_STATE_FILE` 覆盖路径），入群/退群独立控制，缺失视为开启，写入采用临时文件 + `os.replace` 原子替换。
- 新增文本命令「关闭/开启入群通知」「关闭/开启退群通知」（仅群主/管理员，priority=2、block=True）。
- GIF 与静态图上传失败路径统一为原生图片段 + Markdown 段，三条消息路径全部携带键盘。
- 插件内不实现 `put_interaction` ack；部署侧建议开启 `auto_put_interaction: true` 并在 `text_intent` 中包含 `InteractionHandler`。

### 范围

本轮只修改欢迎插件：内联键盘按钮、群级通知开关、interaction 回调与文本命令，配套测试与文档；未触及 maimai sync 或 amia-core。

## [Unreleased] - 2026-07-22

### Gensokyo 成员事件消息

- 保留原始 `[CQ:member]` 段，并按 `member + at + markdown` 顺序发送入群消息。
- 通过 `get_group_member_info` 获取显示名，通过 `get_avatar` 获取头像直链，失败时使用 QQ 头像 CDN 降级。
- 使用 Markdown 图片尺寸语法 `#35px #35px`，避免头像占满消息。
- 保留随机入群、离群文案；机器人自身事件不会发送。
- notice matcher 使用 `block=False`，不阻断其他插件处理成员事件。
- 移除旧的 `D:\HongXingBot` 本地图片依赖和旧的本地图片发送路径。

### 远端同步

- 合并 GitHub `main` 上先于本地提交到达的 8 个欢迎插件提交，保留远端的配置、测试、文案和 CQ 成员段处理。

### 范围

本轮只整理欢迎插件入口和成员事件消息，不修改 maimai sync 或 amia-core；头像获取仍由欢迎插件自己的 `get_avatar` 调用负责。
