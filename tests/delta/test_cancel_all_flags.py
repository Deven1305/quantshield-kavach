"""Delta's cancel-all only cancels the kinds whose flag is true; with none set it cancels nothing (testnet, 16 Dec
2026). KAVACH's own callers (the sample desk, the agent's tool, the ladder's actions, the flatten) send the flags."""

import json

import httpx
import respx
from mcp import Client

from kavach.agent.mcp_server import build_server
from kavach.delta.models import CANCEL_EVERY_KIND, cancel_all_covers


def test_each_kind_of_order_goes_only_with_its_flag():
    limit, reduce_only, stop = {}, {"reduce_only": True}, {"stop_order_type": "stop_loss_order"}
    assert not any(cancel_all_covers(order, {}) for order in (limit, reduce_only, stop))
    assert all(cancel_all_covers(order, CANCEL_EVERY_KIND) for order in (limit, reduce_only, stop))
    keep_exits = {**CANCEL_EVERY_KIND, "cancel_reduce_only_orders": False}  # the ladder's L3 cancel keeps exits
    assert cancel_all_covers(limit, keep_exits) and not cancel_all_covers(reduce_only, keep_exits)


@respx.mock
async def test_the_agent_s_cancel_all_tool_sends_the_flags():
    route = respx.delete("http://kavach/v2/orders/all").mock(
        return_value=httpx.Response(200, json={"success": True, "result": {}})
    )
    async with httpx.AsyncClient(base_url="http://kavach") as http:
        async with Client(build_server(http)) as client:
            await client.call_tool("cancel_all_orders", {"product_id": 84})
            await client.call_tool("cancel_all_orders", {})
    first, second = (call.request for call in route.calls)
    assert json.loads(first.content) == {**CANCEL_EVERY_KIND, "product_id": 84}
    assert json.loads(second.content) == CANCEL_EVERY_KIND
