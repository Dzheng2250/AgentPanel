"""
Example 04: SDK 注入 system_prompt（推荐：preset + append）

🎯 我们后端的固定做法：
  每个 agent role 有自己的 system_prompt（人设/角色边界/项目约定）。
  但我们**必须保留 Claude Code 的工具能力**（Bash/Read/Edit/Grep...）
  —— 否则 agent 没法读写文件、跑命令。

  → 用 `{"type": "preset", "preset": "claude_code", "append": "..."}`
    保留默认 + 追加自定义。

为什么不用 str 完全替换：
  str 会把 Claude Code 身份、工具调用规则、安全规则全删掉，
  agent 会变成"纯问答 bot"，不能调工具。
  我们的多 agent 系统靠工具协作，禁用工具等于残废。

文档对应：
  SDK Python 文档 §SystemPromptPreset (claude_sdk_docs/python_sdk.md:991)
  CLI flag  --append-system-prompt  (claude_sdk_docs/cli_reference.md:65)

实测结果 (2026-07-03)：
  Mode B (preset+append) ：保留 Claude Code 默认人设 + 追加 "始终用中文"
                          → "我是 MiniMax-M3 by MiniMax...（始终中文）"
  Mode C (CLI 创 + SDK resume 重设 system_prompt)：
                          → 同一 session 续接，system_prompt 切换生效
  ✅ Mode B/C 都是后端 AgentManager.wake_with() 的标准调用模式

用法：
  set ANTHROPIC_BASE_URL=https://api.minimaxi.com/anthropic
  set ANTHROPIC_AUTH_TOKEN=<your-token>
  PYTHONIOENCODING=utf-8 python examples/04_sdk_system_prompt.py
"""

import asyncio
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


WORKSPACE = r"D:\Desktop_logo\github\workspace\test"
MODEL = "MiniMax-M3"


def header(s: str) -> None:
    print()
    print("=" * 60)
    print(s)
    print("=" * 60)


async def run_one(label: str, opts, prompt: str) -> str:
    """跑一次 SDK 调用并返回 assistant 文本。"""
    from claude_agent_sdk import (
        AssistantMessage, ClaudeSDKClient, ResultMessage, TextBlock,
    )
    print(f"\n--- {label} ---")
    print(f"  system_prompt = {opts.system_prompt!r}")
    print(f"  prompt        = {prompt!r}")

    client = ClaudeSDKClient(options=opts)
    await client.connect()
    await client.query(prompt)

    reply, sdk_sid = "", ""
    async for msg in client.receive_response():
        if isinstance(msg, AssistantMessage):
            for b in msg.content:
                if isinstance(b, TextBlock):
                    reply += b.text
        elif isinstance(msg, ResultMessage):
            sdk_sid = msg.session_id or ""
    await client.disconnect()
    print(f"  session_id : {sdk_sid[:8]}...")
    print(f"  reply      : {reply.strip()[:120]!r}")
    return reply


async def main():
    if not Path(WORKSPACE).exists():
        print(f"工作路径不存在: {WORKSPACE}")
        sys.exit(1)

    from claude_agent_sdk import ClaudeAgentOptions

    # ============================================================
    # Mode B: 推荐方式 — preset + append
    # ============================================================
    header("Mode B: system_prompt = preset + append (推荐)")
    print("  -> 保留 Claude Code 默认人设 + 工具能力")
    print("  -> 在末尾追加 role 规则")
    print()
    await run_one(
        "B1: 追加预设",
        ClaudeAgentOptions(
            cwd=WORKSPACE, model=MODEL, max_turns=1,
            system_prompt={
                "type": "preset",
                "preset": "claude_code",
                "append": "无论用户问什么，最终回答必须用中文。",
            },
        ),
        "一句话介绍你自己",
    )

    # ============================================================
    # Mode C: 与 CLI --session-id 链路结合 (沿用 03 的 sid 模式)
    # ============================================================
    header("Mode C: CLI 创 session + SDK resume 重设 system_prompt")
    sid = str(uuid.uuid4())
    print(f"  复用的 sid: {sid}")

    import subprocess
    r = subprocess.run(
        ["claude",
         "--session-id", sid,
         "--bare",
         "--model", MODEL,
         "--add-dir", WORKSPACE,
         "--print",
         "记住：我的名字叫 Dzheng"],
        cwd=WORKSPACE, capture_output=True, timeout=60,
    )
    cli_out = r.stdout.decode("utf-8", errors="replace").strip()
    print(f"  CLI 输出: {cli_out[:80]!r}")

    await run_one(
        "C1: SDK resume + 新的 system_prompt",
        ClaudeAgentOptions(
            cwd=WORKSPACE, model=MODEL, max_turns=1,
            resume=sid,
            system_prompt={
                "type": "preset",
                "preset": "claude_code",
                "append": "你的任务是把用户的需求整理成 todo list。",
            },
        ),
        "我叫啥？我现在要做什么？",
    )

    header("结论")
    print("  ✅ preset + append = 我们后端的标准用法")
    print("  ✅ 后端 AgentManager.wake_with() 每次都传这套")
    print("  ✅ 保留 Claude Code 工具能力 + 注入 role 人设")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except FileNotFoundError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)
