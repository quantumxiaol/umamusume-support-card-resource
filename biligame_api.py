from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

import httpx

DEFAULT_API_ENDPOINT = "https://wiki.biligame.com/umamusume/api.php"
DEFAULT_SITE_BASE_URL = "https://wiki.biligame.com/umamusume"
DEFAULT_RETRYABLE_STATUS_CODES = {403, 408, 425, 429, 500, 502, 503, 504, 567}


class RequestThrottle:
    """Global min-interval throttle shared by all outbound requests."""

    def __init__(self, delay_s: float) -> None:
        self.delay_s = max(0.0, float(delay_s))
        self._lock = asyncio.Lock()
        self._next_allowed_at = 0.0

    async def wait(self) -> None:
        if self.delay_s <= 0:
            return
        loop = asyncio.get_running_loop()
        async with self._lock:
            now = loop.time()
            if now < self._next_allowed_at:
                await asyncio.sleep(self._next_allowed_at - now)
                now = loop.time()
            self._next_allowed_at = now + self.delay_s


def normalize_title(value: str) -> str:
    if not value:
        return ""
    value = value.strip()
    if value.startswith("http://") or value.startswith("https://"):
        parsed = urlparse(value)
        if parsed.path.endswith("/index.php"):
            params = parse_qs(parsed.query)
            return params.get("title", [""])[0].strip()
        return unquote(parsed.path.strip("/").split("/")[-1]).strip()
    return value


def build_api_url(endpoint: str, params: dict[str, str]) -> str:
    query = urlencode(params, quote_via=quote)
    return f"{endpoint}?{query}"


def build_page_url(title_or_url: str, site_base_url: str = DEFAULT_SITE_BASE_URL) -> str:
    title = normalize_title(title_or_url)
    if not title:
        raise ValueError("Missing biligame page title.")
    quoted_title = quote(title, safe="")
    return f"{site_base_url.rstrip('/')}/{quoted_title}"


def extract_parse_html(payload: dict[str, Any]) -> str:
    parse = payload.get("parse") or {}
    text = parse.get("text")
    if isinstance(text, dict):
        return str(text.get("*") or "")
    if isinstance(text, str):
        return text
    return ""


def extract_page(payload: dict[str, Any]) -> dict[str, Any]:
    query = payload.get("query", {})
    pages = query.get("pages")
    if isinstance(pages, list):
        return pages[0] if pages else {}
    if isinstance(pages, dict):
        return next(iter(pages.values()), {})
    return {}


async def request_json(
    client: httpx.AsyncClient,
    endpoint: str,
    params: dict[str, str],
    timeout_s: float,
    throttle: RequestThrottle | None = None,
) -> dict[str, Any]:
    url = build_api_url(endpoint, params)
    if throttle:
        await throttle.wait()
    resp = await client.get(url, timeout=timeout_s)
    resp.raise_for_status()
    return resp.json()


async def fetch_biligame_page_html(
    client: httpx.AsyncClient,
    title_or_url: str,
    *,
    site_base_url: str = DEFAULT_SITE_BASE_URL,
    timeout_s: float = 30.0,
    throttle: RequestThrottle | None = None,
) -> str:
    page_url = build_page_url(title_or_url, site_base_url=site_base_url)
    if throttle:
        await throttle.wait()
    resp = await client.get(page_url, timeout=timeout_s)
    resp.raise_for_status()
    html = resp.text
    if not html:
        raise RuntimeError(f"Biligame page returned empty HTML for {title_or_url!r}.")
    return html


async def fetch_biligame_html(
    client: httpx.AsyncClient,
    title_or_url: str,
    *,
    endpoint: str = DEFAULT_API_ENDPOINT,
    site_base_url: str = DEFAULT_SITE_BASE_URL,
    timeout_s: float = 30.0,
    fallback_to_page: bool = True,
    throttle: RequestThrottle | None = None,
) -> str:
    title = normalize_title(title_or_url)
    if not title:
        raise ValueError("Missing biligame page title.")
    params = {
        "action": "parse",
        "prop": "text",
        "format": "json",
        "formatversion": "2",
        "page": title,
    }
    try:
        payload = await request_json(
            client,
            endpoint,
            params,
            timeout_s,
            throttle=throttle,
        )
        html = extract_parse_html(payload)
        if html:
            return html
        raise RuntimeError(f"Biligame parse API returned empty HTML for {title!r}.")
    except Exception as exc:  # noqa: BLE001
        if not fallback_to_page:
            raise
        if isinstance(exc, httpx.HTTPStatusError):
            if exc.response.status_code not in DEFAULT_RETRYABLE_STATUS_CODES:
                raise
        return await fetch_biligame_page_html(
            client,
            title,
            site_base_url=site_base_url,
            timeout_s=timeout_s,
            throttle=throttle,
        )


async def fetch_original_image_url(
    client: httpx.AsyncClient,
    card_id: str,
    *,
    endpoint: str = DEFAULT_API_ENDPOINT,
    timeout_s: float = 30.0,
    throttle: RequestThrottle | None = None,
) -> str:
    file_title = f"文件:Tex_support_card_{card_id}.png"
    params = {
        "action": "query",
        "prop": "imageinfo",
        "iiprop": "url",
        "format": "json",
        "formatversion": "2",
        "titles": file_title,
    }
    payload = await request_json(
        client,
        endpoint,
        params,
        timeout_s,
        throttle=throttle,
    )
    page = extract_page(payload)
    imageinfo = page.get("imageinfo") or []
    if imageinfo and isinstance(imageinfo[0], dict):
        url = imageinfo[0].get("url")
        if url:
            return str(url)
    raise RuntimeError(f"Image URL not found for {file_title}.")
