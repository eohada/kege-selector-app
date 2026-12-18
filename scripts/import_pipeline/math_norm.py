"""Formula normalization and batch KaTeX validation via Node.js."""
from __future__ import annotations

import html as html_lib
import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
KATEX_JS = REPO_ROOT / 'static' / 'katex' / 'katex.min.js'

_INLINE_DISPLAY_RE = re.compile(r'\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|\$([^$\n]+?)\$', re.S)


def extract_formulas(html_str: str) -> list[tuple[str, bool]]:
    """Extract (expr, display_mode) pairs from LaTeX delimiters in HTML."""
    formulas: list[tuple[str, bool]] = []
    if not html_str or ('$' not in html_str and '\\(' not in html_str and '\\[' not in html_str):
        return formulas
    for m in _INLINE_DISPLAY_RE.finditer(html_str):
        if m.group(1) is not None:
            formulas.append((html_lib.unescape(m.group(1)).strip(), True))
        elif m.group(2) is not None:
            formulas.append((html_lib.unescape(m.group(2)).strip(), True))
        elif m.group(3) is not None:
            formulas.append((html_lib.unescape(m.group(3)).strip(), False))
        elif m.group(4) is not None:
            expr = html_lib.unescape(m.group(4)).strip()
            if expr:
                formulas.append((expr, False))
    return formulas


def normalize_tex_delimiters(html_str: str) -> str:
    """Convert \\(...\\) to $...$ and \\[...\\] to $$...$$ for uniform storage."""
    if not html_str:
        return ''
    s = re.sub(r'\\\[(.+?)\\\]', lambda m: f'$${m.group(1).strip()}$$', html_str, flags=re.S)
    s = re.sub(r'\\\((.+?)\\\)', lambda m: f'${m.group(1).strip()}$', s, flags=re.S)
    return s


def validate_formulas_batch(items: list[tuple[str, str, bool]]) -> dict[str, list[str]]:
    """
    Validate list of (key, expr, display_mode) with real KaTeX (throwOnError=true).
    Returns dict {key: [error_messages...]}.
    """
    if not items:
        return {}
    script = r"""
const fs = require('fs');
const katex = require(process.argv[1]);
const items = JSON.parse(fs.readFileSync(0, 'utf8'));
const errs = {};
for (const [key, expr, displayMode] of items) {
  try {
    katex.renderToString(expr, { throwOnError: true, displayMode: !!displayMode, strict: 'ignore' });
  } catch (e) {
    if (!errs[key]) errs[key] = [];
    errs[key].push(String(e.message || e) + ' :: ' + expr.slice(0, 100));
  }
}
process.stdout.write(JSON.stringify(errs));
"""
    proc = subprocess.run(
        ['node', '-e', script, str(KATEX_JS)],
        input=json.dumps(items, ensure_ascii=False),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)
