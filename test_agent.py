"""Standalone checks for the agent layer. Run from the project root:

    .venv\\Scripts\\python.exe test_agent.py

It only touches a scratch folder under %TEMP%, never your real files.
"""
import asyncio
import shutil
import tempfile
from pathlib import Path

from jimmy.core.agent import PlanError, run_plan, validate
from jimmy.core.agent import tools as T


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def complete(self, messages, max_tokens=None):
        return self.reply


def check(label: str, cond: bool) -> None:
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        raise SystemExit(1)


def main() -> None:
    scratch = Path(tempfile.mkdtemp(prefix="jimmy_agent_"))
    try:
        # 1. Create folder, non-destructive, runs without confirmation.
        target = scratch / "College Projects"
        steps = validate({"steps": [{"tool": "create_folder", "args": {"path": str(target)}}]})
        report = run_plan(steps)
        check("create folder runs", report.success and target.is_dir())

        # 2. Find and largest-file analysis.
        (scratch / "a.bin").write_bytes(b"x" * 10)
        (scratch / "big.bin").write_bytes(b"x" * 5000)
        largest = T.largest_files(str(scratch), 1).data["largest"]
        check("largest file is big.bin", largest and largest[0]["path"].endswith("big.bin"))
        found = T.find_files(str(scratch), "big").data["matches"]
        check("find_files locates big.bin", len(found) == 1)

        # 3. Destructive step is held until confirmed.
        dest = scratch / "moved.bin"
        steps = validate({"steps": [{"tool": "move_path",
                                     "args": {"source": str(scratch / "a.bin"),
                                              "destination": str(dest)}}]})
        report = run_plan(steps)
        check("move waits for confirmation", report.pending_confirmation is not None
              and (scratch / "a.bin").exists() and not dest.exists())
        report = run_plan(steps, confirmed=True)
        check("move runs after confirmation", report.success and dest.exists())

        # 4. Never overwrite an existing target.
        (scratch / "c.bin").write_bytes(b"new")
        dest.write_bytes(b"keep")
        steps = validate({"steps": [{"tool": "copy_path",
                                     "args": {"source": str(scratch / "c.bin"),
                                              "destination": str(dest)}}]})
        report = run_plan(steps, confirmed=True)
        check("copy refuses to overwrite", report.failed is not None
              and dest.read_bytes() == b"keep")

        # 5. Planner validation rejects bad plans.
        for bad in [
            {"steps": [{"tool": "delete_everything", "args": {}}]},
            {"steps": [{"tool": "create_folder", "args": {"path": "x", "force": True}}]},
            {"steps": "nope"},
        ]:
            try:
                validate(bad)
                check(f"rejects {bad}", False)
            except PlanError:
                check(f"rejects bad plan {str(bad)[:40]}", True)

        # 6. Async planner end-to-end with a fake model reply.
        from jimmy.core.agent import make_plan
        reply = '```json\n{"steps":[{"tool":"create_folder","args":{"path":"desktop/Test"}}]}\n```'
        plan = asyncio.run(make_plan(FakeLLM(reply), "create a folder called Test on my desktop"))
        check("planner parses fenced JSON", len(plan) == 1 and plan[0].tool == "create_folder")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print("All agent checks passed.")


if __name__ == "__main__":
    main()
