# 外部程序接口

接口版本：1

## 1. 概述

外部程序接口是桌宠在本机开放的一个 WebSocket / HTTP 接口，供用户自己编写的程序（下文称“外部程序”）连接。外部程序可以：

- 让守岸人播放一段音频、显示字幕或文本、执行一个动作（`say` 请求）；
- 实时收到用户在打字输入框和语音里对她说的话、播放开始和结束的回执，以及 DeepSeek 任务状态的变化（事件）；
- 查询她当前的状态、清空排队中的请求。

典型用法：外部程序把用户的话交给自己选择的大语言模型生成回复，用 GPT-SoVITS 等工具合成为角色的声音，再交给桌宠播放；或者用 Claude Code 等工具的 hook 抓取回复，让守岸人念出来。

约定：

- 接口只监听本机地址 `127.0.0.1`，不接受其他电脑的连接，也拒绝网页发起的请求。
- 程序第一次连接时，桌宠会弹窗请用户允许；允许后程序获得一个口令，之后凭口令连接。
- 接口只在本机内通信，不会让桌宠向外联网；桌宠也不保存任何模型密钥。使用哪个模型、人设和语音合成方式，以及由此产生的费用，都由外部程序负责。

## 2. 启用与地址

设置 → 拓展功能 → 选中「外部程序接口」→ 点「安装」；之后用详情顶部的「启用」开关打开或关闭。默认关闭。端口等设置在「设置」分页。

| 方式 | 地址（默认端口 47920，可在设置页修改） |
| --- | --- |
| WebSocket | `ws://127.0.0.1:47920/v1` |
| HTTP | `http://127.0.0.1:47920/v1/<请求类型>` |

两种方式共用一个端口。WebSocket 可以收发请求并接收事件；HTTP 只能发请求，适合一次性的脚本调用。

关闭开关后，接口停止监听，已连接的程序会被断开，排队中的请求会被丢弃。

## 3. 授权

1. 外部程序连接后发送 `hello` 请求，带上程序名 `app`。
2. 桌宠弹窗：“程序「<app>」请求连接外部程序接口……允许吗？”用户点击「允许」后，`hello` 的回复中包含口令 `token`；点击「拒绝」或 60 秒内没有答复，返回错误码 `denied`，并且 60 秒内来自同一程序名的授权请求会被直接拒绝。
3. 外部程序保存口令。之后每次连接时在 `hello` 中带上 `token`，就不会再弹窗。
4. 用户可以在设置页「已授权的程序」中撤销授权；该程序的连接会被立即断开，再次连接时需要重新授权。

桌宠只在 `settings.json` 中保存口令的 SHA-256 摘要，不保存口令原文。

## 4. WebSocket 消息格式

所有消息都是 UTF-8 编码的 JSON 文本帧。

请求（外部程序 → 桌宠）：

```json
{"type": "say", "id": "say-1", "data": {"text": "你好"}}
```

| 字段 | 说明 |
| --- | --- |
| `type` | 请求类型，见第 5 节 |
| `id` | 可选，请求编号（最多 64 个字符），回复中原样返回，用于对应请求和回复 |
| `data` | 请求参数，JSON 对象 |

回复（桌宠 → 外部程序）：

```json
{"type": "say.result", "id": "say-1", "ok": true, "code": "ok", "message": "", "data": {"request_id": "e804…", "position": 1, "queue": 1}}
```

事件（桌宠 → 外部程序，见第 7 节）：

```json
{"type": "event", "name": "speech.finished", "time": "2026-11-26T09:30:05+08:00", "data": {"request_id": "e804…", "reply_to": "", "app": "我的程序", "queue": 0, "audio": true}}
```

规则：

- 连接后的第一个请求必须是 `hello`（`ping` 除外），否则返回 `not_authenticated`。
- 桌宠会忽略请求中未定义的字段；外部程序也应忽略不认识的字段和事件，以便接口后续扩展。

### 错误码

| `code` | HTTP 状态 | 含义 |
| --- | --- | --- |
| `ok` | 200 | 成功 |
| `bad_json` | 400 | 消息不是有效的 JSON |
| `bad_request` | 400 | 缺少字段、字段类型或取值不正确，`message` 中写明原因 |
| `unknown_type` | 400 | 未知的请求类型 |
| `not_found` | 404 | HTTP 路径不存在 |
| `not_authenticated` | 401 | 没有发送 `hello`，或口令无效 |
| `denied` | 403 | 用户拒绝授权，或 60 秒内没有答复 |
| `forbidden` | 403 | 请求来自网页（带 `Origin` 请求头），或 `Host` 不是本机地址 |
| `too_large` | 413 | HTTP 请求体超过 32 MB，或 base64 音频解码后超过 20 MB。WebSocket 单条消息超过 32 MB 时，桌宠直接关闭该连接（关闭码 1009） |
| `unsupported_media_type` | 415 | HTTP POST 的 `Content-Type` 不是 `application/json` |
| `queue_full` | 429 | 队列已满，请稍后重试 |
| `internal` | 500 | 桌宠内部错误 |

## 5. 请求类型

### 5.1 `hello`：连接与授权

| `data` 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `app` | 字符串 | 是 | 程序名，1–40 个字符，显示在授权弹窗和设置页中 |
| `token` | 字符串 | 否 | 之前获得的口令 |

成功时回复的 `data`：`api_version`（接口版本）、`pet`（桌宠标识）、`app`、`requests`（支持的请求类型）、`events`（会推送的事件），以及仅在本次新授权时出现的 `token`。

### 5.2 `say`：让她说话或做动作

| `data` 字段 | 类型 | 说明 |
| --- | --- | --- |
| `text` | 字符串 | 纯文本，在气泡中显示；没有 `subtitle` 时也作为字幕。最多 1000 个字符 |
| `subtitle` | 字符串 | 与音频同步显示的字幕。最多 1000 个字符 |
| `audio_path` | 字符串 | 本机音频文件的路径（绝对路径，或相对接口目录的路径） |
| `audio_base64` | 字符串 | 音频内容的 base64 编码，解码后不超过 20 MB；与 `audio_path` 只能二选一 |
| `audio_format` | 字符串 | 使用 `audio_base64` 时必填：`wav`、`mp3`、`ogg`、`flac`、`m4a` 或 `aac` |
| `action` | 字符串 | 动作名，见第 12 节 |
| `reply_to` | 字符串 | 所回复的消息 `id`（见 `message` 事件），最多 64 个字符；用于结束打字输入框的发送冷却 |
| `priority` | 字符串 | `queue`（默认，排到队尾）或 `next`（排到所有 `queue` 请求之前） |

音频（`audio_path` 或 `audio_base64`）、`action`、`subtitle`、`text` 至少提供一个。

成功时回复的 `data`：`request_id`（桌宠为这个请求分配的编号，事件中用它指代这个请求）、`position`（在队列中的位置，1 表示下一个）、`queue`（当前排队数）。请求被接受只表示已进入队列，播放的开始和结束通过事件通知。

### 5.3 `clear`：清空队列

丢弃所有排队中的请求，每个被丢弃的请求都会发送 `speech.dropped` 事件。正在说的那一条不受影响。回复的 `data`：`dropped`（丢弃的数量）。

### 5.4 `status`：查询状态

回复的 `data`：

| 字段 | 说明 |
| --- | --- |
| `speaking` | 她是否正在说话（包括她自己的台词） |
| `current` | 正在处理的请求编号，没有则为 `null` |
| `queue` / `queue_limit` | 当前排队数 / 队列上限 |
| `state` | 她当前的表情状态（动作名） |
| `task_state` | DeepSeek 任务状态 |
| `connected` | 当前已连接的程序名 |

### 5.5 `ping`：心跳

不需要授权，回复 `ping.result`。WebSocket 协议层的 ping 帧也会自动应答。

## 6. 播放规则

- 请求按队列顺序逐条处理；`priority` 为 `next` 的请求排在所有普通请求之前。
- 她正在说话时（包括她自己的台词），新请求等待。台词一旦开始就会完整说完，`next` 也不会打断正在说的话。
- 队列达到上限（默认 50 条，可在设置页修改）时，新请求返回 `queue_full`。

| 请求内容 | 她的行为 |
| --- | --- |
| 有音频（可同时有 `action`、`subtitle`/`text`） | 播放音频；有 `action` 时同时显示该动作的表情，但不播放动作自带的台词；字幕显示到音频播放结束 |
| 只有 `action` | 与语音指令相同：执行动作，并播放该动作自带的台词 |
| `action` + `subtitle`/`text`，没有音频 | 显示动作表情和文字，不播放自带台词 |
| 只有 `subtitle` 或 `text` | 在气泡中显示文字，显示时长按字数计算（3–30 秒） |

- 静音或关闭本地语音时，音频不播放，字幕照常显示，`speech.finished` 的 `audio` 为 `false`。
- 以 `audio_base64` 传入的音频，由桌宠保存在接口目录的 `cache` 中，播放结束、失败或被丢弃后删除；接口启动时清空该目录。
- 以 `audio_path` 传入的文件由外部程序管理，桌宠不会删除。请先把文件完整写好，再发送 `say` 请求。

## 7. 事件

事件发送给所有已通过 `hello` 的 WebSocket 连接。

| `name` | `data` | 发送时机 |
| --- | --- | --- |
| `message` | `id`、`time`、`source`（`typed` 打字 / `voice` 语音）、`text`、`command` | 用户在打字输入框发送一条消息，或启用语音指令时说了一句以唤醒词开头的话（`text` 已去掉唤醒词）。`command` 非空表示指令表已执行对应动作，外部程序通常只需回复 `command` 为空的消息。启用「对话模型」时，由模型回复的消息带有 `answered_by: "chat_model"`，外部程序不需要再回复 |
| `speech.started` | `request_id`、`reply_to`、`app`、`queue`、`audio`（是否在播放音频） | 一个请求开始执行 |
| `speech.finished` | `request_id`、`reply_to`、`app`、`queue`、`audio` | 一个请求执行完毕（音频播放完毕，或文字显示时间结束） |
| `speech.failed` | `request_id`、`reply_to`、`app`、`queue`、`reason` | 音频无法解码、播放出错、没有按时播完，或被停止（静音、停止当前声音、试听、全屏隐藏） |
| `speech.dropped` | `request_id`、`reply_to`、`app`、`queue`、`reason` | 请求未执行就被丢弃（`clear`、设置页清空、关闭接口） |
| `task.state` | `state`、`label`、`title`、`active`、`message` | DeepSeek 任务状态变化。`message`（任务进度说明）只在「设置 → 桌面与声音 → 气泡显示已公开的任务进度」开启时提供 |
| `chat.reply` | `reply_to`、`text`、`action`、`model`、`usage` | 启用「对话模型」时，模型回复了一条消息；桌宠已经显示了回复，见 「对话模型」的开发文档 第 9 节 |
| `chat.failed` | `reply_to`、`code`、`message` | 启用「对话模型」时，请求模型出错 |

`speech.*` 事件会发给所有连接，外部程序可以用 `app` 或 `request_id` 判断是否是自己的请求。

## 8. HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/v1/hello` | 请求授权。请求体 `{"app": "程序名"}`；连接会保持到用户答复（最长约 60 秒），成功时返回 `token` |
| `POST` | `/v1/say` | 同 `say` 请求，请求体即 `data` |
| `POST` | `/v1/clear` | 同 `clear` 请求 |
| `GET` | `/v1/status` | 同 `status` 请求 |

- 除 `hello` 外，请求头需带 `Authorization: Bearer <token>`。
- `POST` 的 `Content-Type` 必须是 `application/json`。
- 响应体统一为 `{"ok": true, "code": "ok", "message": "", "data": {...}}`，HTTP 状态码见第 4 节的错误码表。
- HTTP 不提供事件；需要事件时请使用 WebSocket。

curl（在命令提示符 cmd 中运行；Windows PowerShell 里的 `curl` 是 `Invoke-WebRequest` 的别名，请改用 `curl.exe` 或下面的 PowerShell 写法）：

```
curl -X POST http://127.0.0.1:47920/v1/say -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d "{\"text\": \"你好\", \"action\": \"pet\"}"
```

PowerShell：

```powershell
$token = '<token>'
$body = [Text.Encoding]::UTF8.GetBytes('{"text": "你好，我是守岸人！", "action": "pet"}')
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:47920/v1/say' -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json; charset=utf-8' -Body $body
```

## 9. 与打字输入框发送冷却的关系

打字输入框的冷却方式设为“等待回复”时：用户发送的消息（`message` 事件）没有被指令表处理、没有由对话模型回复，并且至少有一个程序通过 WebSocket 连接着，输入框就暂停发送，直到桌宠接受一个满足下列任一条件的 `say` 请求：

1. `reply_to` 等于这条消息的 `id`；
2. 不带 `reply_to`。

超过设置的最长等待时间仍没有回复时，冷却自动解除。

## 10. 日志与文件

接口目录：`<桌宠文件夹>\interface\`

| 文件 | 内容 |
| --- | --- |
| `messages.jsonl` | 用户消息日志，一行一条，格式同 `message` 事件的 `data`。超过 1 MB 时改名为 `messages.1.jsonl` |
| `requests.jsonl` | 请求日志：每个 `say` 请求的 `accepted`、`started`、`finished`、`failed`、`dropped`，带时间和原因。超过 1 MB 时改名为 `requests.1.jsonl` |
| `cache\` | 以 base64 传入的音频的临时文件 |

接口目录不包含在「保存与迁移」导出的包中，一键更新也不会修改它。

## 11. 示例程序

在功能包的 `examples` 文件夹里（Python 3，只用标准库；设置页的「打开示例程序所在文件夹」可以直接打开）：

| 文件 | 用途 |
| --- | --- |
| `pet_api_client.py` | 可以直接复用的客户端：`PetClient`（WebSocket，含授权、请求、事件）和 `http_request`（HTTP） |
| `echo_bridge.py` | 把用户对她说的话原样回复，用来确认接口已经连通；把其中的 `answer()` 换成自己的模型和语音合成即可 |
| `say.py` | 一行命令让她说话，适合放进 Claude Code 等工具的 hook：`python say.py "要说的话"`、`python say.py "字幕" --audio 回复.wav --action pet` |

示例程序把口令保存在同一文件夹的 `.token-<程序名>` 文件中。功能包更新或卸载时这个文件夹会被替换，要修改或长期使用示例，请先把它们复制到你自己的文件夹。

## 12. 动作列表

| `action` | 交互工作室中的名称 | `action` | 交互工作室中的名称 |
| --- | --- | --- | --- |
| `pet` | 单击 / 摸头 | `thinking` | 整理 / 思考中 |
| `feed` | 递奶茶 | `reading` | 查阅资料 |
| `doubleclick` | 双击角色 | `writing` | 编辑内容 |
| `hover` | 鼠标停留 | `working` | 执行工具 |
| `drag` | 拖动中 | `waiting` | 等待你回应 |
| `drop` | 松开 / 放下 | `done` | 任务完成 |
| `idle` | 待机陪伴 | `error` | 任务出错 |
| `paused` | 任务暂停 | `unknown` | 状态未更新 |

持续类动作（例如 `drag`、`hover`、`thinking`）播放几秒后自动结束。

## 13. 安全说明

- 只监听 `127.0.0.1`，其他电脑无法连接。
- 带 `Origin` 请求头的请求（由网页发起）一律拒绝；`Host` 不是 `127.0.0.1` 或 `localhost` 的请求一律拒绝，防止网页通过域名指向本机的方式访问接口。
- HTTP `POST` 只接受 `application/json`，网页表单无法直接提交。
- 每个程序都要经过用户在桌宠上的授权，可以随时撤销。

## 14. 版本与兼容性

- 接口版本见 `hello` 回复中的 `api_version`，地址中的 `/v1` 与之对应。
- 新增请求类型、事件或可选字段不改变版本号；不兼容的修改会使用新的版本号和地址，并在本文档中说明。

相关文档：「打字输入框」的开发文档 · 「语音指令」的开发文档
