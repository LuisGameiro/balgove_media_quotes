"""CLI for brute-force dated sitemap discovery (Reuters HTML date sitemaps today).

Uses the same archive walk as backfill, so the CLI and a real backfill cannot diverge.
It never fetches article bodies and never bypasses the rights gate.

Usage:
    uv run python -m scripts.diagnostics.brute_discover --source-id reuters \
        --url-template 'https://www.reuters.com/sitemap/{ym}/{dd}/{part}/' \
        --from 2026-10-01 --to 2026-11-26
    # add --execute to perform network discovery and write the manifest

Plan mode is the safe default: it only enumerates candidate page URLs locally and makes no
network calls. --execute is required for the network/manifest mode and refuses sources that
have no already-approved brute route in their config.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlparse

from media_quotes.config import get_settings
from media_quotes.ingestion.archive import _BRUTE_MAX_PART, discover_historical_articles
from media_quotes.ingestion.brute import iter_sitemap_urls
from media_quotes.ingestion.fetch import fetch_policy_from
from media_quotes.processing.export import atomic_write_text
from media_quotes.source_configs import load_source_config
from media_quotes.topics import load_topic_pack

_EXIT_GAPS = 2


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", default="reuters")
    parser.add_argument(
        "--url-template",
        default="https://www.reuters.com/sitemap/{ym}/{dd}/{part}/",
        help="python format template with {ym}, {dd} and {part} fields",
    )
    parser.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    parser.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--path-prefix", default="/world/", help="article path prefix; empty keeps all links"
    )
    parser.add_argument("--limit", type=int, default=0, help="0 means no article cap")
    parser.add_argument("--topic", default=settings.active_topic)
    parser.add_argument("--out", type=Path, default=settings.output_dir / "discovery")
    parser.add_argument(
        "--execute", action="store_true", help="perform network discovery and write the manifest"
    )
    args = parser.parse_args(argv)

    if args.end < args.start:
        parser.error("--to must not precede --from")
    if args.limit < 0:
        parser.error("--limit must not be negative")
    if urlparse(args.url_template).scheme != "https":
        parser.error("--url-template must use https")

    manifest_path = (
        args.out
        / f"discovery-{args.source_id}-{args.start.isoformat()}-{args.end.isoformat()}.json"
    )
    if not args.execute:
        urls = list(iter_sitemap_urls(args.url_template, args.start, args.end, _BRUTE_MAX_PART))
        print(
            json.dumps(
                {"candidate_pages": len(urls), "first_urls": [u for _, _, u in urls[:5]]}, indent=2
            )
        )
        return 0

    try:
        config = load_source_config(args.source_id, settings.sources_dir)
    except (FileNotFoundError, ValueError) as exc:
        parser.error(str(exc))
    approved = [
        route
        for route in config.routes
        if route.approved
        and route.route_type == "brute"
        and (not route.topic_id or route.topic_id == args.topic)
    ]
    if not approved:
        parser.error(
            f"source '{args.source_id}' has no approved brute route for topic '{args.topic}'; "
            "approve one in its source config before running --execute"
        )
    matching = [route for route in approved if route.discovery_url == args.url_template]
    if not matching:
        parser.error(
            "--url-template must exactly match an approved brute route's discovery_url; "
            f"approved: {sorted({route.discovery_url for route in approved})}"
        )
    # Reuse the approved route (including its URL) rather than minting an unapproved one.
    route = matching[0].model_copy(
        update={"path_prefixes": [args.path_prefix] if args.path_prefix else []}
    )
    config = config.model_copy(update={"routes": [route]})
    try:
        topic_pack = load_topic_pack(args.topic, settings.topics_dir)
    except (FileNotFoundError, ValueError) as exc:
        parser.error(str(exc))
    days = (args.end - args.start).days + 1
    result = discover_historical_articles(
        config.to_registry_row(),
        config,
        start=args.start,
        end=args.end,
        topic_id=args.topic,
        policy=fetch_policy_from(settings),
        limit=args.limit,
        max_sitemaps=days * _BRUTE_MAX_PART,
        topic_pack=topic_pack,
    )
    manifest = {
        "source_id": args.source_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "template": args.url_template,
        "from": args.start.isoformat(),
        "to": args.end.isoformat(),
        "path_prefix": args.path_prefix,
        "summary": {
            "pages_fetched": result.sitemaps_fetched,
            "articles": len(result.candidates),
            "gaps": len(result.errors),
        },
        "articles": [
            {
                "source_id": item.source_id,
                "url": item.url,
                "title": item.title,
                "sitemap_date": item.published,
                "discovery_url": item.discovery_url,
                "discovered_via": "brute_sitemap",
            }
            for item in result.candidates
        ],
        "gaps": [{"url": "", "detail": error} for error in result.errors],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(manifest["summary"], indent=2, ensure_ascii=False))
    print(f"Manifest: {manifest_path}")
    return _EXIT_GAPS if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
