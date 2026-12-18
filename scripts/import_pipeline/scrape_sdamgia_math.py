#!/usr/bin/env python3
"""
Step 3: Scrape Profile Math (course_id = 3, EGE 1..19) from math-ege.sdamgia.ru
and ingest through the clean scripts/import_pipeline gateway.

- Caches raw HTML pages in /tmp/boostudy_scrape_cache/sdamgia_pages/
- Strips soft hyphens (\u00ad)
- Extracts condition (.pbody), answer (.answer), and solution (id="sol<prob_id>")
- Localizes all SVG formula images & geometry drawings into static/task_media/
- Targets balanced coverage: ~300 new/num for #1..12, ~180 new/num for #13..19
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

CACHE_DIR = Path('/tmp/boostudy_scrape_cache/sdamgia_pages')
CATALOG_CACHE = Path('/tmp/boostudy_scrape_cache/sdamgia_catalog.html')
BASE_URL = 'https://math-ege.sdamgia.ru'
SOURCE_NAME = 'РЕШУ ЕГЭ — Профильная математика'
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
    'Accept-Language': 'ru-RU,ru;q=0.9,en;q=0.5',
}

_NUM_RE = re.compile(r'№\s*(\d+)')
_CAT_ID_RE = re.compile(r'category_id=(\d+)')
_TOP_NUM_RE = re.compile(r'^(?:Т\s*)?(\d+)\s*\.')


def fetch_cached(url: str, cache_name: str, *, delay: float = 0.15) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / cache_name
    if path.exists() and path.stat().st_size > 200:
        return path.read_text(encoding='utf-8', errors='replace')
    time.sleep(delay)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = resp.read().decode('utf-8', errors='replace')
            if data and len(data) > 200:
                path.write_text(data, encoding='utf-8')
                return data
        except Exception as exc:
            if attempt == 2:
                print(f'  WARN fetch failed {url}: {exc}')
                return ''
            time.sleep(1.0 * (attempt + 1))
    return ''


def parse_catalog_categories() -> dict[int, list[str]]:
    """Return {task_number (1..19): [category_id, ...]} from prob_catalog, excluding legacy D1/D2/..."""
    if not CATALOG_CACHE.exists():
        CATALOG_CACHE.parent.mkdir(parents=True, exist_ok=True)
        html = fetch_cached(f'{BASE_URL}/prob_catalog', '../sdamgia_catalog.html', delay=0.0)
    else:
        html = CATALOG_CACHE.read_text(encoding='utf-8', errors='replace')

    soup = BeautifulSoup(html, 'html.parser')
    result: dict[int, list[str]] = {}
    for block in soup.select('.cat_category'):
        if 'cat_children' in (block.get('class') or []):
            continue
        name_el = block.select_one('.cat_name')
        if not name_el:
            continue
        title = name_el.get_text(' ', strip=True).replace('\u00ad', '')
        # Stop at legacy sections ("Задания Д1...")
        if 'Д1' in title or title.startswith('Задания Д'):
            break
        m = _TOP_NUM_RE.match(title)
        if not m:
            continue
        num = int(m.group(1))
        if not (1 <= num <= 19):
            continue
        if num in result:
            continue
        cat_ids: list[str] = []
        for a in block.select('a[href*="category_id="]'):
            cm = _CAT_ID_RE.search(a.get('href', ''))
            if cm and cm.group(1) not in cat_ids:
                cat_ids.append(cm.group(1))
        if cat_ids:
            result[num] = cat_ids
    return result


def parse_page_tasks(html: str, task_number: int) -> list[IncomingTask]:
    soup = BeautifulSoup(html.replace('\u00ad', ''), 'html.parser')
    out: list[IncomingTask] = []

    for pdiv in soup.select('.prob_maindiv'):
        nums_el = pdiv.select_one('.prob_nums')
        if not nums_el:
            continue
        nm = _NUM_RE.search(nums_el.get_text(' ', strip=True))
        if not nm:
            continue
        prob_id = nm.group(1)

        body_el = pdiv.select_one('.pbody')
        if not body_el:
            continue

        # Remove trailing empty/garbage tags inside body
        for bad in body_el.select('.nocopy, .briefcase, script, style'):
            bad.decompose()
        body_html = body_el.decode_contents().strip()
        if not body_html:
            continue

        # Extract answer
        ans_text = ''
        ans_el = pdiv.select_one('.answer')
        if ans_el:
            ans_text = ans_el.get_text(' ', strip=True)
            ans_text = re.sub(r'^Ответ\s*:\s*', '', ans_text, flags=re.I).strip()

        # Extract solution by id="sol<prob_id>" (handles duplicate class attr on sdamgia)
        sol_html = ''
        sol_el = pdiv.find(id=f'sol{prob_id}') or soup.find(id=f'sol{prob_id}')
        if isinstance(sol_el, Tag):
            for bad in sol_el.select('.nocopy, script, style'):
                bad.decompose()
            sol_html = sol_el.decode_contents().strip()
            # Strip leading "Решение." header inside solution
            sol_html = re.sub(r'^\s*<p[^>]*>\s*</p>\s*', '', sol_html, flags=re.I)

        out.append(IncomingTask(
            course_id=3,
            task_number=task_number,
            site_task_id=f'sdamgia:{prob_id}',
            source_key=f'sdamgia.math_profile/{prob_id}',
            source_name=SOURCE_NAME,
            source_url=f'{BASE_URL}/problem?id={prob_id}',
            content_html=body_html,
            answer=ans_text,
            solution_text=sol_html,
            solution_source='sdamgia',
            bank_origin='scraped',
            source_prefix='sdamgia',
            base_url=BASE_URL,
            prototype_status='real',
        ))
    return out


def prefetch_images(tasks: list[IncomingTask], workers: int = 12) -> dict[str, str | None]:
    """Download all unique external image URLs in parallel before running importer."""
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

    print(f'Prefetching {len(urls)} unique images with {workers} workers...')
    cache: dict[str, str | None] = {}
    if not urls:
        return cache

    done = 0
    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(download_image, u, source_prefix='sdamgia', referer=BASE_URL): u for u in urls}
        for fut in as_completed(fut_map):
            u = fut_map[fut]
            try:
                res = fut.result()
            except Exception:
                res = None
            cache[u] = res
            done += 1
            if res:
                ok += 1
            if done % 1000 == 0 or done == len(urls):
                print(f'  images: {done}/{len(urls)} (ok={ok}, failed={done - ok})')
    return cache


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--target-p1', type=int, default=260, help='Target new tasks per #1..12')
    parser.add_argument('--target-p2', type=int, default=160, help='Target new tasks per #13..19')
    parser.add_argument('--max-pages', type=int, default=4, help='Max pages per sub-category')
    parser.add_argument('--no-download', action='store_true', help='Skip image downloads during dry-run')
    parser.add_argument('--nums', type=str, default='1-19', help='Task numbers range, e.g. 1-19 or 1-12')
    args = parser.parse_args()

    if not args.dry_run and not args.apply:
        parser.error('Specify --dry-run or --apply')

    if '-' in args.nums:
        lo, hi = map(int, args.nums.split('-', 1))
        wanted_nums = set(range(lo, hi + 1))
    else:
        wanted_nums = {int(x) for x in args.nums.split(',') if x.strip()}

    cats = parse_catalog_categories()
    print(f'Parsed catalog categories for {len(cats)} task numbers: {sorted(cats.keys())}')

    existing = load_existing_keys(3)
    print(f'Loaded existing dedup keys: source_keys={len(existing["source_keys"])}, site_pairs={len(existing["site_pairs"])}, fp_tuples={len(existing["fp_tuples"])}')

    collected: list[IncomingTask] = []
    seen_ids: set[str] = set()
    per_num_counts: dict[int, int] = {}
    skipped_existing = 0

    for num in sorted(wanted_nums):
        cat_ids = cats.get(num, [])
        target = args.target_p1 if num <= 12 else args.target_p2
        num_tasks: list[IncomingTask] = []

        # Pass through subcategories round-robin (page 1 first across all subthemes for max variety!)
        for page in range(1, args.max_pages + 1):
            if len(num_tasks) >= target:
                break
            page_fetched = 0
            for cid in cat_ids:
                if len(num_tasks) >= target:
                    break
                url = f'{BASE_URL}/test?filter=all&category_id={cid}&print=true&sol=true&ans=true&page={page}'
                html = fetch_cached(url, f'cat_{cid}_p{page}.html', delay=0.12)
                if not html:
                    continue
                parsed = parse_page_tasks(html, num)
                page_fetched += len(parsed)
                for t in parsed:
                    if t.site_task_id in seen_ids:
                        continue
                    # Part 1 requires non-empty short answer
                    if num <= 12 and not t.answer.strip():
                        continue
                    # Part 2 requires answer or solution
                    if num >= 13 and not t.answer.strip() and not t.solution_text.strip():
                        continue
                    # Dedup BEFORE collecting for media prefetch!
                    clean_preview = normalize_tex_delimiters(sanitize_html(t.content_html))
                    fp = compute_content_fingerprint(clean_preview)
                    if (
                        (t.source_key and t.source_key in existing['source_keys'])
                        or (t.site_task_id and (t.task_number, t.site_task_id) in existing['site_pairs'])
                        or (fp and (t.task_number, fp, '') in existing['fp_tuples'])
                    ):
                        skipped_existing += 1
                        continue
                    seen_ids.add(t.site_task_id)
                    existing['source_keys'].add(t.source_key)
                    existing['site_pairs'].add((t.task_number, t.site_task_id))
                    if fp:
                        existing['fp_tuples'].add((t.task_number, fp, ''))
                    num_tasks.append(t)
                    if len(num_tasks) >= target:
                        break
            if page_fetched == 0:
                break

        per_num_counts[num] = len(num_tasks)
        collected.extend(num_tasks)
        print(f'  #{num:2d}: collected {len(num_tasks):3d} NEW / target {target:3d} (from {len(cat_ids)} subthemes)')

    print(f'Total NEW (deduped) collected: {len(collected)} tasks across {len(per_num_counts)} numbers (skipped_existing={skipped_existing}).')

    url_cache: dict[str, str | None] = {}
    if not args.no_download:
        url_cache = prefetch_images(collected, workers=14)

    run_import(
        collected,
        course_id=3,
        valid_numbers=set(range(1, 20)),
        part1_numbers=set(range(1, 13)),
        dry_run=args.dry_run,
        download_media=not args.no_download,
        chunk_size=200,
        url_cache=url_cache,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
