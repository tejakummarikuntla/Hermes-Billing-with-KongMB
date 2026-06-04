"""Keyless tools for the research agent.

web_search uses Wikipedia's open API so the demo runs with no extra keys.
Swap it for Tavily or Brave in production (the agent and billing don't change).
"""
import os
import json
import datetime

import httpx
from bs4 import BeautifulSoup

REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")
UA = {"User-Agent": "hermes-paid-agent/0.1 (https://github.com/)"}


def web_search(query: str) -> str:
    """Search for information on a topic. Returns titles, URLs, and snippets."""
    r = httpx.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "list": "search", "srsearch": query,
                "format": "json", "srlimit": 5},
        headers=UA, timeout=20.0,
    )
    r.raise_for_status()
    hits = r.json().get("query", {}).get("search", [])
    results = [{
        "title": h["title"],
        "url": "https://en.wikipedia.org/wiki/" + h["title"].replace(" ", "_"),
        "snippet": BeautifulSoup(h.get("snippet", ""), "html.parser").get_text(),
    } for h in hits]
    return json.dumps(results)


def fetch_url(url: str) -> str:
    """Fetch a web page and return its readable text (truncated)."""
    r = httpx.get(url, headers=UA, timeout=20.0, follow_redirects=True)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    return " ".join(soup.get_text(" ").split())[:4000]


def make_report(title: str, findings: str) -> str:
    """Write a final research report (markdown). This is the 'premium' tool."""
    os.makedirs(REPORTS_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in title.lower())[:40]
    path = os.path.join(REPORTS_DIR, f"{stamp}-{slug}.md")
    with open(path, "w") as f:
        f.write(f"# {title}\n\n{findings}\n")
    return f"Report written to {path}"


TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search for information on a topic. Returns titles, URLs, and snippets.",
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string"}},
                       "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "Fetch the readable text of a web page by URL.",
        "parameters": {"type": "object",
                       "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "make_report",
        "description": "Write the final research report with a title and findings (markdown). Call once when done.",
        "parameters": {"type": "object",
                       "properties": {"title": {"type": "string"},
                                      "findings": {"type": "string"}},
                       "required": ["title", "findings"]}}},
]

DISPATCH = {"web_search": web_search, "fetch_url": fetch_url, "make_report": make_report}
