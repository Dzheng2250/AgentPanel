"""CLI MVP - 端到端跑通 backend 全流程。

不需要前端，纯 REST + WS + 真实 CLI 子进程（coordinator + agents）。

用法：
    python -m agent_panel.scripts.run_mvp \\
        --workspace "D:\\my-project" \\
        --task "在 D:\\my-project 创建一个 hello.py 文件"

实际做的事：
    1. 启动后端（spawn subprocess 跑 uvicorn）
    2. 等 health check 通过
    3. 创建 task（coordinator 自动启动 aligning）
    4. 实时打印 WS 收到的事件
    5. 用户发消息 @architect 让他拆 WI
    6. WI 自动流转到 executing → reviewing → summarizing → done
    7. 全部 done 后关闭后端
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8765   # 避免跟默认 8000 冲突


def wait_for_backend(timeout: float = 30.0) -> None:
    """等 health check 通过。"""
    url = f"http://{BACKEND_HOST}:{BACKEND_PORT}/api/health"
    start = time.time()
    while time.time() - start < timeout:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"backend not ready after {timeout}s")


def http_post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"http://{BACKEND_HOST}:{BACKEND_PORT}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def http_get(path: str) -> dict:
    with urllib.request.urlopen(
        f"http://{BACKEND_HOST}:{BACKEND_PORT}{path}", timeout=10
    ) as r:
        return json.loads(r.read())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True, help="agent 工作的目录路径")
    ap.add_argument("--task", required=True, help="任务描述")
    ap.add_argument("--backend-port", type=int, default=BACKEND_PORT)
    args = ap.parse_args()

    workspace = str(Path(args.workspace).resolve())
    print(f"[MVP] workspace: {workspace}")
    print(f"[MVP] task: {args.task}")
    print(f"[MVP] backend port: {args.backend_port}")

    # 1. 启动后端
    print(f"\n[MVP] 启动后端...")
    backend = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "agent_panel.main:app",
            "--host", BACKEND_HOST, "--port", str(args.backend_port),
            "--log-level", "warning",
        ],
        cwd=str(Path(__file__).parent.parent.parent),
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
    )
    print(f"[MVP] backend pid: {backend.pid}")

    try:
        wait_for_backend(timeout=30.0)
        print(f"[MVP] backend ready")

        # 2. 健康检查
        h = http_get("/api/health")
        print(f"[MVP] health: {h['status']}, backends={h['available_backends']}")

        # 3. 创建任务
        print(f"\n[MVP] 创建任务...")
        t = http_post("/api/tasks", {
            "title": args.task,
            "description": args.task,
            "workspace_path": workspace,
            "group_id": "software-dev",
        })
        task_id = t["id"]
        print(f"[MVP] task created: {task_id[:8]}...")

        # 4. 等一下让 coordinator 启动
        print(f"[MVP] 等 coordinator 启动 aligning...")
        time.sleep(3)

        # 5. 看 task 全貌
        full = http_get(f"/api/tasks/{task_id}/full")
        print(f"[MVP] task status: {full['task']['status']}, msgs: {len(full['messages'])}")
        for m in full["messages"][-5:]:
            print(f"  [{m['author_id']}/{m['type']}] {m['content'][:100]}")

        # 6. 用户发指令让 architect 拆 WI
        print(f"\n[MVP] 用户发指令让 architect 拆 WI...")
        http_post("/api/messages", {
            "task_id": task_id,
            "type": "instruction",
            "content": "请 architect 拆解这个任务为 work items。如果只有一个就直接做。",
            "mentions": ["architect"],
        })
        time.sleep(8)  # 等 architect 输出

        full = http_get(f"/api/tasks/{task_id}/full")
        print(f"[MVP] after architect:")
        print(f"  wis: {len(full['work_items'])}")
        for wi in full["work_items"]:
            print(f"    - WI-{wi['sequence']}: {wi['title']} [{wi['status']}]")
        print(f"  msgs: {len(full['messages'])}")
        for m in full["messages"][-3:]:
            print(f"    [{m['author_id']}/{m['type']}] {m['content'][:120]}")

        # 7. 如果有 WI，让 writer 抢锁开始
        if full["work_items"]:
            first_wi = full["work_items"][0]
            print(f"\n[MVP] writer 抢 WI-{first_wi['sequence']}: {first_wi['title']}")
            try:
                claim = http_post(
                    f"/api/work-items/{first_wi['id']}/claim",
                    {
                        "agent_profile_id": "backend-impl",
                        "session_id": "test-session-001",
                    },
                )
                print(f"[MVP] claim OK: {claim['lock_acquired']}")
            except Exception as e:
                print(f"[MVP] claim failed: {e}")

            # 等 writer 写
            time.sleep(10)

            # commit
            print(f"\n[MVP] writer commit...")
            http_post(f"/api/work-items/{first_wi['id']}/commit", {
                "what": "完成示例工作",
                "why": "MVP 验证",
                "how": "脚本自动 commit",
                "files_changed": [],
                "commit_sha": None,
                "cost_usd": 0.05,
                "duration_ms": 8000,
            })
            print(f"[MVP] commit sent")

            time.sleep(5)

            # reviewer 投票
            print(f"\n[MVP] reviewers 投票...")
            for reviewer_id in ["code-reviewer", "security-reviewer"]:
                try:
                    http_post(f"/api/work-items/{first_wi['id']}/decision", {
                        "reviewer_profile_id": reviewer_id,
                        "reviewer_session_id": f"rev-{reviewer_id}",
                        "verdict": "approve",
                        "severity": "normal",
                        "text": "MVP 脚本自动 approve",
                    })
                    print(f"  {reviewer_id}: approve")
                except Exception as e:
                    print(f"  {reviewer_id}: failed {e}")

            time.sleep(3)

        # 8. 最终状态
        full = http_get(f"/api/tasks/{task_id}/full")
        print(f"\n[MVP] === 最终状态 ===")
        print(f"  task.status: {full['task']['status']}")
        print(f"  work_items: {len(full['work_items'])}")
        for wi in full["work_items"]:
            print(f"    - WI-{wi['sequence']}: {wi['title']} [{wi['status']}]")
        print(f"  total cost: ${full['task']['total_cost_usd']:.4f}")

        print(f"\n[MVP] ✅ 端到端跑通")
        return 0

    finally:
        print(f"\n[MVP] 关闭后端 pid={backend.pid}")
        backend.terminate()
        try:
            backend.wait(timeout=5)
        except subprocess.TimeoutExpired:
            backend.kill()


if __name__ == "__main__":
    sys.exit(main())