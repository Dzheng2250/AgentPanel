"""
Example 03: CLI bootstrap -> SDK resume (同一个 session)

验证的核心链路：
  STEP 1: 终端 spawn `claude --session-id <X> --print "你好"`
          -> Claude CLI 创建一个 long-lived session (jsonl 落盘)
  STEP 2: SDK 用 `ClaudeAgentOptions(resume=<X>)` 继续对话
          -> 同一个 session，CLI 自动累计
  STEP 3: 验证 SDK 返回的 session_id 跟 CLI 用的 sid 一致
          -> 是同一个 session

⚠️  Claude Code v2.1.90+ 限制：
    /resume 列表和 `claude --resume` 只显示 interactive 会话。
    `claude -p` / `claude --print` / Agent SDK 创建的"programmatic 会话"
    不会进入 /resume 列表，但会话内容仍保存，可通过 sid 用
    `claude --resume <sid>` 或 SDK `ClaudeAgentOptions(resume=<sid>)` 续上。

设计原则：
  - 不读用户本地的 ~/.claude/projects/.../*.jsonl 文件（不窥探 Claude 内部状态）
  - 不硬编码 claude 安装路径（通过 PATH 找，找不到就报错让用户装）
  - session 跟踪由我们自己的后端 DB 管（agent_sessions 表），本例只测链路

实测结果 (2026-07-03)：
  sid=863f7c14-37c7-4ece-b8f7-fca01a183308 (from cli bootstrap)
  sdk_sid=863f7c14-37c7-4ece-b8f7-fca01a183308 (from sdk result)
  ✅ 一致 -> CLI 和 SDK 共用同一个 session
  ✅ jsonl 落盘，可后续 SDK resume

用法：
  1. 设环境变量 (让 SDK 也用同样 endpoint)：
       set ANTHROPIC_BASE_URL=https://api.minimaxi.com/anthropic
       set ANTHROPIC_AUTH_TOKEN=<your-token>
  2. 跑：
       cd backend && uv run python ../examples/03_cli_bootstrap_sdk_resume.py
     或任意目录：
       PYTHONIOENCODING=utf-8 python <path>/03_cli_bootstrap_sdk_resume.py

依赖：
  - Claude Code CLI: claude --version 应该 >= 2.0
    （安装: curl -fsSL https://claude.ai/install.sh | sh ）
  - Claude Agent SDK: pip install claude-agent-sdk
  - 工作目录存在: 默认 D:\\Desktop_logo\\github\\workspace\\calculator
"""

import asyncio
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


WORKSPACE = r"D:\Desktop_logo\github\workspace\test"
MODEL = "MiniMax-M3"


def find_claude_cli() -> Path:
    """通过 PATH 找 claude CLI，找不到就报错让用户装。

    不要硬编码任何安装路径——我们只走标准 PATH 机制。
    """
    p = shutil.which("claude")
    if not p:
        raise FileNotFoundError(
            "claude CLI 不在 PATH 中。安装: "
            "curl -fsSL https://claude.ai/install.sh | sh"
        )
    return Path(p)


def header(s: str) -> None:
    print()
    print("=" * 60)
    print(s)
    print("=" * 60)


async def main():
    if not Path(WORKSPACE).exists():
        print(f"工作路径不存在: {WORKSPACE}\n  创建: mkdir -p {WORKSPACE}")
        sys.exit(1)

    cli = find_claude_cli()
    print(f"claude CLI: {cli}")

    sid = str(uuid.uuid4())

    # ============================================================
    # STEP 1: CLI 创建 session
    # ============================================================
    header(f"STEP 1: CLI 创建 session {sid[:8]}...")
    proc = subprocess.run(
        ["claude",
         "--session-id", sid,
         "--bare",
         "--model", MODEL,
         "--add-dir", WORKSPACE,
         "--print",
         f"你好ava-{sid}"],
        cwd=WORKSPACE, capture_output=True, timeout=60,
    )
    out = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
    err = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else ""
    print(f"  exit={proc.returncode}")
    print(f"  CLI 输出: {out.strip()[:100]!r}")
    if proc.returncode != 0:
        print(f"  stderr: {err[:200]!r}")
        sys.exit(1)

    # ============================================================
    # STEP 2: SDK 用同一个 sid 继续 (resume)
    # ============================================================
    header(f"STEP 2: SDK resume={sid[:8]}...")
    from claude_agent_sdk import (
        AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
        ResultMessage, TextBlock,
    )
    opts = ClaudeAgentOptions(cwd=WORKSPACE, resume=sid, model=MODEL, max_turns=1)
    client = ClaudeSDKClient(options=opts)
    await client.connect()
    await client.query("你叫什么？一句话 aaaa")

    reply, sdk_sid = "", ""
    async for msg in client.receive_response():
        if isinstance(msg, AssistantMessage):
            for b in msg.content:
                if isinstance(b, TextBlock):
                    reply += b.text
        elif isinstance(msg, ResultMessage):
            sdk_sid = msg.session_id or ""
    await client.disconnect()

    print(f"  SDK 回复: {reply.strip()[:100]!r}")
    print(f"  SDK 返回的 session_id: {sdk_sid[:8] if sdk_sid else '(空)'}...")

    # ============================================================
    # STEP 3: 对比
    # ============================================================
    header("STEP 3: 验证 session 是否一致")
    print(f"  CLI 创建的 session_id: {sid}")
    print(f"  SDK 继续的 session_id: {sdk_sid}")

    if sdk_sid == sid:
        print("\n  ✅ CLI 和 SDK 共用同一个 session")
        print(f"  → jsonl 落盘: ~/.claude/projects/.../{sid[:8]}*.jsonl")
        print(f"  → 后续 SDK resume 直接用这个 sid")
        sys.exit(0)
    else:
        print("\n  ❌ session_id 不匹配")
        sys.exit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except FileNotFoundError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)