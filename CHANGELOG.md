# Changelog

## [2026-12-20] - CI：挂接白皮书规范门禁

### Added

- 从白皮书真源 vendor 门禁脚本 `ci/spec_check.py` 与红线清单 `ci/spec-redlines.txt`（来源路径与更新方式见 `ci/SOURCE.md`）
- `.github/workflows/spec-gate.yml`：每次 push/PR 跑 `python ci/spec_check.py --component README.md --redlines ci/spec-redlines.txt`，红灯即告警（既有 `test.yml` 不动，并列运行）

## [Unreleased] - 2026-12-19

### 分功能通知开关（群主/管理员粒度控制）

- `notice_state.json` 升级为每群按功能键存布尔；旧「整群一个布尔」键按整群开/关读取（读旧写新，未迁移群默认全开，首次写入惰性展开为全部功能键）。
- 新增 `welcome 设置`：发送本群状态卡，逐功能列出开关状态，每功能一枚切换按钮（复用 Gensokyo `interaction` 回调链路，回调数据 `amia_welcome:toggle:<功能>`，label 动词开头且 ≤10 字符）。
- 新增文本命令 `welcome 开|关 入群欢迎|退群提示`；旧四条全句命令与通知卡上的单向关闭按钮保持兼容。
- 权限：仅群主/管理员可操作（SU 不受限）；非管理员不再静默，回发权限说明与下一步。通知本体文案保留瑞希人设，开关交互文案为平实直陈。
- 发送点按功能键判定：关闭即静默跳过（不发送、不查询资料、不回执），逐功能互不牵连。
- 新增 `tests/test_feature_toggles.py` 开关矩阵；README 指令表与状态文件说明同步。

### 审查修复轮（2026-12-19，基线 c916666）

- M1：状态读失败不再折成空 `{}` 回写——`FileNotFoundError` 视为合法空态，IO/JSON 损坏或格式异常时跳过本次落盘，`logger.exception` 记录，并向用户回「通知开关状态暂不可用…请稍后重试」；原子写盘保留。杜绝损坏文件叠并发写时整表清零他群开关。
- M2：按钮开关成功回包改为重发最新状态卡（语义=以最新下发的卡为准，旧卡按钮自然失效），不引入 `visited_label` 维护过期卡；卡上按钮 label 与最新状态一致。
- m1：按钮/命令的读-算-写整体移入 `_notice_state_lock`（`_mutate_notice_enabled` 原语），同刻双点击顺序翻转不丢翻转；新增双点击并发用例。
- m2：按钮入口角色查询异常由 fail-open 改为 fail-closed（拒操作 + 人话回执 + 下一步），与文本命令入口同语义。
- m3（不修，登记）：按钮回写键 `group_id` 与发送闸门读取键空间（`real_group_id`/openid）是否同键待真机核对，连同跨进程并发仅有原子 replace（进程内锁，按单进程部署接受）一并登记入 `compatibility.yml` 部署验收项。
- 文案 register 不变：通知本体保留瑞希人设，开关交互平实直陈+下一步；无新增红线。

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
