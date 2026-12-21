from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.main import app


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "stylesheet":
            self.urls.append(values["href"])
        if tag == "script" and values.get("src"):
            self.urls.append(values["src"])


def test_all_pages_revalidate_html_and_reference_one_asset_revision():
    seen_versions = set()
    # TestClient without lifespan: page delivery needs no database.
    client = TestClient(app)
    for path in ("/", "/profile", "/staff", "/analytics", "/logs", "/users", "/backups"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
        assets = Assets()
        assets.feed(response.text)
        paths = {urlsplit(url).path for url in assets.urls}
        assert {"/static/css/style.css", "/static/js/shell.js"} <= paths
        for url in assets.urls:
            parts = urlsplit(url)
            assert not parts.netloc and parts.path.startswith("/static/")
            versions = parse_qs(parts.query).get("v", [])
            assert len(versions) == 1 and versions[0]
            seen_versions.add(versions[0])
            result = client.get(url)
            assert result.status_code == 200
            mime = result.headers["content-type"].split(";", 1)[0].strip()
            if parts.path.endswith(".css"):
                assert mime == "text/css"
            else:
                assert mime in {"text/javascript", "application/javascript", "application/x-javascript"}
    assert len(seen_versions) == 1
