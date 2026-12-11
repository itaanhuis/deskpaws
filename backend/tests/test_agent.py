import asyncio

import pytest
from PIL import Image

from companion.agent import SentenceSplitter, ThinkFilter, extract_text_tool_calls, is_screen_question
from companion.safety import ConfirmSpec, Risk
from companion.tools import REGISTRY, ToolResult, params

from conftest import RecordingHub, stream_text, tool_call


# --- test-only tools ---------------------------------------------------------- #
if REGISTRY.get("test_magic_number") is None:
    @REGISTRY.tool("test_magic_number", "Return the magic number for a word.",
                   params({"word": {"type": "string"}, "times": {"type": "integer"}}, ["word"]), group="test")
    def _magic(ctx, word: str, times: int = 1) -> str:
        return f"magic({word})={len(word) * 7 * times}"

    @REGISTRY.tool("test_risky", "Do something risky.", params({"what": {"type": "string"}}, ["what"]),
                   risk=Risk.CONFIRM, group="test",
                   confirm=lambda args, ctx: ConfirmSpec(title=f"Do {args['what']}?"))
    def _risky(ctx, what: str) -> str:
        return f"did {what}"


async def _started(services):
    services.hub.bind_loop(asyncio.get_running_loop())
    await services.models.refresh()


async def test_tool_loop_native_tool_calls(services, fake_ollama):
    await _started(services)
    rec = RecordingHub(services.hub)
    fake_ollama.chat_script = [
        tool_call("test_magic_number", {"word": "paws", "times": "2"}),  # "2" must be coerced to int
        stream_text("The magic number is 56. Anything else?"),
    ]
    spoken = []
    result = await services.agent.handle("what is the magic number for paws twice?", on_sentence=spoken.append)

    assert result.text == "The magic number is 56. Anything else?"
    assert result.tool_calls == 1
    # second request must contain the assistant tool call and the tool result
    second = fake_ollama.chat_requests[1]["messages"]
    assert second[-2]["tool_calls"][0]["function"]["name"] == "test_magic_number"
    assert second[-1] == {"role": "tool", "content": "magic(paws)=56", "tool_name": "test_magic_number"}
    # tools were offered, offline tools hidden
    offered = {t["function"]["name"] for t in fake_ollama.chat_requests[0]["tools"]}
    assert "test_magic_number" in offered and "web_search" not in offered
    # events in order and sentences spoken
    types = rec.types()
    assert types.index("tool_call") < types.index("tool_result") < types.index("assistant_end")
    last_delta = max(i for i, t in enumerate(types) if t == "assistant_delta")
    assert last_delta < types.index("assistant_end")
    assert spoken == ["The magic number is 56.", "Anything else?"]
    assert services.agent.ui_history()[-1] == {"role": "assistant", "text": "The magic number is 56. Anything else?"}


async def test_tool_loop_text_encoded_tool_call(services, fake_ollama):
    await _started(services)
    rec = RecordingHub(services.hub)
    fake_ollama.chat_script = [
        stream_text('<tool_call>{"name": "test_magic_number", "arguments": {"word": "cat"}}</tool_call>'),
        stream_text("It is 21."),
    ]
    result = await services.agent.handle("magic number for cat")
    assert result.text == "It is 21."
    deltas = "".join(e["delta"] for e in rec.events if e["type"] == "assistant_delta")
    assert "<tool_call>" not in deltas  # raw tool JSON never shown to the user
    assert fake_ollama.chat_requests[1]["messages"][-1]["content"] == "magic(cat)=21"


async def test_risky_tool_declined_without_ui(services, fake_ollama):
    await _started(services)
    fake_ollama.chat_script = [tool_call("test_risky", {"what": "it"}), stream_text("Okay, I won't.")]
    result = await services.agent.handle("do the risky thing")
    tool_msg = fake_ollama.chat_requests[1]["messages"][-1]
    assert "declined" in tool_msg["content"]
    assert result.text == "Okay, I won't."


async def test_risky_tool_approved_via_ui(services, fake_ollama):
    await _started(services)
    rec = RecordingHub(services.hub)

    class FakeWS:
        async def send_text(self, text):
            pass

    await services.hub.add_client(FakeWS(), "drawer")
    fake_ollama.chat_script = [tool_call("test_risky", {"what": "backup"}), stream_text("Done!")]

    async def approve_when_asked():
        for _ in range(200):
            reqs = [e for e in rec.events if e["type"] == "ui_request"]
            if reqs:
                assert reqs[0]["method"] == "confirm"
                assert reqs[0]["params"]["title"] == "Do backup?"
                services.hub.resolve_ui(reqs[0]["id"], {"approved": True})
                return
            await asyncio.sleep(0.01)

    approver = asyncio.create_task(approve_when_asked())
    result = await services.agent.handle("make a backup")
    await approver
    assert fake_ollama.chat_requests[1]["messages"][-1]["content"] == "did backup"
    assert result.text == "Done!"
    audit = services.paths.audit_log.read_text()
    assert '"tool": "test_risky"' in audit and '"decision": "approved"' in audit


async def test_screen_question_goes_to_vision_model(services, fake_ollama):
    await _started(services)

    async def fake_screen():
        return Image.new("RGB", (1920, 1080), (30, 120, 200))

    services.capture.screen = fake_screen
    fake_ollama.chat_script = [stream_text("You are looking at a blue screen.")]
    spoken = []
    result = await services.agent.handle("What am I looking at?", on_sentence=spoken.append)
    req = fake_ollama.chat_requests[0]
    assert req["model"] == "qwen3-vl:2b"
    assert len(req["messages"][-1]["images"]) == 1
    assert result.text == "You are looking at a blue screen."
    assert spoken == ["You are looking at a blue screen."]


async def test_ollama_down_gives_friendly_error(services, fake_ollama):
    await _started(services)
    fake_ollama.running = False
    result = await services.agent.handle("hello")
    assert result.error and "Ollama" in result.text


async def test_cancel_turn(services, fake_ollama):
    await _started(services)

    fake_ollama.delay = 0.5
    fake_ollama.chat_script = [stream_text("late")]
    task = asyncio.create_task(services.agent.handle("hi"))
    await asyncio.sleep(0.05)
    await services.agent.cancel()
    result = await task
    assert result.cancelled


# --- pure helpers ------------------------------------------------------------- #
def test_think_filter_streaming():
    tf = ThinkFilter()
    out = "".join(tf.feed(p) for p in ["Hel", "lo <thi", "nk>secret plan</th", "ink> world", "!"]) + tf.flush()
    assert out == "Hello  world!"


def test_sentence_splitter_keeps_decimals():
    sp = SentenceSplitter()
    out = sp.feed("Version 3.5 is out now. It is ") + sp.feed("great! Really") + sp.flush()
    assert out == ["Version 3.5 is out now.", "It is great! Really"]


def test_extract_text_tool_calls_variants():
    known = {"open_app"}
    assert extract_text_tool_calls('```json\n{"name": "open_app", "arguments": {"name": "Firefox"}}\n```', known) == [
        {"function": {"name": "open_app", "arguments": {"name": "Firefox"}}}]
    assert extract_text_tool_calls('{"name": "rm_rf", "arguments": {}}', known) == []
    assert extract_text_tool_calls('{"name": "open_app", "arguments": "{\\"name\\": \\"vim\\"}"}', known)[0]["function"]["arguments"] == {"name": "vim"}


@pytest.mark.parametrize("text,expected", [
    ("What am I looking at?", True),
    ("can you help me with this error", True),
    ("wat zie ik op mijn scherm?", True),
    ("What is the capital of France?", False),
])
def test_screen_intent(text, expected):
    assert is_screen_question(text) is expected
