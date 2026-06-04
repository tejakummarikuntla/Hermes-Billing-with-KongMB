# Hermes Paid Agent

A small research agent powered by **Hermes** (Nous Research) that bills every **token** and every **tool call** to **Kong Konnect Metering & Billing**. No gateway in the path: the agent posts usage events straight to the Metering & Billing API.

The idea: an agent does two billable things. It **thinks** (tokens) and it **acts** (tool calls). This project meters both as separate dimensions and turns them into one invoice.

```plaintext
  you ask a question
        |
        v
  agent.py  ---- OpenAI-compatible call ---->  Hermes
        |        response + usage              (Ollama local, or Nous hosted)
        |
        |-- after each model call: usage.prompt_tokens / completion_tokens
        |       -> hermes.tokens events (type = input | output)
        |-- on each tool run: -> hermes.tool_call event (tool = name)
        v
  POST CloudEvents (Bearer kpat_...)
        |
        v
  Kong Konnect Metering & Billing
    meter: hermes_tokens (sum)        meter: hermes_tool_calls (count)
       -> features (with filters) -> plan (rate cards) -> subscription -> invoice
```

## What you need

- Python 3.10+
- A **Hermes** endpoint:
  - **Local (free):** Ollama running Hermes 3, or
  - **Hosted:** Nous Research Hermes 4 (needs purchased credits)
- A **Kong Konnect** Personal Access Token with Metering & Billing access.

### Run Hermes locally with Ollama (free)

```bash
brew install --cask ollama   # the cask bundles the inference runner; the CLI-only formula does not
ollama serve &               # start the local server
ollama pull hermes3          # ~4.7GB, one time
```

This serves Hermes on `http://localhost:11434/v1` and is the default in `.env.example`.

### Or use hosted Hermes 4 (Nous Research)

Get a key at [portal.nousresearch.com](https://portal.nousresearch.com), then in `.env` set the Nous block and `TOOL_MODE=native`. Note: Hermes 4 is a paid model and needs purchased credits (the one-time grant only covers free models).

### Get a Kong Konnect PAT

Sign in to [Kong Konnect](https://konnect.konghq.com), open your account menu, go to **Personal Access Tokens**, generate one, and copy it (starts with `kpat_`).

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in KONG_PAT (Hermes/Ollama defaults are ready)
```

## Run

```bash
python kong_setup.py      # one time: meters, features, plan, customer, subscription
python agent.py "Who founded Kong Inc. and what does the company build?"
```

`kong_setup.py` is idempotent, so it is safe to re-run. After the agent runs, open the customer in Konnect (Metering & Billing) and look at the upcoming invoice. You will see priced lines for input tokens, output tokens, and each tool.

## How billing works

- `metering.py` posts two kinds of CloudEvent to `…/v3/openmeter/events`:
  - `hermes.tokens` with `{tokens, type, model}` (one for input, one for output, per model call)
  - `hermes.tool_call` with `{tool}` (one per tool execution)
- `kong_setup.py` creates two meters, then a **feature per billable dimension with a meter filter** (input vs output tokens, and one per tool), a plan with a usage-based rate card for each feature, a customer keyed to `SUBJECT`, and a subscription.

## How Hermes calls tools

Set with `TOOL_MODE` (auto-selected from the endpoint):

| Mode | When | How |
| --- | --- | --- |
| `api` | Ollama-served Hermes | server exposes the OpenAI `tools` parameter, returns structured `tool_calls` |
| `native` | Nous Research API | endpoint has no `tools` parameter, so Hermes emits `<tool_call>` tags that the agent parses |

## Notes from building this

- **The Nous API does not expose the `tools` parameter for Hermes.** Hermes calls functions with native `<tool_call>` tags, which is why `native` mode exists.
- **Hermes 4 on Nous needs purchased credits.** A one-time grant only works on free models.
- **Homebrew's `ollama` formula is CLI-only** and cannot run inference (missing runner). Use `brew install --cask ollama`.
- **Feature filters are silent.** Only `{"meter": {"id": ..., "filters": {"dim": {"eq": "value"}}}}` actually links and filters; other shapes return success but aggregate the whole meter. `kong_setup.py` reads each feature back and asserts the filter stuck.
- **Rate card key must equal the feature key**, or the plan API rejects it.
- **Plans are created as a draft** and must be published before a subscription can attach.
- **Customers are not auto-created** from events. Create a customer whose `usage_attribution.subject_keys` contains the subject.
- **Events before the subscription start do not invoice.** Subscribe first, then run the agent.

## Files

```plaintext
agent.py        the agent loop (model call + tool dispatch + metering)
tools.py        web_search, fetch_url, make_report (keyless)
metering.py     emit token and tool-call CloudEvents to Kong
kong_setup.py   create meters, features, plan, customer, subscription
```
