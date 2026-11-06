#!/usr/bin/env python3
"""Opt-in public RSS refresh check using a disposable database.

By default three public news feeds are contacted; an explicit option adds the
public CPython releases Atom feed. No article text is printed or retained
after the temporary database is removed; no model or stream runs.
"""
import argparse
import json
import os
from pathlib import Path
import tempfile

from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database

SOURCES = (
    ('ct24', 'https://ct24.ceskatelevize.cz/rss/hlavni-zpravy'),
    ('ct-brno', 'https://ct24.ceskatelevize.cz/rss/rubrika/regiony/jihomoravsky-kraj-26'),
    ('irozhlas', 'https://www.irozhlas.cz/rss/irozhlas'),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-public-rss', action='store_true')
    parser.add_argument('--include-public-atom', action='store_true', help='Also verify the public CPython releases Atom feed.')
    args = parser.parse_args()
    if not args.run_public_rss:
        parser.error('Před skutečným načítáním veřejných zdrojů zadejte --run-public-rss.')
    with tempfile.TemporaryDirectory(prefix='newsrs-public-rss-') as directory:
        previous = os.environ.get('NEWSRS_DATA_DIR')
        os.environ['NEWSRS_DATA_DIR'] = directory
        try:
            upgrade_database(Path(directory) / 'newsrs.sqlite3')
            results = []
            sources = SOURCES
            atom_verified = False
            if args.include_public_atom:
                from defusedxml import ElementTree
                from newsrs.rss_fetch import fetch_feed
                atom_url = 'https://github.com/python/cpython/releases.atom'
                atom = fetch_feed(atom_url)
                if atom.status != 200 or ElementTree.fromstring(atom.body).tag != '{http://www.w3.org/2005/Atom}feed':
                    raise RuntimeError('Public source is not an Atom feed.')
                atom_verified = True
                sources = (*SOURCES, ('cpython-atom', atom_url))
            with TestClient(app, client=('127.0.0.1', 12345)) as client:
                for name, url in sources:
                    response = client.post('/api/v1/feeds', json={'title': name, 'url': url})
                    if response.status_code != 201:
                        raise RuntimeError(f'{name}: zdroj nelze založit ({response.status_code}).')
                    feed = response.json()['id']
                    path = f'/api/v1/feeds/{feed}/refresh'
                    first = client.post(path)
                    if first.status_code != 200:
                        raise RuntimeError(f'{name}: první načtení selhalo ({first.status_code}): {first.json().get("detail", "")}.')
                    first_items = [item for item in client.get('/api/v1/articles?limit=200').json() if item['feed_id'] == feed]
                    if not first_items or len(first_items) != first.json()['added']:
                        raise RuntimeError(f'{name}: počet uložených zpráv nesouhlasí.')
                    chosen = first_items[0]
                    selection = client.post(f"/api/v1/articles/{chosen['id']}/decision", json={'decision': 'selected'})
                    if selection.status_code != 200:
                        raise RuntimeError(f'{name}: zprávu nelze vybrat.')
                    second = client.post(path)
                    if second.status_code != 200:
                        raise RuntimeError(f'{name}: opakované načtení selhalo ({second.status_code}).')
                    second_items = [item for item in client.get('/api/v1/articles?limit=200').json() if item['feed_id'] == feed]
                    current = next((item for item in second_items if item['id'] == chosen['id']), None)
                    same_revision = bool(current and current['current_revision_id'] == chosen['current_revision_id'])
                    if (current is None or current['decision'] != 'selected'
                            or bool(current['decision_stale']) == same_revision):
                        raise RuntimeError(f'{name}: stav výběru zprávy po obnově nesouhlasí.')
                    results.append({'source': name, 'first': first.json(), 'second': second.json(),
                                    'first_count': len(first_items), 'second_count': len(second_items),
                                    'same_article_ids': {x['id'] for x in first_items} == {x['id'] for x in second_items},
                                    'selected_same_revision': same_revision,
                                    'selected_retained_when_unchanged': bool(same_revision and current['decision'] == 'selected' and not current['decision_stale'])})
            print(json.dumps({'ok': True, 'sources': results, 'atom_format_verified': atom_verified, 'temporary_data_removed_after_exit': True}, ensure_ascii=False))
        finally:
            if previous is None:
                os.environ.pop('NEWSRS_DATA_DIR', None)
            else:
                os.environ['NEWSRS_DATA_DIR'] = previous
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
