"""Vision tools routed to the local Qwen-VL model (qwen3-vl:2b / qwen2.5vl:3b).

Answers are streamed straight to the user (``direct``) so there is no second,
slower pass through the chat model.
"""

from __future__ import annotations

from ..safety import ConfirmSpec, Risk
from . import ToolContext, ToolResult, params, tool


@tool(
    "analyze_screen",
    "Take a screenshot of the user's screen and answer a question about it (errors, windows, text, images).",
    params({"question": {"type": "string", "description": "What to look for / the user's question"}}, ["question"]),
    group="vision",
    direct=True,
    timeout_s=300,
)
async def analyze_screen(ctx: ToolContext, question: str) -> ToolResult:
    s = ctx.services
    img = await s.capture.screen()
    b64 = s.capture.encode(img, ctx.settings.models.vision_max_side)
    answer = await s.agent.vision_answer(question, [b64], ctx.source, ctx.on_reply_delta)
    return ToolResult(True, answer or "I couldn't make out anything on the screen.", direct=True, summary="Analyzed the screen")


def _confirm_webcam(args: dict, ctx: ToolContext) -> ConfirmSpec:
    return ConfirmSpec(
        title="Use the webcam?",
        details="Take one photo with your webcam and analyse it locally (nothing leaves this computer).",
        voice_prompt="May I take a picture with your webcam?",
    )


@tool(
    "analyze_webcam",
    "Take one webcam photo and answer a question about it (object recognition). The user confirms first.",
    params({"question": {"type": "string"}}, ["question"]),
    risk=Risk.CONFIRM,
    confirm=_confirm_webcam,
    group="vision",
    direct=True,
    timeout_s=300,
)
async def analyze_webcam(ctx: ToolContext, question: str) -> ToolResult:
    s = ctx.services
    img = await s.capture.webcam()
    b64 = s.capture.encode(img, ctx.settings.models.vision_max_side)
    answer = await s.agent.vision_answer(question, [b64], ctx.source, ctx.on_reply_delta)
    return ToolResult(True, answer or "I couldn't recognise anything.", direct=True, summary="Analyzed a webcam photo")
