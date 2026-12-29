# Codex ↔ TRAE 双向任务邮箱

让同一台电脑上的两个编程助手通过共享目录交接任务。比如 Codex 写好一个表单，TRAE 在下次查看收件箱时领取检查任务，提交结果后由 Codex 确认收到。两个角色可以互换。

Python 标准库实现，支持 MCP stdio 和命令行。任务写入本地文件，进程退出后仍可继续。需要 Python 3.10+ 和支持 `fcntl` 的系统，推荐 macOS 或 Linux。

## 先用终端跑一轮

在仓库根目录执行下面一整段命令。它用两个本地角色演示一次完整交接，无需启动 AI 客户端。

```sh
box=$(mktemp -d)
from_codex() { python3 bridge.py --mailbox "$box" --role codex "$@"; }
from_trae() { python3 bridge.py --mailbox "$box" --role trae "$@"; }
field() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }

task=$(from_codex send --title "表单检查" --body "列出需要校验的输入项" --request-id demo-01 | field task_id)
from_trae list --status queued
claim=$(from_trae claim "$task" | field claim_id)
from_trae submit "$task" --claim-id "$claim" --result "检查必填项和长度上限"
from_codex poll
from_codex ack "$task"
from_codex poll
```

第一次 `poll` 返回检查结果，确认后再查询应看到 `"total": 0`。确认只改变回执状态，历史任务仍可用 `get` 读取。临时示例保存在 `$box`。

## 接入两个客户端

在各自的 MCP 配置中添加 stdio 服务。以下是通用配置示例，请替换路径，两个客户端使用同一绝对路径的邮箱。在 TRAE 一侧将角色值 `codex` 改成 `trae`。

```json
{
  "mcpServers": {
    "task-mailbox": {
      "command": "python3",
      "args": [
        "/path/to/codex-trae-mcp/bridge.py",
        "--role", "codex",
        "--mailbox", "/path/to/local-mailbox"
      ]
    }
  }
}
```

| 目的 | MCP 工具 |
|---|---|
| 确认角色和存储位置 | `bridge_status` |
| 发出、列出或读取任务 | `send_task`、`list_tasks`、`get_task` |
| 领取任务、交付结果 | `claim_task`、`submit_result` |
| 轮询结果、确认收到 | `poll_results`、`acknowledge_result` |

- 发送方用相同的 `request_id` 重试同一任务，可取回原任务。换内容时要用新 ID。
- 同一任务只能领取一次。中断后用 `get_task` 找回 `claim_id`，再提交结果。
- 邮箱不会唤醒空闲模型或执行任务正文。接收端需要主动查看，执行动作前仍应核对权限。
- 角色约束由本地程序执行。拥有目录访问权的进程也能读取明文任务。请使用本机专用目录，避开共享盘和代码仓库。默认 `mailbox/` 已加入 Git 忽略规则。

## 验证

```sh
python3 -m unittest discover -v
```

测试使用临时邮箱覆盖双向传递、重复请求、并发领取、权限和回执。`mcp_client.py` 可以用标准输入的 JSON 单独调用一个工具，它默认使用脚本旁的邮箱。
