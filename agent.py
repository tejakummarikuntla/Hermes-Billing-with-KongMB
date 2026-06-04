"""A research agent powered by Hermes, metered to Kong Konnect Metering & Billing.

The agent thinks (tokens) and acts (tool calls). Every token and every tool call is
metered straight to Kong. No gateway in the path.

It reaches Hermes over an OpenAI-compatible endpoint. The `openai` package here is
just the client library; it points at a Hermes server, not at OpenAI:
  - local  : Ollama serving Hermes 3   (LLM_BASE_URL=http://localhost:11434/v1)
  - hosted : Nous Research Hermes 4     (LLM_BASE_URL=https://inference-api.nousresearch.com/v1)

Hermes has two ways to call tools, picked by TOOL_MODE (default: auto):
  api    : the server exposes the OpenAI `tools` parameter and returns structured
           tool_calls. Hermes served by Ollama works this way.
  native : the endpoint does not expose `tools` (the Nous API), so the tool
           signatures go in the system prompt and Hermes emits <tool_call> tags
           that we parse. This is how Hermes is trained to call functions.

    python agent.py "Who founded Kong Inc. and what does the company build?"
"""
import os
import re
import sys
import json

from openai import OpenAI
from dotenv import load_dotenv

import tools
from metering import emit_token_event, emit_tool_event

load_dotenv()

BASE_URL = os.environ["LLM_BASE_URL"]
client = OpenAI(api_key=os.environ.get("LLM_API_KEY", "ollama"), base_url=BASE_URL)
MODEL = os.environ.get("MODEL", "hermes3")
MAX_STEPS = 10
MAX_TOKENS = 1024
TEMPERATURE = 0.3

# "api" = server-side tools parameter; "native" = Hermes <tool_call> parsing.
TOOL_MODE = os.environ.get("TOOL_MODE", "").lower() or (
    "native" if "nousresearch" in BASE_URL else "api")

SYSTEM = (
    "You are a research assistant. Use web_search to find sources, then call fetch_url ONLY "
    "with a url returned by web_search (never invent or guess URLs). After 1-2 searches and "
    "one fetch, call make_report exactly once with a title and concise findings that cite the "
    "source URLs. Then write a short 2-3 sentence summary as your final reply. Use at most 4 "
    "tools in total."
)

HERMES_TOOL_INSTRUCTIONS = (
    "You are provided with function signatures within <tools></tools> XML tags. To call a "
    "function, return a JSON object with its name and arguments within <tool_call></tool_call> "
    'tags, like:\n<tool_call>\n{"name": "web_search", "arguments": {"query": "..."}}\n</tool_call>\n'
    "Call one function per step. When you have the final answer, reply with plain text and no "
    "<tool_call> tags."
)

TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def hermes_system():
    sigs = "\n".join(json.dumps(t["function"]) for t in tools.TOOLS)
    return f"{SYSTEM}\n\n{HERMES_TOOL_INSTRUCTIONS}\nHere are the available tools:\n<tools>\n{sigs}\n</tools>"


def parse_tool_calls(content):
    calls = []
    for m in TOOL_CALL_RE.finditer(content or ""):
        try:
            obj = json.loads(m.group(1))
            calls.append((obj["name"], obj.get("arguments", {}) or {}))
        except (json.JSONDecodeError, KeyError):
            pass
    return calls


def meter_usage(usage):
    if usage:
        emit_token_event(usage.prompt_tokens, "input", MODEL)
        emit_token_event(usage.completion_tokens, "output", MODEL)
        print(f"[meter] tokens  in={usage.prompt_tokens} out={usage.completion_tokens}")


def run_tool(name, args):
    print(f"[tool] {name}({args})")
    try:
        result = tools.DISPATCH[name](**args)
    except Exception as e:  # noqa: BLE001 - surface tool errors back to Hermes
        result = f"ERROR: {e}"
    emit_tool_event(name)
    print(f"[meter] tool_call {name}")
    return result


def answer(text):
    print("\n=== Answer ===\n" + (THINK_RE.sub("", text or "").strip() or "(no answer)"))


def run_native(question):
    """Hermes endpoints without the tools parameter (Nous): parse <tool_call> tags."""
    messages = [
        {"role": "system", "content": hermes_system()},
        {"role": "user", "content": question},
    ]
    for _ in range(MAX_STEPS):
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, max_tokens=MAX_TOKENS, temperature=TEMPERATURE)
        meter_usage(resp.usage)
        content = resp.choices[0].message.content or ""
        messages.append({"role": "assistant", "content": content})
        calls = parse_tool_calls(content)
        if not calls:
            answer(content)
            return
        for name, args in calls:
            result = run_tool(name, args)
            messages.append({"role": "user",
                             "content": f"<tool_response>\n{json.dumps({'name': name, 'content': result})}\n</tool_response>"})
    answer("Stopped after the step limit.")


def run_api(question):
    """Hermes endpoints with the tools parameter (Ollama): use structured tool_calls."""
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    for step in range(MAX_STEPS):
        kwargs = {"model": MODEL, "messages": messages, "max_tokens": MAX_TOKENS, "temperature": TEMPERATURE}
        if step < MAX_STEPS - 1:  # drop tools on the last step to force a text answer
            kwargs["tools"] = tools.TOOLS
        resp = client.chat.completions.create(**kwargs)
        meter_usage(resp.usage)
        msg = resp.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))
        if not msg.tool_calls:
            if (msg.content or "").strip():
                answer(msg.content)
                return
            messages.append({"role": "user", "content": "Give your final answer now in plain text."})
            continue
        for call in msg.tool_calls:
            args = json.loads(call.function.arguments or "{}")
            result = run_tool(call.function.name, args)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": str(result)})
    answer("Stopped after the step limit.")


def run(question):
    print(f"[hermes] model={MODEL}  endpoint={BASE_URL}  tool_mode={TOOL_MODE}")
    (run_native if TOOL_MODE == "native" else run_api)(question)


if __name__ == "__main__":
    run(" ".join(sys.argv[1:]) or input("Ask Hermes: "))
