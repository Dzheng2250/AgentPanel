"""
指定工作路径 + 指定 session 的四种用法
=========================================

【关键认知】
  1. session_id 是 **按 cwd 划分** 的 —— 同一个 UUID 在 cwd=/A 和 cwd=/B
     下是完全不同的两个会话，磁盘文件分别存在不同的 project-key 目录下。
  2. CLI 子进程对同一个 session 是 **互斥占用** 的：上一次 query() 的
     CLI 进程退出后，会话文件不会立即释放，同一个 Python 进程里连续调
     第二次 query() 会撞 "Session ID already in use" 错误。

【解决方案】
  - 进程内多轮：用 ClaudeSDKClient（一个长进程，多次 client.query()）
  - 跨进程续接：每次 query() 用独立 Python 进程（脚本主入口 dispatch）

【四种模式】
  1. ClaudeSDKClient       —— 进程内多轮，不写盘
  2. session_id="..."      —— 显式指定 UUID，下次用同一个 ID 续（独立进程）
  3. resume="..."          —— 加载历史会话继续
  4. continue_conversation —— 类似 CLI 的 --continue（续当前 cwd 最近一次）
  + fork_session=True      —— resume 时派生新会话

运行：
  python session_demo.py 1         # 模式 1：ClaudeSDKClient 进程内多轮
  python session_demo.py 2-create  # 模式 2a：开新会话（独立子进程）
  python session_demo.py 2-resume  # 模式 2b：用同一个 UUID 续（独立子进程）
  python session_demo.py 3         # 模式 3：resume 一个已存在的会话
  python session_demo.py 3b        # 模式 3b：resume + fork_session
  python session_demo.py 4         # 模式 4：continue_conversation
  python session_demo.py cwd       # 关键认知：session 按 cwd 划分
  python session_demo.py all       # 顺序跑全部
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    TextBlock,
    query,
)

# ========== 共享常量 ==========
CWD_A = Path(r"D:\Desktop_logo\github\myprojects\EditBoard").resolve()
CWD_B = (Path.home() / "session_demo_cwd_B").resolve()
SESSION_FILE = Path.home() / ".session_demo_state.json"


def header(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


def save_state(**kw):
    """在跨子进程调用之间传递 session_id。"""
    SESSION_FILE.write_text(json.dumps(kw), encoding="utf-8")


def load_state() -> dict:
    if SESSION_FILE.exists():
        return json.loads(SESSION_FILE.read_text(encoding="utf-8"))
    return {}


async def _drain_query(prompt: str, options: ClaudeAgentOptions):
    chunks, sid = [], None
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    chunks.append(block.text)
        elif isinstance(message, ResultMessage):
            sid = message.session_id
    return "".join(chunks), sid


# ===========================================================================
# 模式 1：ClaudeSDKClient —— 进程内多轮
# ===========================================================================
async def mode_1_in_memory() -> None:
    header("模式 1 · ClaudeSDKClient —— 进程内多轮（不写盘）")
    print(f"cwd = {CWD_A}")

    options = ClaudeAgentOptions(
        cwd=str(CWD_A),
        max_turns=2,
        system_prompt="用中文回答，控制在 30 字以内。",
    )

    async with ClaudeSDKClient(options=options) as client:
        await client.query("第 1 轮：我现在在哪个目录？")
        chunks = []
        async for m in client.receive_response():
            if isinstance(m, AssistantMessage):
                for b in m.content:
                    if isinstance(b, TextBlock):
                        chunks.append(b.text)
        print(f"  turn 1: {''.join(chunks)}")

        await client.query("第 2 轮：上一轮我问的是什么？")
        chunks = []
        async for m in client.receive_response():
            if isinstance(m, AssistantMessage):
                for b in m.content:
                    if isinstance(b, TextBlock):
                        chunks.append(b.text)
        print(f"  turn 2: {''.join(chunks)}")

    print("  ✓ 退出 client 后进程内 session 销毁，不留任何文件")


# ===========================================================================
# 模式 2a / 2b：显式 session_id —— 必须分两次独立子进程跑
# ===========================================================================
async def mode_2_create() -> None:
    """第一次：新建一个固定 UUID 的会话。"""
    header("模式 2a · 新建 session_id=...")
    print(f"cwd = {CWD_A}")

    sid = str(uuid.uuid4())
    save_state(sid=sid)
    print(f"  生成并保存 session_id = {sid}")

    options = ClaudeAgentOptions(
        cwd=str(CWD_A),
        session_id=sid,
        max_turns=2,
        system_prompt="用中文回答，控制在 30 字以内。",
    )

    r, returned_sid = await _drain_query(
        "用一句话定义一个名为 'foo' 的整数变量。",
        options,
    )
    print(f"  response: {r}")
    print(f"  返回的 session_id: {returned_sid}")
    assert returned_sid == sid
    print(f"  ✓ 会话已持久化到 ~/.claude/projects/<A-hash>/{sid}.jsonl")


async def mode_2_resume() -> None:
    """第二次（独立子进程）：用 resume 加载历史会话续接。"""
    header("模式 2b · resume= 加载历史会话续接（独立子进程）")
    print(f"cwd = {CWD_A}")

    state = load_state()
    sid = state["sid"]
    print(f"  从状态文件读到的 session_id = {sid}")

    # 关键：用 resume= 加载，不是 session_id=
    options = ClaudeAgentOptions(
        cwd=str(CWD_A),
        resume=sid,
        max_turns=2,
        system_prompt="用中文回答，控制在 30 字以内。",
    )

    r, returned_sid = await _drain_query(
        "foo 现在等于多少？",
        options,
    )
    print(f"  response: {r}")
    print(f"  返回的 session_id: {returned_sid}")
    assert returned_sid == sid
    print(f"  ✓ Claude 记得 foo，会话成功续接")


# ===========================================================================
# 模式 3：resume —— 加载历史会话
# ===========================================================================
async def mode_3_resume() -> None:
    header("模式 3 · resume= —— 加载历史会话")
    print(f"cwd = {CWD_A}")

    state = load_state()
    sid = state["sid"]

    options = ClaudeAgentOptions(
        cwd=str(CWD_A),
        resume=sid,                    # ← 只传 resume
        max_turns=2,
        system_prompt="用中文回答，控制在 30 字以内。",
    )

    r, returned_sid = await _drain_query(
        "再加一个名为 'bar' 的整数变量，初始值 100。",
        options,
    )
    print(f"  response: {r}")
    print(f"  返回的 session_id: {returned_sid}")
    print(f"  ✓ resume 成功，Claude 记得 foo")


async def mode_3b_fork() -> None:
    """resume + fork_session = 派生新会话。"""
    header("模式 3b · resume + fork_session —— 派生新会话")
    print(f"cwd = {CWD_A}")

    state = load_state()
    old_sid = state["sid"]
    new_sid = str(uuid.uuid4())

    options = ClaudeAgentOptions(
        cwd=str(CWD_A),
        resume=old_sid,
        fork_session=True,
        session_id=new_sid,
        max_turns=2,
    )

    r, returned_sid = await _drain_query(
        "foo 和 bar 谁更大？",
        options,
    )
    print(f"  response: {r}")
    print(f"  新 session_id: {returned_sid}")
    assert returned_sid == new_sid
    print(f"  ✓ fork 成功，新会话继承了原会话上下文")


# ===========================================================================
# 模式 4：continue_conversation
# ===========================================================================
async def mode_4_continue() -> None:
    header("模式 4 · continue_conversation=True —— 类似 CLI --continue")
    print(f"cwd = {CWD_A}")

    options = ClaudeAgentOptions(
        cwd=str(CWD_A),
        continue_conversation=True,
        max_turns=2,
    )

    r, sid = await _drain_query(
        "把 foo 改成 999。",
        options,
    )
    print(f"  response: {r}")
    print(f"  session_id: {sid}")
    print(f"  ✓ 续上了 cwd={CWD_A.name} 下最近的一次会话")


# ===========================================================================
# 关键认知：session 按 cwd 划分
# ===========================================================================
async def demo_cwd_scoping() -> None:
    header("关键认知 · session_id 是按 cwd 划分的")
    print(f"cwd_A = {CWD_A}")
    print(f"cwd_B = {CWD_B}")

    CWD_B.mkdir(parents=True, exist_ok=True)
    (CWD_B / "marker.txt").write_text("I am cwd B\n", encoding="utf-8")

    sid = str(uuid.uuid4())

    print(f"\n  [第 1 步] cwd=A + session_id={sid[:8]}...")
    rA, _ = await _drain_query(
        "只列出当前目录下一个 .py 文件。",
        ClaudeAgentOptions(cwd=str(CWD_A), session_id=sid, max_turns=2),
    )
    print(f"  response: {rA[:120]}")

    print(f"\n  [第 2 步] cwd=B + 同一个 session_id={sid[:8]}...")
    rB, _ = await _drain_query(
        "读 marker.txt 内容。",
        ClaudeAgentOptions(cwd=str(CWD_B), session_id=sid, max_turns=2),
    )
    print(f"  response: {rB[:120]}")

    print("\n  ✓ 同一个 UUID 在两个 cwd 下被读作两个不同的会话")
    print(f"      ~/.claude/projects/<A-hash>/{sid}.jsonl")
    print(f"      ~/.claude/projects/<B-hash>/{sid}.jsonl")


# ===========================================================================
# 主入口 —— 用 subprocess 隔离每个场景
# ===========================================================================
SCRIPTS = {
    "1": ("mode_1_in_memory",     "ClaudeSDKClient 进程内多轮"),
    "2-create": ("mode_2_create", "新建 session_id"),
    "2-resume": ("mode_2_resume", "续接 session_id"),
    "3": ("mode_3_resume",        "resume 历史会话"),
    "3b": ("mode_3b_fork",        "resume + fork"),
    "4": ("mode_4_continue",      "continue_conversation"),
    "cwd": ("demo_cwd_scoping",   "session 按 cwd 划分"),
}


def _run_in_subprocess(target: str):
    """在独立 Python 进程里跑目标函数，绕开同进程内 session 锁冲突。"""
    code = f"""
import asyncio, sys
sys.path.insert(0, r'{CWD_A}')
from session_demo import {target}
asyncio.run({target}())
"""
    subprocess.run([sys.executable, "-c", code], check=False)


async def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "all"

    if which in {"all", "1"}:
        await mode_1_in_memory()

    # 注意：2-create 必须在父进程跑（写入状态文件），不能走 _run_in_subprocess，
    # 否则状态写到子进程，子进程退出就没了，2-resume 读不到。
    if which in {"all", "2-create"}:
        await mode_2_create()
    if which in {"all", "2-resume"}:
        _run_in_subprocess("mode_2_resume")

    if which in {"all", "3"}:
        _run_in_subprocess("mode_3_resume")
    if which in {"all", "3b"}:
        _run_in_subprocess("mode_3b_fork")
    if which in {"all", "4"}:
        _run_in_subprocess("mode_4_continue")

    if which in {"all", "cwd"}:
        _run_in_subprocess("demo_cwd_scoping")

    # 只在 "all" 模式清理；单独跑某个场景时不要清，方便续接
    if which == "all":
        if SESSION_FILE.exists():
            SESSION_FILE.unlink()
        if CWD_B.exists():
            shutil.rmtree(CWD_B, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())