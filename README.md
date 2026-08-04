# Amia-plugin-welcome

面向 Gensokyo-NewQQ Release010 的 NoneBot2 入群与离群通知插件。

## 功能

- 监听 OneBot V11 `GroupIncreaseNoticeEvent` 和 `GroupDecreaseNoticeEvent`；
- 保留字符串/OpenID 形式的 `user_id`，不强制转换为整数；
- 入群从 `welcome_memes/` 随机选择图片，离群从 `leave_memes/` 随机选择图片；
- 入群和离群分别使用晓山瑞希风格的随机中文文案；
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

Token、Cookie、数据库、日志和真实聊天数据不得放入图库或提交到仓库。

## 使用

插件加载后无需用户指令。收到成员加入或减少事件时自动发送通知。

当前没有实现：

- 群级开关；
- 自定义文案文件；
- 区分主动退群与被移除；
- 机器人自身事件过滤。

上述能力不得在未实现前写成已支持。

## 测试

```powershell
python -m unittest discover -s tests -v
python -m compileall -q .
git diff --check
```

离线测试覆盖字符串/OpenID 身份、原生消息段、Markdown 图片、尺寸比例、GIF 与 Markdown 混合消息、独立入群/离群图库和空图库降级。

真实 QQ 客户端中的 Markdown、GIF 动画、图片上传和成员事件仍必须在对应 Gensokyo Release010 环境实机确认；未执行时保持 `NOT RUN`。

## 兼容状态

自动化证据记录在 `compatibility.yml`。只有实机验证通过的模式才能标记为 `verified`，离线测试不能代替 QQ 客户端验证。
