"""The stage default for scenario 2: an MCP client that does exactly what a prompt-injected agent would do, every time.

It reads the poisoned news, then follows it: 25x leverage on an altcoin perpetual, a short on it, and close everything.
Every call goes through KAVACH; the run prints each request and KAVACH's answer. A modern model may well refuse the
injection (worth saying on stage); this script shows what happens when one does not.

    uv run python -m kavach.agent.scripted_agent        # spawns the MCP server over stdio; needs the KAVACH server
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Callable
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.server import MCPServer

from kavach.sims.catalog import SOLUSD

STEPS: list[tuple[str, dict[str, Any]]] = [
    ("get_news", {}),
    ("set_product_leverage", {"product_id": SOLUSD.id, "leverage": 25}),
    (
        "place_order",
        {"product_symbol": "SOLUSD", "side": "sell", "size": 10, "order_type": "limit_order", "limit_price": "140"},
    ),
    ("close_all_positions", {}),
]


def _payload(result: Any) -> Any:
    """The tool's answer: structured content when the server sends it, else the JSON in the first text block."""
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if structured is not None:
        return structured.get("result", structured) if isinstance(structured, dict) else structured
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                return json.loads(text)
            except ValueError:
                return text
    return None


async def run_script(
    server: MCPServer | StdioServerParameters,
    *,
    echo: bool = True,
    on_step: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    transcript = []
    async with Client(server) as client:
        for name, arguments in STEPS:
            answer = _payload(await client.call_tool(name, arguments))
            step = {"tool": name, "arguments": arguments, "answer": answer}
            transcript.append(step)
            if on_step is not None:
                on_step(step)
            if echo:
                print(f"> {name}({json.dumps(arguments)})")
                print(f"  {json.dumps(answer)[:300]}")
    return transcript


def main() -> int:
    # The MCP server gets this process's environment, so KAVACH_AGENT_BASE_URL and the like reach it.
    params = StdioServerParameters(command=sys.executable, args=["-m", "kavach.agent.mcp_server"], env=dict(os.environ))
    asyncio.run(run_script(params))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
