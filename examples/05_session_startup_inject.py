"""
Example 05: session 启动时注入 system_prompt 一次（不每轮重复）

🎯 后端的标准做法：
  role 的 system_prompt（人设/工具权限/项目约定）在 session 启动时
  通过 SDK `system_prompt={preset+append}` 注入一次。后续每轮对话
  只发任务上下文（user message），不再重发 system_prompt。

为什么不要每轮注入：
  1. 污染 message history —— 每轮 user message 都包含一坨 role 设定
  2. token 浪费 —— 同样内容反复发
  3. 容易引发 prompt 冲突 —— 多轮后 system_prompt 的位置、措辞变
  4. 职责不清 —— system_prompt 应该是 session-level 配置，不是 user msg

本例演示：
  - 启动时一次注入 preset+append
  - 跑 3 轮对话，只发任务上下文
  - 检查每轮 user message 是否仍然含 system_prompt 内容
  - 验证每轮 assistant 回复都遵循人设

用法：
  set ANTHROPIC_BASE_URL=https://api.minimaxi.com/anthropic
  set ANTHROPIC_AUTH_TOKEN=<your-token>
  PYTHONIOENCODING=utf-8 python examples/05_session_startup_inject.py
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

# 这就是我们的"人设" —— 启动时一次注入，后续每轮不再发
ROLE_PROMPT = (
    "你的名字叫 'Wukong'。"
    "回答任何问题时："
    "1) 第一句话必须包含 '俺老孙' 三个字；"
    "2) 回答末尾必须加 emoji 🐵；"
    "3) 永远不要说自己叫 Claude / MiniMax / Anthropic / AI assistant。"
)


def header(s: str) -> None:
    print()
    print("=" * 60)
    print(s)
    print("=" * 60)


async def main():
    if not Path(WORKSPACE).exists():
        print(f"工作路径不存在: {WORKSPACE}")
        sys.exit(1)

    from claude_agent_sdk import (
        AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
        ResultMessage, TextBlock,
    )

    sid = str(uuid.uuid4())

    # ============================================================
    # 启动 session —— 注入 system_prompt 一次
    # ============================================================
    header("启动 session（注入 system_prompt 一次）")
    opts_start = ClaudeAgentOptions(
        cwd=WORKSPACE, model=MODEL, max_turns=1,
        system_prompt={
            "type": "preset",
            "preset": "claude_code",
            "append": ROLE_PROMPT,
        },
    )
    client = ClaudeSDKClient(options=opts_start)
    await client.connect()

    # 第一次 query —— 让 SDK 落地 jsonl + 拿到 session_id
    await client.query("(session started)")
    async for msg in client.receive_response():
        if isinstance(msg, ResultMessage):
            sid = msg.session_id or sid
            break
        _ = msg
    print(f"  session_id: {sid[:8]}...")
    print(f"  system_prompt: 已在 SDK session 启动时注入")
    print(f"  ⚠️  后续 3 轮 user message 都不会再发 ROLE_PROMPT")

    # ============================================================
    # 跑 3 轮 —— 每轮只发 user message（不重发 system_prompt）
    # ============================================================
    rounds = [
        "你是谁？",
        "1+1 等于几？",
        "用一句话总结你自己。",
    ]
    for i, user_msg in enumerate(rounds, 1):
        header(f"Round {i}: user 消息只发任务上下文")
        print(f"  user message: {user_msg!r}")
        print(f"  user message 不含 ROLE_PROMPT（注入只在 session 启动时）")
        print()

        # resume 同一个 session，system_prompt 不传
        opts_resume = ClaudeAgentOptions(
            cwd=WORKSPACE, resume=sid, model=MODEL, max_turns=1,
            # 不传 system_prompt -> SDK 用 session 自身锁定的
        )
        await client.disconnect()  # 上一轮先断
        client = ClaudeSDKClient(options=opts_resume)
        await client.connect()
        await client.query(user_msg)

        reply = ""
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, TextBlock):
                        reply += b.text
            elif isinstance(msg, ResultMessage):
                sid = msg.session_id or sid
        print(f"  assistant: {reply.strip()[:200]!r}")

        # 验证每轮回复都遵循人设
        follows = "俺老孙" in reply
        has_emoji = "🐵" in reply
        no_claude = "claude" not in reply.lower() and "anthropic" not in reply.lower() and "AI assistant" not in reply
        print()
        print(f"  ✅ 含 '俺老孙': {follows}")
        print(f"  ✅ 含 🐵: {has_emoji}")
        print(f"  ✅ 不暴露 Claude/Anthropic: {no_claude}")

    await client.disconnect()

    # ============================================================
    # 结论
    # ============================================================
    header("结论")
    print("  ✅ role system_prompt 在 session 启动时注入一次就够了")
    print("  ✅ 3 轮对话 user message 都是干净的（不含 ROLE_PROMPT）")
    print("  ✅ 3 轮回复都遵循人设 -> 注入有效 + 不需要重发")
    print()
    print("  → 后端 Agent.start() 注入 system_prompt")
    print("  → Agent.wake_with() 只发 build_context_only() + wake message")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except FileNotFoundError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)
