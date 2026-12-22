"""Recover final-only Responses content and reject incomplete streams."""

from types import SimpleNamespace



def _response_error(response, reason):
    # Store only scalar diagnostics, never model content or credentials.
    usage = getattr(response, "usage", None)
    detail = getattr(usage, "output_tokens_details", None)
    diagnostics = {
        "response_id": getattr(response, "id", None),
        "model": getattr(response, "model", None),
        "status": getattr(response, "status", None),
        "reason": reason,
        "max_output_tokens": getattr(response, "max_output_tokens", None),
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
        "reasoning_tokens": getattr(detail, "reasoning_tokens", None),
    }
    diagnostics = {key: value for key, value in diagnostics.items()
                   if value is None or isinstance(value, (str, int, float, bool))}
    message = (
        "模型达到单次输出额度，回复未完成。已执行的步骤不会自动重跑；"
        "请先查看现有结果，再决定是否继续。（max_output_tokens）"
        if reason == "max_output_tokens" else f"模型响应未完成：{reason}"
    )
    error = RuntimeError(message)
    error.response_diagnostics = diagnostics
    return error

class CompleteResponseStream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        self.stream = await self.response.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self.response.__aexit__(*args)

    async def __aiter__(self):
        text = {}
        arguments = {}
        tools = set()
        completed = False
        async for event in self.stream:
            kind = event.type
            if kind in ("response.failed", "response.incomplete", "error"):
                response = getattr(event, "response", event)
                details = getattr(response, "incomplete_details", None)
                error = getattr(response, "error", None)
                reason = (
                    getattr(details, "reason", None)
                    or getattr(error, "code", None)
                    or kind
                )
                raise _response_error(response, reason)
            if kind == "response.output_text.delta":
                key = (event.item_id, getattr(event, "content_index", 0))
                text[key] = text.get(key, "") + event.delta
            elif (
                kind == "response.output_item.added"
                and event.item.type == "function_call"
            ):
                tools.add(event.item.id)
            elif kind == "response.function_call_arguments.delta":
                arguments[event.item_id] = arguments.get(event.item_id, "") + (
                    event.delta or ""
                )
            elif kind == "response.completed":
                response = event.response
                if getattr(response, "status", "completed") != "completed":
                    raise RuntimeError("模型响应结束状态异常")
                for item in getattr(response, "output", []) or []:
                    if item.type == "message":
                        for index, part in enumerate(item.content):
                            if part.type not in ("output_text", "refusal"):
                                continue
                            full = getattr(part, "text", None) or getattr(
                                part, "refusal", ""
                            )
                            sent = text.get((item.id, index), "")
                            if not full.startswith(sent):
                                raise RuntimeError("模型结束正文与流式正文不一致")
                            if full[len(sent) :]:
                                yield SimpleNamespace(
                                    type="response.output_text.delta",
                                    item_id=item.id,
                                    content_index=index,
                                    delta=full[len(sent) :],
                                )
                    elif item.type == "function_call":
                        if item.id not in tools:
                            yield SimpleNamespace(
                                type="response.output_item.added", item=item
                            )
                        full = item.arguments or "{}"
                        sent = arguments.get(item.id, "") if item.id in tools else ""
                        if not full.startswith(sent):
                            raise RuntimeError("模型结束工具参数与流式参数不一致")
                        if full[len(sent) :]:
                            yield SimpleNamespace(
                                type="response.function_call_arguments.delta",
                                item_id=item.id,
                                delta=full[len(sent) :],
                            )
                completed = True
            yield event
        if not completed:
            raise RuntimeError("模型流式连接中断，未收到完成事件；未自动重跑工具")
