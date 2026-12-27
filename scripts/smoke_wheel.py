"""Prove the built package works outside this repo.

Builds the wheel, installs it in a fresh virtual environment in a temporary folder, starts `lyra-mcp` over
stdio with the MCP client, and lists its tools. Exit 0: all seven. Exit 1: the package is broken.
Exit 2: the check itself couldn't run.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters

REPO = Path(__file__).resolve().parent.parent
TOOLS = 7


def run(*command: str | Path) -> None:
    result = subprocess.run([str(part) for part in command], cwd=REPO, capture_output=True, encoding="utf-8")
    if result.returncode:
        print(result.stdout + result.stderr, file=sys.stderr)
        raise SystemExit(2)


async def tool_names(server: Path, home: Path) -> list[str]:
    environment = {**os.environ, "LYRA_HOME": str(home)}
    for name in ("PYTHONPATH", "VIRTUAL_ENV", "PYTHONHOME"):
        environment.pop(name, None)
    parameters = StdioServerParameters(command=str(server), args=[], env=environment, cwd=str(home))
    async with asyncio.timeout(60):
        async with Client(parameters) as client:
            return [tool.name for tool in (await client.list_tools()).tools]


def main() -> int:
    uv = shutil.which("uv") or os.environ.get("UV")
    if not uv:
        print("uv is not on PATH; it is needed to build the wheel", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="lyra smoke ", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        home = work / "home"
        home.mkdir()
        run(uv, "build", "--wheel", "--out-dir", work / "dist")
        wheel = next((work / "dist").glob("*.whl"))
        run(uv, "venv", "--python", sys.executable, work / "venv")
        scripts = work / "venv" / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        run(uv, "pip", "install", "--python", python, wheel)
        server = scripts / ("lyra-mcp.exe" if os.name == "nt" else "lyra-mcp")
        try:
            names = asyncio.run(tool_names(server, home))
        except Exception as error:  # noqa: BLE001 - any failure to start or answer is the finding
            print(f"the installed server did not start or answer: {error!r}", file=sys.stderr)
            started = subprocess.run(
                [str(server)], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=30
            )
            print(started.stderr[-1500:], file=sys.stderr)
            return 1
    print(f"{wheel.name}: {len(names)} tools: {', '.join(names)}")
    return 0 if len(names) == TOOLS else 1


if __name__ == "__main__":
    raise SystemExit(main())
