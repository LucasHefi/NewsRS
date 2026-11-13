"""Generate a traceable MCP tool index; static test mentions are not coverage."""
import argparse
import ast
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / 'backend/newsrs/mcp_audio_server.py'
POLICY = ROOT / 'backend/newsrs/mcp_scope_policy.py'
OUTPUT = ROOT / 'docs/design/mcp-nastroje-index.md'


def index_text():
    policy = ast.parse(POLICY.read_text(encoding='utf-8'))
    scopes = next(ast.literal_eval(node.value) for node in policy.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == 'TOOL_SCOPES' for target in node.targets))
    server = ast.parse(SERVER.read_text(encoding='utf-8'))
    tools = {node.name: node for node in server.body if isinstance(node, ast.FunctionDef)
             and any(isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                     and isinstance(dec.func.value, ast.Name) and dec.func.value.id == 'mcp'
                     and dec.func.attr == 'tool' for dec in node.decorator_list)}
    if set(scopes) != set(tools):
        raise ValueError(f'Register/policy mismatch: {sorted(set(tools)-set(scopes))}, {sorted(set(scopes)-set(tools))}')
    mentions = {name: [] for name in tools}
    for path in sorted((ROOT / 'backend/tests').glob('test_*.py')):
        words = set(re.findall(r'[A-Za-z0-9_]+', path.read_text(encoding='utf-8')))
        for name in words & tools.keys():
            mentions[name].append(path)
    lines = ['# Index MCP nástrojů NewsRS', '',
             'Generováno z registrace MCP a přiřazení místních rozsahů. Souvislosti UI, API, potvrzování a omezení jsou v [matici](matice-ui-api-mcp.md).',
             'Odkazy na testy jsou pouze automaticky nalezené doslovné zmínky názvu; nedokazují provedení ani pokrytí. Chybějící zmínka neznamená, že test neexistuje.',
             'Rozsah omezuje místní MCP a je samostatně vyžadován agentním API; sám nepotvrzuje oprávnění, dostupnost služby ani totožnost volajícího.', '',
             f'Počet registrovaných nástrojů: **{len(tools)}**. Kontrola aktuálnosti: `python tools/generate_mcp_index.py --check`.', '',
             '| Nástroj | Rozsah | Zmínky v testech |', '| --- | --- | --- |']
    for name in sorted(tools):
        matches = mentions[name]
        links = ', '.join(f'[{p.stem}](../../backend/tests/{p.name})' for p in matches)
        lines.append(f'| [`{name}`](../../backend/newsrs/mcp_audio_server.py#L{tools[name].lineno}) | `{scopes[name]}` | {links or "—"} |')
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    text = index_text()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding='utf-8') != text:
            print('MCP index is missing or stale.', file=sys.stderr)
            return 1
    else:
        OUTPUT.write_text(text, encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
