# Codex Relay for Feishu

Bilingual project guide. English comes first, followed by Simplified Chinese.

> Lightweight Feishu-to-Codex relay for people who want mobile-first access to Codex on their server, without running a heavier agent platform.
>
> 一个轻量的飞书到 Codex relay，适合想直接用手机和服务器上的 Codex 交互、又不想上更重 agent 平台的人。

License: [MIT](LICENSE)
Changelog: [CHANGELOG.md](CHANGELOG.md)
Contributing: [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md)
Security: [.github/SECURITY.md](.github/SECURITY.md)

## English

Feishu long-connection relay for local `codex` CLI. It receives Feishu private chat messages, runs Codex locally, and sends the result back to the same Feishu conversation.

### Overview

- Forward Feishu private text messages to Codex
- Support Feishu image messages by downloading the image and passing it to Codex
- Support background long-running jobs with proactive final replies
- Auto-detect some long-running execution requests without requiring `/longjob`
- Support `/chat` to force immediate interactive replies
- Support `/sendfile` and Codex `[send_file:/path]` markers for file delivery
- Store sessions, memory, and job state in local SQLite

### Motivation

Projects such as OpenClaw are powerful, but they are often much heavier than what is needed for a simple personal workflow. This project exists for a narrower goal: interact with Codex running on a server through Feishu, with as little extra system complexity as possible.

The intended workflow is simple:

- send a message from your phone to a Feishu bot
- let the server-side Codex process the request
- receive the result back in the same Feishu conversation

This makes it possible to use Codex from anywhere without opening SSH, a browser session, or a custom agent dashboard. It also lets you reuse the capabilities of the Feishu client itself, such as mobile notifications, image sending, file delivery, and a familiar chat interface.

### Demo Flow

![Feishu to Codex relay flow](assets/relay-flow.svg)

### Requirements

- Python `>= 3.10`
- Local `codex` CLI available in shell
- A Feishu app with message receive/send permissions

### Installation

If you want a local virtual environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

If you keep using the current vendor-based layout, editable install is optional.

### Configuration

Create a root `.env` file:

```dotenv
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
CODEX_BIN=codex
SQLITE_PATH=var/relay.sqlite3
SESSION_MAX_TURNS=6
CODEX_TIMEOUT_SECONDS=300
CODEX_BACKGROUND_TIMEOUT_SECONDS=1800
LONG_JOB_MAX_ATTEMPTS=3
PROMPT_MAX_CHARS=12000
LOG_LEVEL=INFO
FILE_SEND_ALLOWED_ROOTS=/home/yourname/code/codex_relay:/tmp
FILE_SEND_MAX_BYTES=31457280
```

Important variables:

- `FEISHU_APP_ID` / `FEISHU_APP_SECRET`: Feishu app credentials
- `CODEX_BIN`: Codex CLI path, default `codex`
- `SQLITE_PATH`: local database path
- `CODEX_TIMEOUT_SECONDS`: timeout for normal interactive requests, default `300`
- `CODEX_BACKGROUND_TIMEOUT_SECONDS`: timeout for each long-job attempt, default `1800`
- `LONG_JOB_MAX_ATTEMPTS`: max retry count for timed-out long jobs, default `3`
- `FILE_SEND_ALLOWED_ROOTS`: allowed file-send roots, separated by `:`

### Running

Run from the repository root:

```bash
PYTHONPATH=src:.vendor python3 -m codex_relay.app
```

Run in background:

```bash
setsid env -u http_proxy -u https_proxy PYTHONPATH=src:.vendor python3 -m codex_relay.app > var/relay.log 2>&1 < /dev/null &
```

### Feishu App Setup

Your Feishu app should have at least:

- `im.message.receive_v1`
- private chat message receive/send permission
- message resource download permission if you want image input
- file upload/send permission if you want file replies

This project uses Feishu long connection, not webhook mode.

### Usage

#### Normal Chat

Send a normal message to the Feishu bot. The relay will use the interactive Codex path.

#### Auto Long Jobs

Execution-style messages may be auto-detected as long jobs, for example:

- "Implement xxx in this folder and tell me when done"
- "Continue this task"
- "Commit the current changes"

The relay immediately acknowledges the job, then sends the final result when the job finishes.

#### Force Interactive Reply

```text
/chat your message
```

#### Force Background Long Job

```text
/longjob your task
```

#### Long Job Status

```text
/longjobs
/longstatus 1
/longcancel 1
```

#### Legacy Background Job Commands

```text
/job your task
/jobs
/status 1
/cancel 1
```

#### File Sending

Manual file send:

```text
/sendfile relative/or/absolute/path
```

Codex-generated file marker:

```text
[send_file:/absolute/path/to/file]
```

### Data Storage

- `var/relay.sqlite3`: messages, sessions, memory, job state
- `var/relay.log`: runtime logs

These files may contain sensitive information and should not be published.

### Public Repository Notes

Current `.gitignore` excludes:

- `.env` / `.env.*`
- `var/`
- `workspace/`
- `docs/`
- `.venv/`
- `.pytest_cache/`
- `.codex`
- `.vendor/`

For a public GitHub repository, only publish the code and essential public docs.

### Troubleshooting

#### Feishu Receives Messages but No Reply Is Sent

Check logs:

```bash
tail -f var/relay.log
```

Then verify:

- Feishu app permissions are correct
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET` are valid
- `codex` is executable in the current shell

#### Why Do I See `The Codex request timed out`

That is the timeout for the normal interactive path. For large tasks, rely on auto long-job detection or use `/longjob` explicitly.

#### Why Do Messages Like "Done yet?" Not Start a New Task

Short progress questions are treated as status lookups for the latest long job, to avoid creating another foreground timeout request.

---

## 简体中文

飞书长连接 relay。它把飞书私聊消息转发给本机 `codex` CLI，在本地执行后，再把结果主动回发到同一个飞书会话。

### 概览

- 飞书私聊文本消息转发给 Codex
- 支持飞书图片消息，自动下载后传给 Codex
- 支持后台长任务，完成后主动回飞书
- 支持自动识别部分长任务，无需手动写 `/longjob`
- 支持 `/chat` 强制即时对话
- 支持 `/sendfile` 和 Codex 输出 `[send_file:/path]` 发文件
- 本地 SQLite 保存会话、memory、job 状态

### 项目动机

像 OpenClaw 这类项目很强，但对我想要的个人工作流来说通常还是太重了。这个项目的目标更窄：只通过飞书和运行在服务器上的 Codex 交互，尽量少引入额外系统复杂度。

理想使用方式很简单：

- 在手机上给飞书机器人发消息
- 让服务器上的 Codex 处理任务
- 在同一个飞书会话里收到结果

这样就可以随时随地使用服务器上的 Codex，而不需要再去开 SSH、浏览器页面，或者单独维护一个很重的 agent 面板。同时也能直接利用飞书客户端本身的能力，比如移动端通知、发图片、收发文件，以及现成的聊天界面。

### 示例流程

![Feishu 到 Codex relay 流程图](assets/relay-flow.svg)

### 环境要求

- Python `>= 3.10`
- 本机可执行 `codex`
- 飞书应用已开通机器人消息收发能力

### 安装

如果你要单独建虚拟环境：

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

如果继续沿用当前仓库的 vendor 方式运行，也可以不做 editable install。

### 配置

在仓库根目录创建 `.env`：

```dotenv
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
CODEX_BIN=codex
SQLITE_PATH=var/relay.sqlite3
SESSION_MAX_TURNS=6
CODEX_TIMEOUT_SECONDS=300
CODEX_BACKGROUND_TIMEOUT_SECONDS=1800
LONG_JOB_MAX_ATTEMPTS=3
PROMPT_MAX_CHARS=12000
LOG_LEVEL=INFO
FILE_SEND_ALLOWED_ROOTS=/home/yourname/code/codex_relay:/tmp
FILE_SEND_MAX_BYTES=31457280
```

主要变量：

- `FEISHU_APP_ID` / `FEISHU_APP_SECRET`：飞书应用凭据
- `CODEX_BIN`：Codex CLI 路径，默认 `codex`
- `SQLITE_PATH`：本地数据库路径
- `CODEX_TIMEOUT_SECONDS`：普通即时请求超时，默认 `300`
- `CODEX_BACKGROUND_TIMEOUT_SECONDS`：单次长任务 attempt 超时，默认 `1800`
- `LONG_JOB_MAX_ATTEMPTS`：长任务超时后的最大重试次数，默认 `3`
- `FILE_SEND_ALLOWED_ROOTS`：允许发送文件的根目录，多个路径用 `:` 分隔

### 启动

建议在仓库根目录启动：

```bash
PYTHONPATH=src:.vendor python3 -m codex_relay.app
```

后台运行：

```bash
setsid env -u http_proxy -u https_proxy PYTHONPATH=src:.vendor python3 -m codex_relay.app > var/relay.log 2>&1 < /dev/null &
```

### 飞书侧要求

飞书应用至少需要这些能力：

- `im.message.receive_v1`
- 私聊消息收发权限
- 如果要收图片，需要消息资源下载权限
- 如果要发文件，需要文件上传/发送权限

当前实现使用的是飞书长连接，不是 webhook。

### 使用方式

#### 普通对话

直接给飞书机器人发消息，relay 会走即时 Codex 请求。

#### 自动长任务

这类执行型消息会尽量自动识别成长任务：

- “帮我在这个文件夹里实现 xxx，完成后告诉我”
- “继续实现这个任务”
- “把改动提交一下”

relay 会先回一条启动消息，完成或失败后再主动回最终结果。

#### 强制即时对话

```text
/chat 你的消息
```

#### 强制后台长任务

```text
/longjob 你的任务
```

#### 查看长任务状态

```text
/longjobs
/longstatus 1
/longcancel 1
```

#### 旧后台任务命令

```text
/job 你的任务
/jobs
/status 1
/cancel 1
```

#### 发文件

手动发：

```text
/sendfile relative/or/absolute/path
```

或者让 Codex 输出：

```text
[send_file:/absolute/path/to/file]
```

### 数据存储

- `var/relay.sqlite3`：消息、session、memory、job 状态
- `var/relay.log`：运行日志

这两个文件都可能包含敏感信息，不建议公开。

### 公开仓库说明

当前 `.gitignore` 已忽略：

- `.env` / `.env.*`
- `var/`
- `workspace/`
- `docs/`
- `.venv/`
- `.pytest_cache/`
- `.codex`
- `.vendor/`

如果准备公开到 GitHub，建议只发布代码和必要的公开文档。

### 常见问题

#### 飞书收到消息但不回复

先看日志：

```bash
tail -f var/relay.log
```

重点检查：

- 飞书应用权限是否正确
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 是否有效
- 当前 shell 里 `codex` 是否能执行

#### 为什么会提示 `The Codex request timed out`

这是普通即时路径超时。大任务应尽量依赖自动长任务识别，或者显式使用 `/longjob`。

#### 为什么“好了吗”“怎么样了”不会重新启动任务

这类短句会优先被当成最近长任务的状态查询，避免再次触发一个前台超时请求。
