#!/usr/bin/env python3
"""
Step 3: Convert raw MathML (<math>...</math>) in Tasks.content_html to KaTeX-compatible LaTeX.
Validates EVERY converted expression against static/katex/katex.min.js via Node.js with throwOnError=true.
Refuses to write to DB if any formula fails KaTeX validation.
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import subprocess
import sys
from pathlib import Path
from bs4 import BeautifulSoup, NavigableString, Tag

REPO_ROOT = Path(__file__).resolve().parents[3]
KATEX_JS = REPO_ROOT / 'static' / 'katex' / 'katex.min.js'

CHAR_MAP = {
    '−': '-', '–': '-', '—': '-',
    '·': r'\cdot ', '⋅': r'\cdot ', '∙': r'\cdot ', '∗': r'\ast ',
    '×': r'\times ', '÷': r'\div ',
    '≤': r'\le ', '⩽': r'\le ', '≥': r'\ge ', '⩾': r'\ge ',
    '≠': r'\ne ', '≈': r'\approx ', '≡': r'\equiv ', '∼': r'\sim ', '≃': r'\simeq ',
    '±': r'\pm ', '∓': r'\mp ',
    '∞': r'\infty ', '∅': r'\varnothing ', '∠': r'\angle ', '△': r'\triangle ', '∆': r'\Delta ',
    '⊥': r'\perp ', '∥': r'\parallel ', '°': r'^\circ ',
    '′': "'", '″': "''", '‴': "'''",
    '…': r'\dots ', '⋯': r'\cdots ', '⋮': r'\vdots ',
    '∈': r'\in ', '∉': r'\notin ', '⊂': r'\subset ', '⊆': r'\subseteq ',
    '∪': r'\cup ', '∩': r'\cap ', '∖': r'\setminus ',
    '⇒': r'\Rightarrow ', '⇔': r'\Leftrightarrow ', '→': r'\to ', '←': r'\leftarrow ',
    '↔': r'\leftrightarrow ', '∀': r'\forall ', '∃': r'\exists ',
    '∫': r'\int ', '∑': r'\sum ', '∏': r'\prod ', '√': r'\sqrt{} ',
    'α': r'\alpha ', 'β': r'\beta ', 'γ': r'\gamma ', 'δ': r'\delta ', 'ε': r'\varepsilon ', 'ϵ': r'\epsilon ',
    'ζ': r'\zeta ', 'η': r'\eta ', 'θ': r'\theta ', 'κ': r'\kappa ', 'λ': r'\lambda ',
    'μ': r'\mu ', 'ν': r'\nu ', 'υ': r'\upsilon ', 'ξ': r'\xi ', 'π': r'\pi ', 'ρ': r'\rho ',
    'σ': r'\sigma ', 'τ': r'\tau ', 'φ': r'\varphi ', 'ϕ': r'\phi ', 'χ': r'\chi ', 'ψ': r'\psi ', 'ω': r'\omega ',
    'Γ': r'\Gamma ', 'Δ': r'\Delta ', 'Θ': r'\Theta ', 'Λ': r'\Lambda ', 'Ξ': r'\Xi ',
    'Π': r'\Pi ', 'Σ': r'\Sigma ', 'Φ': r'\Phi ', 'Ψ': r'\Psi ', 'Ω': r'\Omega ',
    'ℕ': r'\mathbb{N}', 'ℤ': r'\mathbb{Z}', 'ℚ': r'\mathbb{Q}', 'ℝ': r'\mathbb{R}',
    '№': r'\text{№}', '₽': r'\text{₽}', '€': r'\text{€}', '%': r'\%',
    '«': r'\text{«}', '»': r'\text{»}',
    '\u00a0': ' ', '\u200b': '', '\u2009': ' ', '\u202f': ' ', '\u2061': '', '\u2062': '', '\u2063': '',
    '\uf0b7': r'\cdot ',
}

FUNC_NAMES = {
    'sin': r'\sin', 'cos': r'\cos', 'tan': r'\tan', 'cot': r'\cot',
    'tg': r'\operatorname{tg}', 'ctg': r'\operatorname{ctg}',
    'arcsin': r'\arcsin', 'arccos': r'\arccos', 'arctan': r'\arctan', 'arccot': r'\operatorname{arccot}',
    'arctg': r'\operatorname{arctg}', 'arcctg': r'\operatorname{arcctg}',
    'log': r'\log', 'ln': r'\ln', 'lg': r'\lg', 'exp': r'\exp',
    'lim': r'\lim', 'max': r'\max', 'min': r'\min', 'mod': r'\bmod',
}

DELIM_LEFT = {'{': r'\lbrace ', '[': '[', '(': '(', '|': '|', '‖': r'\|', '⟨': r'\langle ', '': '.'}
DELIM_RIGHT = {'}': r'\rbrace ', ']': ']', ')': ')', '|': '|', '‖': r'\|', '⟩': r'\rangle ', '': '.'}


def _esc_chars(text: str, *, in_text: bool = False) -> str:
    if in_text:
        return (
            text.replace('\\', r'\textbackslash ')
            .replace('{', r'\{').replace('}', r'\}')
            .replace('%', r'\%').replace('_', r'\_').replace('#', r'\#')
            .replace('&', r'\&').replace('$', r'\$')
            .replace('\u00a0', ' ').replace('\u200b', '')
        )
    out = []
    for ch in text:
        if ch in CHAR_MAP:
            out.append(CHAR_MAP[ch])
        elif ch in ('{', '}', '#', '&', '$', '_'):
            out.append('\\' + ch)
        elif ch == '\\':
            out.append(r'\backslash ')
        elif ch == '^':
            out.append(r'\hat{}')
        elif ch == '~':
            out.append(r'\sim ')
        else:
            out.append(ch)
    return ''.join(out)


def _children_tags(node: Tag) -> list[Tag]:
    return [c for c in node.children if isinstance(c, Tag)]


def _wrap_brace(expr: str) -> str:
    s = expr.strip()
    return s if len(s) == 1 and s.isalnum() else '{' + s + '}'


def _convert_children(node: Tag) -> str:
    parts = []
    for child in node.children:
        if isinstance(child, NavigableString):
            txt = str(child).strip()
            if txt:
                parts.append(_esc_chars(txt))
        elif isinstance(child, Tag):
            parts.append(mathml_to_latex(child))
    return ' '.join(p for p in (x.strip() for x in parts) if p)


def mathml_to_latex(node: Tag) -> str:
    name = (node.name or '').lower()
    if ':' in name:
        name = name.split(':', 1)[1]

    if name in ('math', 'mrow', 'mstyle', 'mpadded', 'mphantom', 'mstyle'):
        if name == 'mphantom':
            return r'\phantom{' + _convert_children(node) + '}'
        return _convert_children(node)

    if name == 'semantics':
        # Prefer first child (actual MathML presentation) and ignore annotation tags
        ch = [c for c in _children_tags(node) if c.name.lower() not in ('annotation', 'annotation-xml')]
        if ch:
            return mathml_to_latex(ch[0])
        return ''

    if name in ('annotation', 'annotation-xml'):
        return ''

    if name == 'mi':
        raw = node.get_text('', strip=False).strip()
        if not raw:
            return ''
        if raw in FUNC_NAMES:
            return FUNC_NAMES[raw]
        if raw in CHAR_MAP:
            return CHAR_MAP[raw].strip()
        if len(raw) > 1 and raw.isalpha() and raw.isascii():
            return r'\mathrm{' + raw + '}'
        if any('\u0400' <= c <= '\u04ff' for c in raw):
            return r'\text{' + _esc_chars(raw, in_text=True) + '}'
        return _esc_chars(raw)

    if name == 'mn':
        raw = node.get_text('', strip=False).strip()
        if not raw:
            return ''
        raw = raw.replace('\u00a0', '').replace(' ', '').replace(',', '{,}')
        return _esc_chars(raw)

    if name == 'mo':
        raw = node.get_text('', strip=False).strip()
        if not raw:
            return ''
        if raw in ('{', '}'):
            return r'\{' if raw == '{' else r'\}'
        if raw in FUNC_NAMES:
            return FUNC_NAMES[raw]
        if raw in CHAR_MAP:
            return CHAR_MAP[raw].strip()
        if raw == '′':
            return "'"
        if raw == '|':
            return '|'
        return _esc_chars(raw)

    if name == 'mtext':
        raw = node.get_text('', strip=False).replace('\u00a0', ' ').strip()
        if not raw:
            return ''
        return r'\text{' + _esc_chars(raw, in_text=True) + '}'

    if name == 'mspace':
        return r'\;'

    if name == 'mfrac':
        ch = _children_tags(node)
        if len(ch) >= 2:
            num = mathml_to_latex(ch[0]).strip()
            den = mathml_to_latex(ch[1]).strip()
            return r'\frac{' + num + '}{' + den + '}'
        return _convert_children(node)

    if name == 'msqrt':
        inner = _convert_children(node).strip()
        return r'\sqrt{' + inner + '}'

    if name == 'mroot':
        ch = _children_tags(node)
        if len(ch) >= 2:
            base = mathml_to_latex(ch[0]).strip()
            deg = mathml_to_latex(ch[1]).strip()
            return r'\sqrt[' + deg + ']{' + base + '}'
        return r'\sqrt{' + _convert_children(node).strip() + '}'

    if name == 'msup':
        ch = _children_tags(node)
        if len(ch) >= 2:
            base = mathml_to_latex(ch[0]).strip()
            sup = mathml_to_latex(ch[1]).strip()
            if sup == r'^\circ':
                sup = r'\circ'
            if not base:
                return '{}^{' + sup + '}'
            return base + '^{' + sup + '}'
        return _convert_children(node)

    if name == 'msub':
        ch = _children_tags(node)
        if len(ch) >= 2:
            base = mathml_to_latex(ch[0]).strip()
            sub = mathml_to_latex(ch[1]).strip()
            if not base:
                return '{}_{' + sub + '}'
            return base + '_{' + sub + '}'
        return _convert_children(node)

    if name == 'msubsup':
        ch = _children_tags(node)
        if len(ch) >= 3:
            base = mathml_to_latex(ch[0]).strip()
            sub = mathml_to_latex(ch[1]).strip()
            sup = mathml_to_latex(ch[2]).strip()
            if not base:
                base = '{}'
            return base + '_{' + sub + '}^{' + sup + '}'
        return _convert_children(node)

    if name == 'mover':
        ch = _children_tags(node)
        if len(ch) >= 2:
            base = mathml_to_latex(ch[0]).strip()
            over_raw = ch[1].get_text('', strip=True)
            if over_raw in ('→', '\u2192', '\u20d7'):
                return r'\vec{' + base + '}'
            if over_raw in ('¯', '‾', '−', '-', '—', '_'):
                return r'\overline{' + base + '}'
            if over_raw in ('^', 'ˆ', '̂'):
                return r'\hat{' + base + '}'
            if over_raw in ('˜', '~', '̃'):
                return r'\tilde{' + base + '}'
            if over_raw in ('⌒', '⁀', '⌣', '⌢'):
                return r'\widehat{' + base + '}'
            over = mathml_to_latex(ch[1]).strip()
            return r'\overset{' + over + '}{' + base + '}'
        return _convert_children(node)

    if name == 'munder':
        ch = _children_tags(node)
        if len(ch) >= 2:
            base = mathml_to_latex(ch[0]).strip()
            under_raw = ch[1].get_text('', strip=True)
            if under_raw in ('_', '̲'):
                return r'\underline{' + base + '}'
            under = mathml_to_latex(ch[1]).strip()
            return r'\underset{' + under + '}{' + base + '}'
        return _convert_children(node)

    if name == 'munderover':
        ch = _children_tags(node)
        if len(ch) >= 3:
            base = mathml_to_latex(ch[0]).strip()
            under = mathml_to_latex(ch[1]).strip()
            over = mathml_to_latex(ch[2]).strip()
            return base + '_{' + under + '}^{' + over + '}'
        return _convert_children(node)

    if name == 'mfenced':
        op = node.get('open', '(')
        cl = node.get('close', ')')
        sep = node.get('separators', ',')
        ch = [mathml_to_latex(c).strip() for c in _children_tags(node)]
        s_sep = (sep[0] if sep else ',') + ' '
        body = s_sep.join(ch)
        l_d = DELIM_LEFT.get(op, _esc_chars(op) if op else '.')
        r_d = DELIM_RIGHT.get(cl, _esc_chars(cl) if cl else '.')
        if op == '{' and cl == '':
            return r'\begin{cases}' + r' \\ '.join(ch) + r'\end{cases}'
        return rf'\left{l_d} {body} \right{r_d}'

    if name == 'mtable':
        rows = []
        for tr in _children_tags(node):
            tname = (tr.name or '').lower()
            if tname == 'mtr':
                cells = [mathml_to_latex(td).strip() for td in _children_tags(tr)]
                rows.append(' & '.join(cells))
            else:
                rows.append(mathml_to_latex(tr).strip())
        if not rows:
            return ''
        return r'\begin{aligned}' + r' \\ '.join(rows) + r'\end{aligned}'

    if name == 'mtr':
        cells = [mathml_to_latex(td).strip() for td in _children_tags(node)]
        return ' & '.join(cells)

    if name == 'mtd':
        return _convert_children(node)

    if name == 'menclose':
        inner = _convert_children(node).strip()
        notation = str(node.get('notation') or '').lower()
        if 'box' in notation:
            return r'\boxed{' + inner + '}'
        if 'radical' in notation:
            return r'\sqrt{' + inner + '}'
        return inner

    if name == 'mmultiscripts':
        return _convert_children(node)

    return _convert_children(node)


def cleanup_latex(expr: str) -> str:
    s = re.sub(r'\s+', ' ', expr).strip()
    s = s.replace('^{^\\circ}', r'^\circ')
    s = s.replace('{ }', ' ')
    # Fix duplicate caret degrees like 30^{^\circ}
    s = re.sub(r'\^\{\s*\^\\circ\s*\}', r'^\\circ', s)
    # Collapse nested braces from empty scripts
    s = re.sub(r'\s*([,;:])\s*', r'\1 ', s)
    return s.strip()


def validate_with_katex(formulas: list[tuple[int, str, bool]]) -> list[tuple[int, str, str]]:
    """Validate all (task_id, expr, display_mode) via Node + katex.min.js."""
    if not formulas:
        return []
    script = r"""
const fs = require('fs');
const katex = require(process.argv[1]);
const items = JSON.parse(fs.readFileSync(0, 'utf8'));
const errs = [];
for (const [tid, expr, displayMode] of items) {
  try {
    katex.renderToString(expr, { throwOnError: true, displayMode: !!displayMode, strict: 'ignore' });
  } catch (e) {
    errs.push([tid, expr, String(e.message || e)]);
  }
}
process.stdout.write(JSON.stringify(errs));
"""
    proc = subprocess.run(
        ['node', '-e', script, str(KATEX_JS)],
        input=json.dumps(formulas, ensure_ascii=False),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)


def fetch_tasks() -> list[dict]:
    sql = r"""
    SELECT json_build_object('task_id', task_id, 'course_id', course_id, 'content_html', content_html)::text
    FROM "Tasks"
    WHERE course_id IN (1, 3) AND content_html ~* '<math\y'
    ORDER BY task_id;
    """
    proc = subprocess.run(
        [
            'ssh', 'boostudy-admin',
            'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At\'',
        ],
        input=sql,
        text=True,
        capture_output=True,
        check=True,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def sql_escape_dollar(text: str, tag: str = 'mml') -> str:
    i = 0
    delim = f'${tag}$'
    while delim in text:
        i += 1
        delim = f'${tag}{i}$'
    return f'{delim}{text}{delim}'


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--dry-run', action='store_true')
    group.add_argument('--apply', action='store_true')
    args = parser.parse_args()

    rows = fetch_tasks()
    print(f'Fetched {len(rows)} tasks containing <math>.')

    all_formulas: list[tuple[int, str, bool]] = []
    updates: list[tuple[int, str]] = []
    samples = []
    formula_count = 0

    for row in rows:
        tid = int(row['task_id'])
        raw = row['content_html'] or ''
        soup = BeautifulSoup(raw, 'html.parser')
        math_tags = soup.find_all(lambda t: isinstance(t, Tag) and (t.name or '').lower().split(':')[-1] == 'math')
        if not math_tags:
            continue

        task_formulas = []
        for mtag in math_tags:
            # Skip nested <math> already decomposed
            if mtag.parent is None:
                continue
            display_mode = str(mtag.get('display') or '').lower() == 'block'
            latex = cleanup_latex(mathml_to_latex(mtag))
            if not latex:
                mtag.decompose()
                continue
            formula_count += 1
            all_formulas.append((tid, latex, display_mode))
            task_formulas.append(latex)
            wrapped = f'$${latex}$$' if display_mode else f'${latex}$'
            mtag.replace_with(NavigableString(wrapped))

        new_html = str(soup)
        if new_html != raw:
            updates.append((tid, new_html))
            if len(samples) < 5:
                samples.append((tid, task_formulas[:3]))

    print(f'Converted {formula_count} formulas across {len(updates)} tasks.')
    for tid, f_list in samples:
        print(f'  SAMPLE task_id={tid}: {f_list}')

    errors = validate_with_katex(all_formulas)
    print(f'KaTeX validation errors: {len(errors)}')
    for tid, expr, msg in errors[:15]:
        print(f'  ERR task_id={tid}: {msg}\n    EXPR: {expr}')

    if errors:
        print('ABORTING: Fix KaTeX errors before applying to DB.')
        return 2

    if args.dry_run:
        print('DRY-RUN OK: 0 KaTeX errors. No DB changes made.')
        return 0

    sql_lines = ['BEGIN;']
    for tid, new_html in updates:
        sql_lines.append(
            f'UPDATE "Tasks" SET content_html = {sql_escape_dollar(new_html)} WHERE task_id = {tid};'
        )
    sql_lines.append('COMMIT;')
    sql_payload = '\n'.join(sql_lines) + '\n'

    proc = subprocess.run(
        [
            'ssh', 'boostudy-admin',
            'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q\'',
        ],
        input=sql_payload,
        text=True,
        capture_output=True,
        check=True,
    )
    print(f'APPLIED {len(updates)} updates in single transaction. RC={proc.returncode}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
