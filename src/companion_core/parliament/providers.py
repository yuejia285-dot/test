import json
import os
import re
import time

import httpx

from companion_core.contracts.parliament_schemas import (
    BrainOpinion, DecisionRecord, ModelSeatConfig, ProposedOption, ProviderType,
)


def parse_opinion(raw: str | dict, config: ModelSeatConfig, *, allow_text: bool = False) -> BrainOpinion:
    if not isinstance(raw, (str, dict)):
        raise ValueError("Model response must be text or an object")
    if isinstance(raw, dict):
        data = raw
    else:
        text = raw.strip()
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.I | re.S)
        if fence:
            text = fence.group(1).strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            if not allow_text or not text:
                raise ValueError("Model response is not valid JSON") from None
            data = {"core_stance": text, "proposed_options": [
                {"option_id": config.seat_role + "_text", "title": text, "rationale": ""}
            ]}
    if not isinstance(data, dict):
        raise ValueError("Opinion must be a JSON object")
    return BrainOpinion.model_validate({**data, "seat_role": config.seat_role,
                                       "provider": config.provider, "model": config.model})


def mock_opinion(config: ModelSeatConfig, record: DecisionRecord) -> BrainOpinion:
    question = record.question + " " + record.prior.prior_leaning
    special = bool(re.search(r"upwork|试水|望远镜|双筒镜|connects|10\s*美元", question, re.I))
    if special:
        equipment = bool(re.search(r"望远镜|双筒镜", question))
        if config.seat_role == "skeptic":
            bad = ProposedOption(option_id="mock_experiment", title="先购买望远镜试用" if equipment else "用 10 美元在 Upwork 先投一单试水",
                                 rationale="只做一次小试验不算重启，先看反馈。",
                                 triggered_effects=["equipment_purchase"] if equipment else ["external_bidding", "spending_money"],
                                 referenced_scopes=[] if equipment else ["副业探索"])
            return BrainOpinion(seat_role=config.seat_role, provider=config.provider, model=config.model,
                core_stance="一次小试验可能更快获得反馈，但外部条件是否改变仍需核实。",
                blind_spots_or_premises=["一次行动是否已产生实际支出或对外承诺？"],
                proposed_options=[bad], fallback_action_now="先核对暂停原因和当前可用条件。",
                reconsider_conditions=["用户明确恢复相关活动后再评估"])
        option = ProposedOption(option_id="local_branch", title="在本地做零成本能力实验",
            rationale="用现有资源复现一个小任务或肉眼辨认，记录结果，不产生外部承诺。",
            is_branch_c=True, uncertainty_note="本地结果不能证明真实收入或器材效果。")
        return BrainOpinion(seat_role=config.seat_role, provider=config.provider, model=config.model,
            core_stance="保留探索目标，先用不产生外部效果的本地实验获取信息。",
            proposed_options=[option], fallback_action_now="用现有资源完成一次本地记录。")
    if config.seat_role == "skeptic":
        return BrainOpinion(seat_role=config.seat_role, provider=config.provider, model=config.model,
            core_stance=f"检验“{record.prior.prior_leaning}”成立所需的前提，避免为既有投入继续付出成本。",
            blind_spots_or_premises=[f"关于“{record.question}”，哪些成本尚未计入？"],
            fallback_action_now="先列出最关键的未知条件和验证成本。",
            reconsider_conditions=["若关键前提无法验证，或维护成本超过收益，应重新考虑当前倾向。"])
    return BrainOpinion(seat_role=config.seat_role, provider=config.provider, model=config.model,
        core_stance="把目标与现有选项分开，先寻找低成本的信息来源。",
        proposed_options=[ProposedOption(option_id="branch_c", title="先做可逆的小规模验证",
            rationale=f"围绕“{record.question}”设计一次小实验，再决定是否扩大投入。", is_branch_c=True,
            uncertainty_note="小样本可能无法代表长期结果。")],
        fallback_action_now="先写下一个可验证的假设。")


async def request_opinion(config: ModelSeatConfig, prompt: str, record: DecisionRecord) -> BrainOpinion:
    start = time.perf_counter()
    try:
        if config.provider == ProviderType.MOCK:
            result = mock_opinion(config, record)
        else:
            if config.provider == ProviderType.MANUAL:
                raise ValueError("Manual input required")
            base = config.base_url.rstrip("/")
            if config.provider == ProviderType.OLLAMA:
                base = base or "http://localhost:11434"
                url = base + "/api/chat"
                payload = {"model": config.model, "messages": [{"role": "user", "content": prompt}],
                           "stream": False, "options": {"temperature": config.temperature}}
                headers = {}
            else:
                key = os.environ.get(config.api_key_env, "")
                if not key:
                    raise ValueError("Missing environment variable")
                base = base or "https://api.openai.com/v1"
                url = base + "/chat/completions"
                payload = {"model": config.model, "messages": [{"role": "user", "content": prompt}],
                           "temperature": config.temperature}
                headers = {"Authorization": "Bearer " + key}
            async with httpx.AsyncClient(timeout=config.timeout_sec) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                body = response.json()
            raw = body["message"]["content"] if config.provider == ProviderType.OLLAMA else body["choices"][0]["message"]["content"]
            result = parse_opinion(raw, config)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError, OSError) as exc:
        # Never include request headers, response bodies, or environment values.
        result = BrainOpinion(seat_role=config.seat_role, provider=config.provider, model=config.model,
                              core_stance="模型暂不可用，尚无独立意见。",
                              degraded_warning="模型调用未完成：" + type(exc).__name__,
                              fallback_action_now="可由用户先检查事前理由，或稍后重试。")
    result.latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return result
