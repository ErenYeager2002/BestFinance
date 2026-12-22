# -*- coding: utf-8 -*-
# flake8: noqa: E501
# pylint: disable=line-too-long
"""Web search and fetch tools.

web_search delegates to a pluggable search provider (Tavily by
default, AnySearch when the per-agent Console config selects it).
web_fetch uses direct HTTP GET + html2text.
"""

import asyncio
import logging
import re
import ssl

from urllib.parse import urlparse

import html2text
import httpx

from agentscope.message import TextBlock
from agentscope.tool import ToolChunk
from agentscope.message import ToolResultState

from ...runtime.tool_registry import tool_descriptor
from .websearch import format_search_results, get_search_provider

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 30

_SEARCH_FALLBACK_HINT = (
    "Stop and report this provider error. Check its configuration or availability. "
    "Do not retry via curl or another tool to bypass the failure."
)

_FETCH_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
}


def _new_html2text() -> html2text.HTML2Text:
    """Create a configured HTML2Text converter."""
    h = html2text.HTML2Text()
    h.ignore_links = False
    h.ignore_images = True
    h.body_width = 0
    return h


def _is_ssl_error(exc: BaseException) -> bool:
    """Check if exc (or its cause chain) is SSL-related."""
    cur: BaseException | None = exc
    while cur is not None:
        if isinstance(cur, ssl.SSLError):
            return True
        if "SSL" in type(cur).__name__:
            return True
        cur = cur.__cause__
    return False


async def _fetch_html(url: str) -> str:
    """Perform one read-only request; retries are owned by web_fetch."""
    async with httpx.AsyncClient(
        timeout=_DEFAULT_TIMEOUT,
        follow_redirects=True,
    ) as client:
        resp = await client.get(url, headers=_FETCH_HEADERS)
    resp.raise_for_status()
    ct = (resp.headers.get("content-type") or "").lower()
    if ct and not any(
        ct.startswith(t)
        for t in ("text/", "application/xhtml", "application/xml")
    ):
        raise ValueError(
            f"Unsupported Content-Type: {ct}",
        )
    return resp.text


def _extract_title(html_content: str) -> str:
    """Best-effort <title> extraction as fallback."""
    m = re.search(
        r"<title[^>]*>(.*?)</title>",
        html_content,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return ""
    raw = m.group(1)
    title = re.sub(r"\s+", " ", raw).strip()
    return title[:200]


def _html_to_text(html_content: str) -> str:
    """Convert HTML to readable markdown via html2text.

    Always prepends the <title> as a heading when present.
    """
    title = _extract_title(html_content)
    h = _new_html2text()
    body = h.handle(html_content).strip()
    if title and body:
        return f"# {title}\n\n{body}"
    if title:
        return f"# {title}"
    return body


@tool_descriptor(
    async_execution=True,
    tool_type="network",
    target_param="search_term",
    policy_name="WebSearch",
    default_policy="allow",
    policy_reason="Allow web search",
    ui_description="Search the web for real-time information",
    ui_icon="🔎",
)
async def web_search(search_term: str) -> ToolChunk:
    """Search the web for real-time information about any topic. Returns summarized information from search results and relevant URLs.

    Use this tool when you need up-to-date information that might not be available or correct in your training data, or when you need to verify current facts.
    This includes queries about:
    - Libraries, frameworks, and tools whose APIs, best practices, or usage instructions are frequently updated.
    - Current events or technology news.
    - Informational queries similar to what you might search on the web.

    On provider errors, stop and report the failure. Do not bypass authentication failures using another tool.

    Args:
        search_term: The search term to look up on the web. Be specific and include relevant keywords for better results. For technical queries, include version numbers or dates if relevant.

    Returns:
        `ToolChunk`: Search results with titles, URLs, and content snippets.
    """
    query = (search_term or "").strip()
    if not query:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    type="text",
                    text="Error: search_term is empty.",
                ),
            ],
        )

    provider_calls = 0
    try:
        provider = get_search_provider()
        provider_calls += 1
        results = await provider.search(
            query,
            max_results=5,
        )
        text = format_search_results(results)
        if not text:
            text = "No content searched."
        return ToolChunk(
            is_last=True,
            state=ToolResultState.SUCCESS,
            content=[TextBlock(type="text", text=text)],
        )
    except Exception as exc:
        category = (
            "authentication_or_permission"
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403)
            else "search_provider_error"
        )
        logger.warning("web_search stopped: category=%s", category)
        text = f"web_search failed: category={category}. {_SEARCH_FALLBACK_HINT}"

    return ToolChunk(
        is_last=True,
        state=ToolResultState.ERROR,
        metadata={"outcome": "execution_failed", "error_category": category,
                  "provider_calls": provider_calls, "automatic_retry_allowed": False},
        content=[TextBlock(type="text", text=text)],
    )


@tool_descriptor(
    async_execution=True,
    tool_type="network",
    target_param="url",
    policy_name="WebFetch",
    default_policy="allow",
    policy_reason="Allow web fetch",
    ui_description="Fetch and read content from a URL",
    ui_icon="📥",
)
async def web_fetch(url: str) -> ToolChunk:
    """Fetch content from a specified URL and return its contents in a readable format. Use this tool when you need to retrieve and analyze webpage content.

    - The URL must be a fully-formed, valid URL.
    - This tool is read-only and will not work for requests intended to have side effects.
    - Authentication is not supported, and an error will be returned if the URL requires authentication.
    - This tool does not support fetching binary content, e.g. media or PDFs.
    - For static assets and non-webpage URLs, use execute_shell_command with curl instead.

    Temporary read-only failures are retried at most twice. Authentication failures stop immediately.
    Do not bypass exhausted retries or authentication errors using another tool.

    Args:
        url: The URL to fetch. The content will be converted to a readable text format.

    Returns:
        `ToolChunk`: The extracted text content of the page.
    """
    target = (url or "").strip()
    if not target:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    type="text",
                    text="Error: url is empty.",
                ),
            ],
        )

    parsed = urlparse(target)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    type="text",
                    text=f"Error: Invalid URL format: {target}. URL must start with http:// or https:// and include a hostname.",
                ),
            ],
        )

    max_attempts = 3
    category = "execution_error"
    for attempt in range(1, max_attempts + 1):
        try:
            raw_html = await _fetch_html(target)
            text = _html_to_text(raw_html) or "No content extracted from the page."
            return ToolChunk(
                is_last=True,
                state=ToolResultState.SUCCESS,
                metadata={"outcome": "completed", "attempts": attempt},
                content=[TextBlock(type="text", text=text)],
            )
        except Exception as exc:
            retryable = False
            if _is_ssl_error(exc):
                category = "certificate_error"
            elif isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                if status in (401, 403):
                    category = "authentication_or_permission"
                elif status in (408, 429, 502, 503, 504):
                    category = "temporary_service_failure"
                    retryable = True
                else:
                    category = "http_error"
            elif isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)):
                category = "temporary_network_failure"
                retryable = True
            elif isinstance(exc, ValueError):
                category = "unsupported_input_or_content"
            else:
                category = "execution_error"
            if retryable and attempt < max_attempts:
                await asyncio.sleep(0.25 * attempt)
                continue
            logger.warning("web_fetch stopped: category=%s attempts=%s", category, attempt)
            break

    instruction = (
        "Authentication or permission is required. Stop requests to this connection; "
        "check its authorized configuration. Do not retry via curl or another tool."
        if category == "authentication_or_permission"
        else "No automatic attempts remain. Report the failure; do not bypass it with another tool."
    )
    return ToolChunk(
        is_last=True,
        state=ToolResultState.ERROR,
        metadata={
            "outcome": "execution_failed", "error_category": category,
            "attempts": attempt, "max_attempts": max_attempts,
            "automatic_retry_allowed": False,
        },
        content=[TextBlock(
            type="text",
            text=f"web_fetch failed: category={category}; attempts={attempt}/{max_attempts}. {instruction}",
        )],
    )
