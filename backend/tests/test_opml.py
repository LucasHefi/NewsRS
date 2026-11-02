import xml.etree.ElementTree as ET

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
    assert client.post("/api/v1/feeds/import-opml", json={"content": opml}).json() == {"added": 0, "skipped": 4}
    assert client.get("/api/v1/feeds").json()[0]["title"] == "České & zprávy"
    exported = client.get("/api/v1/feeds/export-opml")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    outline = ET.fromstring(exported.content).find("./body/outline")
    assert outline.attrib["text"] == "České & zprávy"
    assert outline.attrib["xmlUrl"] == "https://example.org/rss"
    assert client.post("/api/v1/feeds/import-opml", json={"content": '<!DOCTYPE opml><opml><body/></opml>'}).status_code == 422
    assert client.post("/api/v1/feeds/import-opml", json={"content": "<opml><body>" + "<outline>" * 70 + "</outline>" * 70 + "</body></opml>"}).status_code == 422
    assert len(client.get("/api/v1/feeds").json()) == 1
