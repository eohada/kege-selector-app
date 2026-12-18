#!/usr/bin/env python3
"""
Phase 2 (Math Topup): Collect analog problem IDs from math-ege.sdamgia.ru category pages
for the 7 thin Profile Math numbers (2, 6, 7, 8, 11, 12, 15), fetch individual
/problem?id=<id> pages, dedup BEFORE media prefetch, and ingest via scripts/import_pipeline/.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from bs4 import BeautifulSoup, Tag

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from import_pipeline.cleaner import compute_content_fingerprint, sanitize_html
from import_pipeline.dedup import load_existing_keys
from import_pipeline.importer import IncomingTask, run_import
from import_pipeline.math_norm import normalize_tex_delimiters
from import_pipeline.media import download_image
from import_pipeline.scrape_sdamgia_math import parse_catalog_categories, parse_page_tasks

BASE_URL = 'https://math-ege.sdamgia.ru'
SOURCE_NAME = 'РЕШУ ЕГЭ — Профильная математика'
CACHE_DIR = Path('/tmp/boostudy_scrape_cache/sdamgia_analogs')
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36',
    'Accept-Language': 'ru-RU,ru;q=0.9',
}

# Deficit targets (how many NEW tasks we want per number)
DEFAULT_NEEDS = {
    2: 10,    # already 143 -> 153+
    6: 120,   # 46 -> 166+
    7: 115,   # 55 -> 170+
    8: 75,    # 95 -> 170+
    11: 115,  # 28 -> 143+
    12: 90,   # 78 -> 168+
    15: 85,   # 69 -> 154+
}


def fetch_url(url: str, cache_name: str, *, delay: float = 0.08) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = CACHE_DIR / cache_name
    if p.exists() and p.stat().st_size > 200:
        return p.read_text(encoding='utf-8', errors='replace')
    if delay:
        time.sleep(delay)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read().decode('utf-8', errors='replace')
            if len(data) > 200:
                p.write_text(data, encoding='utf-8')
                return data
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return ''


def collect_analog_ids_for_cat(cid: str) -> list[str]:
    """Fetch non-print category page (which includes 'Аналоги к заданию' blocks) and extract problem IDs."""
    html = fetch_url(f'{BASE_URL}/test?filter=all&category_id={cid}&page=1', f'cat_analog_{cid}.html', delay=0.1)
    if not html:
        return []
    # Extract all /problem?id=XXXX links inside likes_*_short / analog paragraphs
    found = re.findall(r'/problem\?id=(\d+)', html)
    # Also expand any id="likes_XXXX_all" if present in HTML (hidden spans)
    # Preserve order, unique
    return list(dict.fromkeys(found))


def fetch_single_problem(prob_id: str, task_number: int) -> IncomingTask | None:
    html = fetch_url(f'{BASE_URL}/problem?id={prob_id}', f'prob_{prob_id}.html', delay=0.04)
    if not html:
        return None
    tasks = parse_page_tasks(html, task_number)
    for t in tasks:
        if t.site_task_id == f'sdamgia:{prob_id}':
            # Verify answer/solution requirements
            if task_number <= 12 and not t.answer.strip():
                return None
            if task_number >= 13 and not t.answer.strip() and not t.solution_text.strip():
                return None
            return t
    return None


def prefetch_images(tasks: list[IncomingTask], workers: int = 12) -> dict[str, str | None]:
    urls: set[str] = set()
    img_re = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.I)
    for t in tasks:
        for chunk in (t.content_html, t.solution_text):
            if not chunk or '<img' not in chunk.lower():
                continue
            for m in img_re.finditer(chunk):
                u = urllib.parse.urljoin(BASE_URL, m.group(1).strip())
                if u.startswith(('http://', 'https://')):
                    urls.add(u)
    print(f'Prefetching {len(urls)} unique images...')
    cache: dict[str, str | None] = {}
    if not urls:
        return cache
    done = 0
    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fmap = {ex.submit(download_image, u, source_prefix='sdamgia', referer=BASE_URL): u for u in urls}
        for fut in as_completed(fmap):
            u = fmap[fut]
            try:
                res = fut.result()
            except Exception:
                res = None
            cache[u] = res
            done += 1
            if res:
                ok += 1
            if done % 500 == 0 or done == len(urls):
                print(f'  images: {done}/{len(urls)} (ok={ok}, failed={done - ok})')
    return cache


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    if not args.apply and not args.dry_run:
        parser.error('Specify --dry-run or --apply')

    cats = parse_catalog_categories()
    existing = load_existing_keys(3)
    all_new: list[IncomingTask] = []

    for num, need in DEFAULT_NEEDS.items():
        cids = cats.get(num, [])
        # Collect candidate analog IDs across all subcategories round-robin
        pool_lists = [collect_analog_ids_for_cat(cid) for cid in cids]
        candidate_ids: list[str] = []
        seen_c = set()
        max_len = max((len(lst) for lst in pool_lists), default=0)
        for i in range(max_len):
            for lst in pool_lists:
                if i < len(lst):
                    pid = lst[i]
                    if pid in seen_c:
                        continue
                    seen_c.add(pid)
                    sk = f'sdamgia.math_profile/{pid}'
                    if sk in existing['source_keys'] or (num, f'sdamgia:{pid}') in existing['site_pairs']:
                        continue
                    candidate_ids.append(pid)

        print(f'  #{num:2d}: analog candidates={len(candidate_ids):4d} | need={need}')
        if not candidate_ids:
            continue

        # Fetch candidates in batches until we collect `need` valid unique tasks
        collected_num: list[IncomingTask] = []
        fetch_cap = min(len(candidate_ids), need * 2 + 20)
        batch_ids = candidate_ids[:fetch_cap]
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            fmap = {ex.submit(fetch_single_problem, pid, num): pid for pid in batch_ids}
            for fut in as_completed(fmap):
                if len(collected_num) >= need:
                    continue
                try:
                    t = fut.result()
                except Exception:
                    continue
                if not t:
                    continue
                clean_p = normalize_tex_delimiters(sanitize_html(t.content_html))
                fp = compute_content_fingerprint(clean_p)
                if fp and (num, fp, '') in existing['fp_tuples']:
                    continue
                existing['source_keys'].add(t.source_key)
                existing['site_pairs'].add((num, t.site_task_id))
                if fp:
                    existing['fp_tuples'].add((num, fp, ''))
                collected_num.append(t)

        print(f'  #{num:2d}: fetched {len(collected_num)} valid NEW tasks.')
        all_new.extend(collected_num)

    print(f'Total NEW analog tasks: {len(all_new)}')
    if not all_new:
        return 0

    # Recompute solution too? Already parsed inside parse_page_tasks!
    # Also fetch slightly more cached candidates safely
    cache = {} if args.dry_run else prefetch_images(all_new)
    run_import(
        all_new,
        course_id=3,
        valid_numbers=set(range(1, 20)),
        part1_numbers=set(range(1, 13)),
        dry_run=args.dry_run,
        download_media=not args.dry_run,
        chunk_size=150,
        url_cache=cache,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
