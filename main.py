from __future__ import annotations

import argparse
import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiofiles
import httpx
from tqdm import tqdm

from biligame_api import (
    DEFAULT_API_ENDPOINT,
    DEFAULT_SITE_BASE_URL,
    RequestThrottle,
    fetch_biligame_html,
    fetch_original_image_url,
)
from card_parser import extract_card_titles_from_list_page, parse_card_detail

DEFAULT_LIST_PAGE = "支援卡一览"
INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|]+')


@dataclass
class CardResult:
    page_title: str
    character_name: str | None
    card_id: str | None
    file_path: Path | None
    status: str
    error: str | None = None


def _safe_filename(value: str) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub("_", value).strip()
    cleaned = cleaned.strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "unknown"


async def _download_file(
    client: httpx.AsyncClient,
    url: str,
    output_path: Path,
    timeout_s: float,
    throttle: RequestThrottle | None = None,
) -> None:
    if throttle:
        await throttle.wait()
    resp = await client.get(url, timeout=timeout_s)
    resp.raise_for_status()
    async with aiofiles.open(output_path, "wb") as f:
        await f.write(resp.content)


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, (httpx.RequestError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status in {403, 408, 425, 429, 500, 502, 503, 504, 567}
    return False


async def _process_card(
    page_title: str,
    *,
    client: httpx.AsyncClient,
    endpoint: str,
    timeout_s: float,
    retries: int,
    throttle: RequestThrottle,
    output_dir: Path,
    overwrite: bool,
    dry_run: bool,
    semaphore: asyncio.Semaphore,
) -> CardResult:
    async with semaphore:
        character_name: str | None = None
        card_id: str | None = None
        last_error: Exception | None = None

        for attempt in range(retries + 1):
            try:
                detail_html = await fetch_biligame_html(
                    client,
                    page_title,
                    endpoint=endpoint,
                    timeout_s=timeout_s,
                    throttle=throttle,
                )
                character_name, card_id, image_url = parse_card_detail(detail_html, page_title)
                filename = f"{_safe_filename(character_name)}_{card_id}.png"
                output_path = output_dir / filename

                if output_path.exists() and not overwrite:
                    return CardResult(
                        page_title=page_title,
                        character_name=character_name,
                        card_id=card_id,
                        file_path=output_path,
                        status="skipped",
                    )

                if not image_url:
                    image_url = await fetch_original_image_url(
                        client,
                        card_id,
                        endpoint=endpoint,
                        timeout_s=timeout_s,
                        throttle=throttle,
                    )

                if not dry_run:
                    await _download_file(
                        client,
                        image_url,
                        output_path,
                        timeout_s,
                        throttle=throttle,
                    )

                return CardResult(
                    page_title=page_title,
                    character_name=character_name,
                    card_id=card_id,
                    file_path=output_path,
                    status="ok" if not dry_run else "dry_run",
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < retries and _is_retryable_error(exc):
                    await asyncio.sleep(0.6 * (2**attempt))
                    continue
                break

        return CardResult(
            page_title=page_title,
            character_name=character_name,
            card_id=card_id,
            file_path=None,
            status="failed",
            error=str(last_error) if last_error else "unknown error",
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download Uma Musume support card images from Biligame wiki."
    )
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_API_ENDPOINT,
        help=f"Biligame MediaWiki API endpoint (default: {DEFAULT_API_ENDPOINT})",
    )
    parser.add_argument(
        "--list-title",
        default=DEFAULT_LIST_PAGE,
        help="List page title or URL (default: 支援卡一览).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("resources"),
        help="Output directory for downloaded images (default: resources).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Concurrent request count (default: 4).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-request timeout in seconds (default: 30).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limit number of cards for testing (0 means no limit).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing files if set.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse cards and resolve filenames, but do not download files.",
    )
    parser.add_argument(
        "--quiet-list",
        action="store_true",
        help="Only print card count without full card title list.",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="Retries for transient network/API failures (default: 2).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Global minimum delay between any HTTP requests in seconds (default: 0).",
    )
    return parser


async def _run(args: argparse.Namespace) -> int:
    output_dir: Path = args.output
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.concurrency < 1:
        raise ValueError("--concurrency must be >= 1")
    if args.retries < 0:
        raise ValueError("--retries must be >= 0")
    if args.delay < 0:
        raise ValueError("--delay must be >= 0")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": f"{DEFAULT_SITE_BASE_URL}/%E6%94%AF%E6%8F%B4%E5%8D%A1%E4%B8%80%E8%A7%88",
    }

    client_kwargs: dict[str, Any] = {
        "follow_redirects": True,
        "headers": headers,
        "trust_env": False,
    }

    async with httpx.AsyncClient(**client_kwargs) as client:
        throttle = RequestThrottle(args.delay)
        try:
            list_html = await fetch_biligame_html(
                client,
                args.list_title,
                endpoint=args.endpoint,
                timeout_s=args.timeout,
                throttle=throttle,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"获取列表页失败: {exc}")
            print("请检查本机网络连通性后重试。")
            return 1
        card_titles = extract_card_titles_from_list_page(list_html)

        if args.limit and args.limit > 0:
            card_titles = card_titles[: args.limit]

        if not card_titles:
            print("未在“支援卡一览”页面提取到支援卡标题。")
            return 1

        print(f"发现支援卡标题 {len(card_titles)} 个。")
        if not args.quiet_list:
            for idx, title in enumerate(card_titles, start=1):
                print(f"{idx:03d}. {title}")

        semaphore = asyncio.Semaphore(args.concurrency)
        tasks = [
            asyncio.create_task(
                _process_card(
                    title,
                    client=client,
                    endpoint=args.endpoint,
                    timeout_s=args.timeout,
                    retries=args.retries,
                    throttle=throttle,
                    output_dir=output_dir,
                    overwrite=args.overwrite,
                    dry_run=args.dry_run,
                    semaphore=semaphore,
                )
            )
            for title in card_titles
        ]

        results: list[CardResult] = []
        ok_count = 0
        skip_count = 0
        fail_count = 0

        try:
            with tqdm(total=len(tasks), desc="下载支援卡", unit="张") as pbar:
                for fut in asyncio.as_completed(tasks):
                    result = await fut
                    results.append(result)
                    if result.status in {"ok", "dry_run"}:
                        ok_count += 1
                    elif result.status == "skipped":
                        skip_count += 1
                    else:
                        fail_count += 1
                    pbar.update(1)
                    pbar.set_postfix(ok=ok_count, skipped=skip_count, failed=fail_count)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

        print(
            f"完成: 成功 {ok_count}，跳过 {skip_count}，失败 {fail_count}，输出目录: {output_dir}"
        )

        failed = [item for item in results if item.status == "failed"]
        if failed:
            print("失败条目示例（最多 20 条）:")
            for item in failed[:20]:
                print(f"- {item.page_title}: {item.error}")
            return 2
        return 0


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    try:
        exit_code = asyncio.run(_run(args))
    except KeyboardInterrupt:
        print("\n用户中断下载，已停止。")
        raise SystemExit(130)
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
