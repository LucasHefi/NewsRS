import xml.etree.ElementTree as ET
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database


def test_import_export_opml_is_safe_and_deduplicated(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    opml = '''<?xml version="1.0"?><opml version="2.0"><head/><body>
      <outline text="Složka"><outline text="České &amp; zprávy" xmlUrl="https://EXAMPLE.org/rss#section"/>
      <outline text="Stejné" xmlUrl="https://example.org/rss"/>
      <outline text="Heslo" xmlUrl="https://example.org/rss?token=secret"/>
      <outline text="Neplatné" xmlUrl="file:///etc/passwd"/></outline>
    </body></opml>'''
    response = client.post("/api/v1/feeds/import-opml", json={"content": opml})
    assert response.status_code == 200
    assert response.json() == {"added": 1, "skipped": 3}
    feed = client.get("/api/v1/feeds").json()[0]
    assert feed["title"] == "České & zprávy"
    assert feed["refresh_interval_minutes"] == 10 and feed["next_refresh_at"] is not None
    assert client.patch(f"/api/v1/feeds/{feed['id']}", json={"refresh_interval_minutes": None}).status_code == 200
    assert client.post("/api/v1/feeds/import-opml", json={"content": opml}).json() == {"added": 0, "skipped": 4}
    preserved = client.get("/api/v1/feeds").json()[0]
    assert preserved["refresh_interval_minutes"] is None and preserved["next_refresh_at"] is None
    exported = client.get("/api/v1/feeds/export-opml")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    outline = ET.fromstring(exported.content).find("./body/outline")
    assert outline.attrib["text"] == "České & zprávy"
    assert outline.attrib["xmlUrl"] == "https://example.org/rss"
    assert client.post("/api/v1/feeds/import-opml", json={"content": '<!DOCTYPE opml><opml><body/></opml>'}).status_code == 422
    assert client.post("/api/v1/feeds/import-opml", json={"content": "<opml><body>" + "<outline>" * 70 + "</outline>" * 70 + "</body></opml>"}).status_code == 422
    assert len(client.get("/api/v1/feeds").json()) == 1


def test_large_export_can_be_imported_and_excess_is_atomic(tmp_path, monkeypatch):
    first = tmp_path / 'first'; first.mkdir()
    second = tmp_path / 'second'; second.mkdir()
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(first))
    upgrade_database(first / 'newsrs.sqlite3')
    client = TestClient(app)
    outlines = ''.join(f'<outline text="Zdroj {i}" xmlUrl="https://example.org/{i}"/>' for i in range(1000))
    document = f'<opml><body>{outlines}</body></opml>'
    assert client.post('/api/v1/feeds/import-opml', json={'content': document}).json() == {'added': 1000, 'skipped': 0}
    exported = client.get('/api/v1/feeds/export-opml').text
    assert len(ET.fromstring(exported).findall('./body/outline')) == 1000
    assert client.post('/api/v1/feeds', json={'title': 'Další', 'url': 'https://example.org/extra'}).status_code == 201
    split = client.get('/api/v1/feeds/export-opml-parts')
    with ZipFile(BytesIO(split.content)) as archive:
        counts = [len(ET.fromstring(archive.read(name)).findall('./body/outline')) for name in archive.namelist()]
    assert counts == [1000, 1]

    monkeypatch.setenv('NEWSRS_DATA_DIR', str(second))
    upgrade_database(second / 'newsrs.sqlite3')
    excess = document.replace('</body>', '<outline text="Navíc" xmlUrl="https://example.org/extra"/></body>')
    rejected = client.post('/api/v1/feeds/import-opml', json={'content': excess})
    assert rejected.status_code == 422 and '1000' in rejected.json()['detail']
    assert client.get('/api/v1/feeds').json() == []
    assert client.post('/api/v1/feeds/import-opml', json={'content': exported}).json() == {'added': 1000, 'skipped': 0}
    assert client.post('/api/v1/feeds/import-opml', json={'content': exported}).json() == {'added': 0, 'skipped': 1000}
    assert len(client.get('/api/v1/feeds').json()) == 1000


def test_split_export_can_be_reimported_when_size_and_count_exceed_limits(tmp_path, monkeypatch):
    first = tmp_path / 'first'; first.mkdir()
    second = tmp_path / 'second'; second.mkdir()
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(first))
    upgrade_database(first / 'newsrs.sqlite3')
    client = TestClient(app)
    for start, end in ((0, 500), (500, 1001)):
        outlines = ''.join(f'<outline text="Zdroj {i}" xmlUrl="https://example.org/{i}/' + 'x' * 600 + '"/>' for i in range(start, end))
        assert client.post('/api/v1/feeds/import-opml', json={'content': f'<opml><body>{outlines}</body></opml>'}).status_code == 200
    original = {(feed['title'], feed['url']) for feed in client.get('/api/v1/feeds').json()}
    response = client.get('/api/v1/feeds/export-opml-parts')
    assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'
    with ZipFile(BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert len(names) >= 2 and all(name.startswith('newsrs-zdroje-') and name.endswith('.opml') for name in names)
        parts = [archive.read(name) for name in names]
    assert all(len(part) <= 512 * 1024 and len(ET.fromstring(part).findall('./body/outline')) <= 1000 for part in parts)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(second))
    upgrade_database(second / 'newsrs.sqlite3')
    for part in parts:
        imported = client.post('/api/v1/feeds/import-opml', json={'content': part.decode('utf-8')})
        assert imported.status_code == 200 and imported.json()['skipped'] == 0
    assert {(feed['title'], feed['url']) for feed in client.get('/api/v1/feeds').json()} == original
