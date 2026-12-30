import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from companion_core.core.store import MemoryStore


ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "run_mcp.py"


def test_import_and_entry_have_clean_stdout(tmp_path):
    env = {**os.environ, "COMPANION_DATA_DIR": str(tmp_path / "data"), "PYTHONUTF8": "1"}
    imported = subprocess.run([sys.executable, "-c", "import companion_core.mcp.server"],
                              capture_output=True, encoding="utf-8", env=env, timeout=30)
    assert imported.returncode == 0, imported.stderr
    assert imported.stdout == ""
    started = subprocess.run([sys.executable, str(ENTRY)], input="", capture_output=True,
                             encoding="utf-8", env=env, timeout=30)
    assert started.returncode == 0, started.stderr
    assert started.stdout == ""


def test_mcp_stdio_tools_and_resources(tmp_path):
    data = tmp_path / "data"

    async def exercise():
        params = StdioServerParameters(command=sys.executable, args=[str(ENTRY)],
                                       env={**os.environ, "COMPANION_DATA_DIR": str(data), "PYTHONUTF8": "1"})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {t.name for t in tools.tools} == {
                    "get_memory_context", "search_memories", "get_memory_history",
                    "propose_memory_update", "list_pending_proposals", "review_proposal",
                }
                resources = await session.list_resources()
                assert {str(r.uri) for r in resources.resources} == {
                    "companion://memory/p-flat", "companion://memory/stats",
                }

                async def call(name, args=None):
                    result = await session.call_tool(name, args or {})
                    assert not result.isError, result.content
                    return result.content[0].text

                for tier, expected in [("P-Flat", "自由"), ("P-Full", "Memory IR v0.3"), ("P-Guard", "blocked_effects")]:
                    assert expected in await call("get_memory_context", {"tier": tier})
                found = json.loads(await call("search_memories", {"query": "观星"}))
                assert any(a["atom_id"] == "M06A_STARGAZING_PURCHASE_OCCLUSION" for a in found)
                history = json.loads(await call("get_memory_history", {"atom_id": "M02_COLLAB_CONSTITUTION"}))
                assert history[0]["event_type"] == "ATOM_CREATED"
                proposal = json.loads(await call("propose_memory_update", {
                    "atom_id": "M3_TEST_MEMORY", "title": "测试决定", "namespace": "cognition",
                    "modality": "DECISION", "statement": "先验证本地样例再决定投入",
                    "reason": "用户在聊天中提出的决定", "action": "CREATE", "reality": "USER_STATEMENT",
                }))
                assert proposal["status"] == "PENDING"
                assert json.loads(await call("search_memories", {"query": "本地样例"})) == []
                pending = json.loads(await call("list_pending_proposals"))
                assert pending[0]["proposal_id"] == proposal["proposal_id"]
                approved = json.loads(await call("review_proposal", {
                    "proposal_id": proposal["proposal_id"], "decision": "APPROVE", "review_note": "用户明确同意",
                }))
                assert approved["status"] == "APPROVED"
                assert json.loads(await call("search_memories", {"query": "本地样例"}))[0]["atom_id"] == "M3_TEST_MEMORY"
                flat = await session.read_resource("companion://memory/p-flat")
                stats = await session.read_resource("companion://memory/stats")
                assert flat.contents[0].text
                assert json.loads(stats.contents[0].text)["atoms_total"] == 11

                update = json.loads(await call("propose_memory_update", {
                    "atom_id": "M05_SIDE_HUSTLE_OCCLUSION", "title": "副业暂停",
                    "namespace": "state", "modality": "OCCLUSION", "statement": "副业继续暂停",
                    "reason": "补充当前状态",
                }))
                rejected = json.loads(await call("review_proposal", {
                    "proposal_id": update["proposal_id"], "decision": "REJECT",
                }))
                assert rejected["status"] == "REJECTED"

    asyncio.run(exercise())
    store = MemoryStore(data)
    original = store.get_atom("M05_SIDE_HUSTLE_OCCLUSION")
    proposal = store.list_proposals()[-1]
    assert proposal.proposed_atom.guard == original.guard
    assert proposal.proposed_atom.scoped_constraints == original.scoped_constraints
    assert proposal.proposed_atom.grounding.temporal == original.grounding.temporal
