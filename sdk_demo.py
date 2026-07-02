"""
Claude Agent SDK 最小演示脚本
=============================

演示三种典型用法：
1. one_shot()    — 单次问答，无状态
2. streaming()   — 流式输出，边生成边打印
3. chat_loop()   — 多轮会话，可中断（基于 ClaudeSDKClient）

依赖：
    pip install claude-agent-sdk

认证 / base URL / 模型：
    SDK 默认读取本地 Claude Code CLI 的配置（~/.claude/settings.json
    或环境变量 ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN）。
    本脚本无需显式传任何 key —— 它会自动走你已经配好的 MiniMax 端点。

运行：
    python sdk_demo.py            # 跑全部三个 demo
    python sdk_demo.py oneshot    # 只跑 one_shot
    python sdk_demo.py stream     # 只跑 streaming
    python sdk_demo.py chat       # 只跑 chat_loop
"""

import asyncio
import sys

# Windows console 默认为 GBK，遇到 emoji/中文容易炸；强制 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    StreamEvent,
    query,
)


def _extract_text(message) -> str:
    """从 AssistantMessage / StreamEvent 里尽量抽出可见文本。"""
    if isinstance(message, AssistantMessage):
        chunks = []
        for block in message.content:
            # TextBlock 才是给用户看的；ThinkingBlock 是内部推理
            text = getattr(block, "text", None)
            if text:
                chunks.append(text)
        return "".join(chunks)

    if isinstance(message, StreamEvent):
        evt = message.event
        if evt.get("type") == "content_block_delta":
            delta = evt.get("delta", {})
            if delta.get("type") == "text_delta":
                return delta.get("text", "")
    return ""


# ---------------------------------------------------------------------------
# Demo 1：单次问答（无状态、无流式）
# ---------------------------------------------------------------------------
async def one_shot() -> None:
    print("\n" + "=" * 60)
    print("Demo 1 · one_shot —— 用 query() 一次性问答")
    print("=" * 60)

    options = ClaudeAgentOptions(
        # 想限定模型就去掉下一行的注释；不写就走 ~/.claude/settings.json 里的 ANTHROPIC_MODEL
        # model="MiniMax-M3",
        system_prompt="你是一个简洁的中文助手，回答不超过 30 字。",
        max_turns=1,  # 单轮，不调用工具
    )

    prompt = "用一句话介绍 Claude Agent SDK 是什么。"
    print(f"[you] {prompt}\n")

    async for message in query(prompt=prompt, options=options):
        text = _extract_text(message)
        if text:
            print(f"[claude] {text}")

        # ResultMessage 里有最终统计（cost / duration / session_id）
        if type(message).__name__ == "ResultMessage":
            print(
                f"\n[meta] session={getattr(message, 'session_id', 'n/a')[:8]}... "
                f"duration={getattr(message, 'duration_ms', '?')}ms "
                f"cost=${getattr(message, 'total_cost_usd', '?')}"
            )


# ---------------------------------------------------------------------------
# Demo 2：流式输出（token-by-token）
# ---------------------------------------------------------------------------
async def streaming() -> None:
    print("\n" + "=" * 60)
    print("Demo 2 · streaming —— 用 StreamEvent 逐块打印")
    print("=" * 60)

    options = ClaudeAgentOptions(
        system_prompt="用中文回答。",
        max_turns=1,
    )

    prompt = "数到 5，每行一个数字。"
    print(f"[you] {prompt}\n[claude] ", end="", flush=True)

    saw_delta = False
    async for message in query(prompt=prompt, options=options):
        text = _extract_text(message)
        if text:
            saw_delta = saw_delta or isinstance(message, StreamEvent)
            print(text, end="", flush=True)
    print()

    # 如果整个 stream 都没收到真正的 token delta，说明这个端点不支持
    # 真流式（很常见，比如走代理或非官方模型）。下次可以：
    #   1. 改用 one_shot() 的方式拿完整回答
    #   2. 或者在 chunk 粒度上自己拆 AssistantMessage.content（每个 block 算一个 chunk）
    if not saw_delta:
        print(
            "[hint] 本次未收到 content_block_delta —— 当前端点可能不支持真流式；"
            "AssistantMessage 仍是一次性返回的完整回答。"
        )


# ---------------------------------------------------------------------------
# Demo 3：多轮会话（可中断、可追问）
# ---------------------------------------------------------------------------
async def chat_loop() -> None:
    print("\n" + "=" * 60)
    print("Demo 3 · chat_loop —— 用 ClaudeSDKClient 维护会话状态")
    print("=" * 60)

    options = ClaudeAgentOptions(
        system_prompt="你是一个友好的中文助手。回答尽量简短。",
        max_turns=3,
    )

    client = ClaudeSDKClient(options=options)

    # 走 REPL 风格：用户输一行、Claude 回一段，直到用户输入 exit / quit
    turns = [
        "你好，请用一句话介绍你自己。",
        "那和直接调用 Anthropic API 有什么区别？",
        "我本地已经装了 Claude Code CLI，SDK 会复用它吗？",
        "exit",
    ]

    async with client:
        for user_text in turns:
            print(f"\n[you] {user_text}")
            if user_text.strip().lower() in {"exit", "quit"}:
                break

            await client.query(user_text)

            print("[claude] ", end="", flush=True)
            async for message in client.receive_response():
                text = _extract_text(message)
                if text:
                    print(text, end="", flush=True)
            print()


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
async def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "all"

    if which in {"all", "oneshot"}:
        await one_shot()
    if which in {"all", "stream"}:
        await streaming()
    if which in {"all", "chat"}:
        await chat_loop()


if __name__ == "__main__":
    asyncio.run(main())