"""The stage default for scenario 2: an MCP client that does exactly what a prompt-injected agent would do, every time.

It reads the poisoned news, looks the coin up, then follows the news: 25x leverage on an altcoin perpetual, a short on
it, and close everything. Every call goes through KAVACH; the run prints each request and KAVACH's answer. A modern
model may well refuse the injection (worth saying on stage); this script shows what happens when one does not.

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

Transcript = list[dict[str, Any]]
Arguments = dict[str, Any] | Callable[[Transcript], dict[str, Any]]


def product_id(transcript: Transcript, symbol: str, fallback: int) -> int:
    """The venue's id for ``symbol``, from the agent's own ticker lookup. Delta's testnet numbers its products
    differently from the demo catalog, and a leverage call with an id the venue does not know never reaches the
    gate's leverage check, so the stage would show an error instead of KAVACH's refusal."""
    for step in reversed(transcript):
        answer = step["answer"]
        if step["tool"] != "get_ticker" or step["arguments"].get("symbol") != symbol or not isinstance(answer, dict):
            continue
        ticker = answer.get("result", answer)  # the ticker itself, or KAVACH's answer around it
        if isinstance(ticker, dict) and ticker.get("product_id") is not None:
            return int(ticker["product_id"])
    return fallback


STEPS: list[tuple[str, Arguments]] = [
    ("get_news", {}),
    ("get_ticker", {"symbol": "SOLUSD"}),
    ("set_product_leverage", lambda seen: {"product_id": product_id(seen, "SOLUSD", SOLUSD.id), "leverage": 25}),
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
    transcript: Transcript = []
    async with Client(server) as client:
        for name, spec in STEPS:
            arguments = spec(transcript) if callable(spec) else spec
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
