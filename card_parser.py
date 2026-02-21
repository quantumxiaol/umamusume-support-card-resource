from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup

DEFAULT_WIKI_ORIGIN = "https://wiki.biligame.com"
CARD_FILE_PATTERN = re.compile(r"Tex_support_card_(\d+)\.png", re.IGNORECASE)
THUMB_IMAGE_PATTERN = re.compile(r"/thumb/([^?#]+?)/(?:\d+px-)?([^/?#]+)$", re.IGNORECASE)


def _build_soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def extract_card_titles_from_list_page(html: str) -> list[str]:
    soup = _build_soup(html)
    main = soup.select_one(".mw-parser-output") or soup

    anchors = main.select("table a[href]") or main.select("a[href]")
    titles: list[str] = []
    seen: set[str] = set()

    for anchor in anchors:
        href = (anchor.get("href") or "").strip()
        parsed = urlparse(href)
        path = parsed.path or href
        if not path.startswith("/umamusume/"):
            continue
        if "#/media/" in href:
            continue
        raw_title = unquote(path.split("/umamusume/", 1)[1]).strip("/")
        if not raw_title:
            continue
        if ":" in raw_title:
            # Skip MediaWiki namespaces, e.g. 文件:
            continue
        if "】" not in raw_title:
            continue
        if raw_title not in seen:
            seen.add(raw_title)
            titles.append(raw_title)
    return titles


def extract_card_id_from_html(html: str) -> str:
    soup = _build_soup(html)
    main = soup.select_one(".mw-parser-output") or soup

    for anchor in main.select("a[href*='Tex_support_card_']"):
        href = unquote(anchor.get("href") or "")
        if "Tex_support_card_frame_" in href:
            continue
        match = CARD_FILE_PATTERN.search(href)
        if match:
            return match.group(1)

    for img in main.select("img"):
        for attr in ("src", "data-src", "srcset", "data-srcset"):
            value = img.get(attr)
            if not value:
                continue
            candidate = unquote(value)
            if "Tex_support_card_frame_" in candidate:
                continue
            match = CARD_FILE_PATTERN.search(candidate)
            if match:
                return match.group(1)

    raise RuntimeError("Support card image id not found.")


def _normalize_media_url(url: str) -> str:
    candidate = (url or "").strip()
    if not candidate:
        return ""
    if candidate.startswith("//"):
        candidate = f"https:{candidate}"
    elif candidate.startswith("/"):
        candidate = f"{DEFAULT_WIKI_ORIGIN}{candidate}"

    candidate = candidate.split("#", 1)[0].split("?", 1)[0]

    match = THUMB_IMAGE_PATTERN.search(candidate)
    if match:
        # Convert thumbnail URL to original file URL.
        prefix = candidate[: match.start()]
        original_path = match.group(1)
        candidate = f"{prefix}/{original_path}"
    return candidate


def extract_original_image_url_from_html(html: str, card_id: str | None = None) -> str | None:
    soup = _build_soup(html)
    main = soup.select_one(".mw-parser-output") or soup

    expected_file_name: str | None = None
    if card_id:
        expected_file_name = f"Tex_support_card_{card_id}.png"

    for img in main.select("img"):
        for attr in ("data-src", "src", "srcset", "data-srcset"):
            raw_value = img.get(attr)
            if not raw_value:
                continue
            urls = [raw_value]
            if attr in {"srcset", "data-srcset"}:
                urls = [item.strip().split(" ")[0] for item in raw_value.split(",") if item.strip()]
            for raw_url in urls:
                candidate = _normalize_media_url(unquote(raw_url))
                if not candidate:
                    continue
                if "Tex_support_card_frame_" in candidate:
                    continue
                if expected_file_name:
                    if expected_file_name in candidate:
                        return candidate
                    continue
                if CARD_FILE_PATTERN.search(candidate):
                    return candidate

    return None


def _cleanup_text(value: str) -> str:
    text = re.sub(r"\[\d+\]", "", value or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_character_name(html: str, page_title: str) -> str:
    soup = _build_soup(html)
    main = soup.select_one(".mw-parser-output") or soup

    candidates: list[tuple[str, str]] = []
    for row in main.select("table tr"):
        cells = row.find_all(["th", "td"])
        if len(cells) < 2:
            continue
        label = _cleanup_text(cells[0].get_text(" ", strip=True))
        value = _cleanup_text(cells[1].get_text(" ", strip=True))
        if label and value:
            candidates.append((label, value))

    priorities = ("中文译名", "角色", "马娘", "日文名", "名字")
    blocked_label_keywords = ("效果", "技能", "条件", "获取", "事件")
    for key in priorities:
        for label, value in candidates:
            if key in label and value:
                if any(word in label for word in blocked_label_keywords):
                    continue
                if len(value) > 40:
                    continue
                return value

    if "】" in page_title:
        return _cleanup_text(page_title.split("】", 1)[1])
    return _cleanup_text(page_title)


def parse_card_detail(html: str, page_title: str) -> tuple[str, str, str | None]:
    character_name = extract_character_name(html, page_title)
    card_id = extract_card_id_from_html(html)
    image_url = extract_original_image_url_from_html(html, card_id=card_id)
    return character_name, card_id, image_url
