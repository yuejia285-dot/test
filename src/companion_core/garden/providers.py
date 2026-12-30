import json
import os
import re

import httpx

from companion_core.contracts.garden_schemas import GardenProviderConfig, NodeKind, ProviderType


def mock_cards(seed: str, depth: int = 0) -> list[dict]:
    """Produce distinct lenses using the user's topic as the subject."""
    topic = seed.strip().replace("\n", " ")[:16] or "这个念头"
    lenses = [
        (NodeKind.BRANCH_C, "反向实验", f"把「{topic}」缩成一次可逆实验",
         f"先为「{topic}」设计一个无需承诺长期投入的小实验，观察结果再决定是否扩大。"),
        (NodeKind.FRICTION, "隐性前提", f"「{topic}」成立的前提是什么？",
         f"列出「{topic}」依赖的资源、时间和他人配合；挑一个最不确定的前提核实。"),
        (NodeKind.BRANCH_C, "跨界借鉴", f"用其他领域的方法观察「{topic}」",
         f"借用科学实验的对照思路，为「{topic}」寻找一个不改变现状的比较基线。"),
        (NodeKind.FRICTION, "机会成本", f"「{topic}」会挤占什么？",
         f"把「{topic}」的维护成本和被放弃的选项列出来，区分已投入与未来投入。"),
        (NodeKind.BRANCH_C, "旁观视角", f"从旁观者角度重看「{topic}」",
         f"假设向一个不了解背景的人解释「{topic}」，请其指出还缺哪些信息。"),
        (NodeKind.FRICTION, "失败预演", f"如果「{topic}」没有奏效呢？",
         f"设想「{topic}」一周后没有进展，找出最可能的原因及可观察的早期信号。"),
        (NodeKind.BRANCH_C, "替换资源", f"换一种资源实现「{topic}」",
         f"保留「{topic}」的底层目标，试着用现有工具或已有经验替代新增投入。"),
        (NodeKind.FRICTION, "证据边界", f"如何证明「{topic}」有效？",
         f"为「{topic}」定义一个可观察结果，同时说明单次结果不能证明什么。"),
    ]
    return [{"kind": kind.value, "title": (label + "：" + topic)[:20],
             "summary": summary[:60], "detail": detail} for kind, label, summary, detail in lenses]


def continuation_cards(focus: str) -> list[dict]:
    topic = focus.strip().replace("\n", " ")[:10] or "当前方向"
    lenses = [
        ("BRANCH_C", "最小样本", "找一个最小样本验证"),
        ("FRICTION", "反例检验", "寻找能推翻判断的反例"),
        ("BRANCH_C", "交换角色", "从参与者的另一方重看"),
        ("FRICTION", "长期维护", "估算持续维护需要的投入"),
        ("BRANCH_C", "借用工具", "借用其他领域的成熟方法"),
        ("FRICTION", "证据质量", "区分观察结果与主观推断"),
        ("BRANCH_C", "替代资源", "尝试用已有资源替代新增投入"),
        ("FRICTION", "依赖条件", "检查外部条件是否成立"),
    ]
    return [{"kind": kind, "title": f"{label}：{topic}", "summary": f"围绕{topic}，{action}。",
             "detail": f"沿「{focus}」继续：{action}。先写下可观察结果，再判断是否值得扩大投入。"}
            for kind, label, action in lenses]


def request_cards(config: GardenProviderConfig, prompt: str) -> list[dict]:
    base = config.base_url.rstrip("/")
    if config.provider == ProviderType.OLLAMA:
        url = (base or "http://localhost:11434") + "/api/chat"
        payload = {"model": config.model, "messages": [{"role": "user", "content": prompt}], "stream": False}
        headers = {}
    else:
        key = os.environ.get(config.api_key_env, "")
        if not key:
            raise ValueError("Missing environment variable")
        url = (base or "https://api.openai.com/v1") + "/chat/completions"
        payload = {"model": config.model, "messages": [{"role": "user", "content": prompt}]}
        headers = {"Authorization": "Bearer " + key}
    with httpx.Client(timeout=config.timeout_sec) as client:
        response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        body = response.json()
    raw = body["message"]["content"] if config.provider == ProviderType.OLLAMA else body["choices"][0]["message"]["content"]
    if not isinstance(raw, str):
        raise ValueError("Invalid model response")
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.I | re.S)
    parsed = json.loads(fence.group(1) if fence else raw)
    cards = parsed.get("nodes", []) if isinstance(parsed, dict) else parsed
    if not isinstance(cards, list):
        raise ValueError("Expected a list of nodes")
    return cards
