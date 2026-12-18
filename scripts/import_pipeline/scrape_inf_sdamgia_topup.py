#!/usr/bin/env python3
"""
Phase 2.3: Top up thin EGE Informatics numbers (#12 Machine Turing & #27 Clustering/Programming)
from inf-ege.sdamgia.ru through the clean scripts/import_pipeline gateway.
"""
from __future__ import annotations

import argparse
import json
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

BASE_URL = 'https://inf-ege.sdamgia.ru'
SOURCE_NAME = 'РЕШУ ЕГЭ — Информатика'
CACHE_DIR = Path('/tmp/boostudy_scrape_cache/inf_sdamgia')
HEADERS = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36'}

CATS_BY_NUM = {
    12: ['426', '356'],   # Машина Тьюринга + Исполнитель Редактор
    27: ['428', '416'],   # Кластеризация + Задания для подготовки
}
_NUM_RE = re.compile(r'№\s*(\d+)')


def fetch_cached(url: str, name: str) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = CACHE_DIR / name
    if p.exists() and p.stat().st_size > 200:
        return p.read_text(encoding='utf-8', errors='replace')
    time.sleep(0.15)
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            data = r.read().decode('utf-8', errors='replace')
        if len(data) > 200:
            p.write_text(data, encoding='utf-8')
            return data
    except Exception as exc:
        print(f'  WARN fetch failed {url}: {exc}')
    return ''


def parse_inf_page(html: str, task_number: int) -> list[IncomingTask]:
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

        body = pdiv.select_one('.pbody')
        if not body:
            continue
        for bad in body.select('.nocopy, .briefcase, script, style'):
            bad.decompose()

        # Collect attached dataset files (/get_file?id=...)
        files = []
        seen_f = set()
        for a in body.select('a[href*="/get_file"]'):
            href = urllib.parse.urljoin(BASE_URL, a.get('href', '').strip())
            if href in seen_f:
                continue
            seen_f.add(href)
            fname = a.get_text(' ', strip=True) or f'file_{prob_id}'
            files.append({'name': fname, 'url': href})
        files_json = json.dumps(files, ensure_ascii=False) if files else None

        body_html = body.decode_contents().strip()
        if not body_html:
            continue

        ans = ''
        ans_el = pdiv.select_one('.answer')
        if ans_el:
            ans = ans_el.get_text(' ', strip=True)
            ans = re.sub(r'^Ответ\s*:\s*', '', ans, flags=re.I).strip()
            # Normalize sdamgia multi-part separator "&" -> space for #27
            ans = re.sub(r'\s*&\s*', ' ', ans).strip()
        if not ans:
            continue

        sol_html = ''
        sol_el = pdiv.find(id=f'sol{prob_id}') or soup.find(id=f'sol{prob_id}')
        if isinstance(sol_el, Tag):
            for bad in sol_el.select('.nocopy, script, style'):
                bad.decompose()
            sol_html = sol_el.decode_contents().strip()

        out.append(IncomingTask(
            course_id=1,
            task_number=task_number,
            site_task_id=f'inf_sdamgia:{prob_id}',
            source_key=f'sdamgia.informatics/{prob_id}',
            source_name=SOURCE_NAME,
            source_url=f'{BASE_URL}/problem?id={prob_id}',
            content_html=body_html,
            answer=ans,
            solution_text=sol_html,
            solution_source='sdamgia',
            bank_origin='scraped',
            attached_files=files_json,
            source_prefix='infsdam',
            base_url=BASE_URL,
            prototype_status='real',
        ))
    return out


def prefetch_images(tasks: list[IncomingTask], workers: int = 10) -> dict[str, str | None]:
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
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fmap = {ex.submit(download_image, u, source_prefix='infsdam', referer=BASE_URL): u for u in urls}
        for fut in as_completed(fmap):
            u = fmap[fut]
            try:
                cache[u] = fut.result()
            except Exception:
                cache[u] = None
    ok = sum(1 for v in cache.values() if v)
    print(f'  images ok={ok}/{len(urls)}')
    return cache


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--target-12', type=int, default=90)
    parser.add_argument('--target-27', type=int, default=110)
    parser.add_argument('--max-pages', type=int, default=6)
    args = parser.parse_args()
    if not args.dry_run and not args.apply:
        parser.error('Specify --dry-run or --apply')

    existing = load_existing_keys(1)
    targets = {12: args.target_12, 27: args.target_27}
    collected: list[IncomingTask] = []
    seen_ids: set[str] = set()

    for num, cids in CATS_BY_NUM.items():
        target = targets[num]
        num_tasks: list[IncomingTask] = []
        for page in range(1, args.max_pages + 1):
            if len(num_tasks) >= target:
                break
            page_cnt = 0
            for cid in cids:
                if len(num_tasks) >= target:
                    break
                html = fetch_cached(
                    f'{BASE_URL}/test?filter=all&category_id={cid}&print=true&sol=true&ans=true&page={page}',
                    f'cat_{cid}_p{page}.html',
                )
                if not html:
                    continue
                parsed = parse_inf_page(html, num)
                page_cnt += len(parsed)
                for t in parsed:
                    if t.site_task_id in seen_ids:
                        continue
                    clean_p = normalize_tex_delimiters(sanitize_html(t.content_html))
                    fp = compute_content_fingerprint(clean_p)
                    att = (t.attached_files or '').strip()
                    if (
                        t.source_key in existing['source_keys']
                        or (num, t.site_task_id) in existing['site_pairs']
                        or (fp and (num, fp, att) in existing['fp_tuples'])
                    ):
                        continue
                    seen_ids.add(t.site_task_id)
                    existing['source_keys'].add(t.source_key)
                    existing['site_pairs'].add((num, t.site_task_id))
                    if fp:
                        existing['fp_tuples'].add((num, fp, att))
                    num_tasks.append(t)
                    if len(num_tasks) >= target:
                        break
            if page_cnt == 0:
                break
        collected.extend(num_tasks)
        print(f'  inf_sdamgia #{num}: collected {len(num_tasks)} NEW / target {target}')

    cache = {} if args.dry_run else prefetch_images(collected)
    run_import(
        collected,
        course_id=1,
        valid_numbers={12, 27},
        part1_numbers={12, 27},
        dry_run=args.dry_run,
        download_media=not args.dry_run,
        chunk_size=100,
        url_cache=cache,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
