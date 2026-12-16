"""Replay the directory questions through real tools against synthetic mailboxes."""

import json
import xml.etree.ElementTree as ET
from io import StringIO
from pathlib import Path

import httpx
import pytest
import respx
from mcp import Client

from patlive_mcp.server import mcp

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = (ROOT / "evals/workflows.xml").read_text(encoding="utf-8")
if "<!" in DOCUMENT:
    raise ValueError("DTD and entity declarations are forbidden in evaluation fixtures")
CASES = ET.ElementTree().parse(StringIO(DOCUMENT))
BASE = "https://api.patlive.com/v2/"


def mailbox(request):
    path = request.url.path.removeprefix("/v2/")
    if path == "calls/":
        params = request.url.params
        assert params["instanceId"] == "box-2"
        size = int(params["itemsPerPage"])
        start = (int(params["page"]) - 1) * size
        rows = [{"id": f"call-{i}"} for i in range(1, 202)]
        return httpx.Response(200, json={"calls": rows[start : start + size]})
    if path == "voicemails/vm-1/audio/":
        return httpx.Response(200, content=b"sample audio", headers={"content-type": "audio/mpeg"})
    data = {
        "calls/count/": {"New": 2, "Reviewed": 5},
        "calls/call-1/": {"id": "call-1", "voicemailId": "vm-1"},
        "instances/": [
            {"instanceId": "box-1", "name": "Intake"},
            {"instanceId": "box-2", "name": "Archive"},
        ],
        "userstatuses/": [{"userStatusId": "free", "label": "Available"}],
        "users/": {"userStatus": None},
    }
    return httpx.Response(200, json=data[path])


async def answer(client, case):
    async def read(name, **args):
        result = await client.call_tool(name, args)
        assert not result.is_error
        return result.structured_content

    if case < 3:
        result = await read("count_calls", instance_id="box-1")
        example = (ROOT / "README.md").read_text().split("```json")[1].split("```")[0]
        assert result == json.loads(example)
        counts = result["counts"]
        return (counts["New"], counts["Reviewed"], sum(counts.values()))[case]
    if case == 3:
        boxes = (await read("list_instances"))["instances"]
        return next(b["instanceId"] for b in boxes if b["name"] == "Intake")
    if case == 4:
        page = await read("list_instances", limit=1)
        coverage = "partial" if page["truncated"] else "complete"
        return f"{coverage} {page['returned_count']}"
    if case == 5:
        choices = (await read("list_user_statuses"))["user_statuses"]
        return next(x["userStatusId"] for x in choices if x["label"] == "Available")
    if case == 6:
        return (await read("get_current_user"))["user"]["userStatus"] or "unknown"
    if case == 7:
        return (await read("get_call", call_id="call-1"))["call"]["voicemailId"]
    if case == 8:
        return (await read("get_voicemail_audio", voicemail_id="vm-1"))["size_bytes"]
    boxes = (await read("list_instances"))["instances"]
    box = next(b["instanceId"] for b in boxes if b["name"] == "Archive")
    ids = []
    for page in range(1, 6):
        records = (await read("list_calls", instance_id=box, limit=100, page=page))["calls"]
        ids.extend(record["id"] for record in records)
        if len(records) < 100:
            break
    assert len(set(ids)) == len(ids) == 201
    return ids[-1]


@pytest.mark.parametrize("case", range(10))
async def test_workflow(case):
    with respx.mock(assert_all_mocked=True) as router:
        router.get(url__startswith=BASE).mock(side_effect=mailbox)
        async with Client(mcp) as client:
            assert str(await answer(client, case)) == CASES[case].findtext("answer")
        assert router.calls and all(c.request.method == "GET" for c in router.calls)
