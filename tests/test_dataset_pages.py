"""データセットのページの取得（research/dataset_pages.py）のテスト。ネットワークは使わず、ダミーの応答で確かめる。"""

import io
import json

from research.dataset_pages import (
    KIND_GITHUB,
    KIND_HTML,
    KIND_OSF,
    KIND_ZENODO,
    PageFetcher,
    github_readme_urls,
    html_to_text,
    osf_node_id,
    zenodo_record_id,
)
from research.meta_judge import load_meta_prompt
from research.metadata_input import MetaInput, attach_pages


class FakeResponse:
    def __init__(self, status=200, text="", data=None, ctype="text/html; charset=utf-8"):
        self.status_code = status
        self.text = text
        self._data = data
        self.headers = {"Content-Type": ctype}
        self.encoding = "utf-8"
        self.raw = io.BytesIO(text.encode("utf-8"))
        self.raw.read = (lambda f: (lambda n=-1, decode_content=True: f(n)))(self.raw.read)
        self.closed = False

    def json(self):
        return self._data

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.headers = {}
        self.calls = []

    def get(self, url, timeout=None, **kwargs):
        self.calls.append(url)
        return self.routes.get(url, FakeResponse(404))


def _fetcher(tmp_path, routes):
    session = FakeSession(routes)
    return PageFetcher(tmp_path, session=session, sleep=lambda s: None), session


def test_url_helpers():
    urls = github_readme_urls("https://github.com/example/repo/tree/main/data")
    assert urls[0] == "https://raw.githubusercontent.com/example/repo/main/data/README.md"
    assert "https://raw.githubusercontent.com/example/repo/main/README.md" in urls
    assert github_readme_urls("https://github.com/example/repo")[0] == \
        "https://raw.githubusercontent.com/example/repo/HEAD/README.md"
    assert zenodo_record_id("https://zenodo.org/records/123456") == "123456"
    assert zenodo_record_id("https://doi.org/10.5281/zenodo.987654") == "987654"
    assert osf_node_id("https://osf.io/abcde/") == "abcde"
    assert osf_node_id("https://doi.org/10.17605/OSF.IO/XYZ12") == "xyz12"


def test_html_to_text():
    html = "<html><head><title>t</title></head><body><nav>menu</nav><p>Data from 300 students.</p>" \
           "<script>var x=1;</script><p>Collected in 2019.</p></body></html>"
    text = html_to_text(html)
    assert "Data from 300 students." in text and "Collected in 2019." in text
    assert "menu" not in text and "var x" not in text


def test_javascript_page_uses_meta_description(tmp_path):
    html = '<html><head><title>Fake Learner Data | Kaggle</title>' \
           '<meta name="description" content="Clickstream logs of 2,000 MOOC learners collected in 2020.">' \
           '</head><body><div id="root"></div><script>app()</script></body></html>'
    assert "2,000 MOOC learners" in html_to_text(html)
    fetcher, _ = _fetcher(tmp_path, {
        "https://www.kaggle.com/datasets/x/y": FakeResponse(text=html),
        "https://drive.example.org/file": FakeResponse(text="<html><body><div></div></body></html>"),
    })
    assert "2,000 MOOC learners" in fetcher.fetch("https://www.kaggle.com/datasets/x/y").text
    empty = fetcher.fetch("https://drive.example.org/file")
    assert empty.text == "" and "文章を取り出せない" in empty.error


def test_github_readme_falls_back_to_repository(tmp_path):
    readme = "# Fake data\nLogs of 120 university students."
    fetcher, session = _fetcher(tmp_path, {
        "https://raw.githubusercontent.com/example/repo/main/README.md": FakeResponse(text=readme, ctype="text/plain"),
    })
    page = fetcher.fetch("https://github.com/example/repo/tree/main/data")
    assert page.kind == KIND_GITHUB and "120 university students" in page.text
    # 2回目は保存した結果を使い、問い合わせない
    n = len(session.calls)
    assert fetcher.fetch("https://github.com/example/repo/tree/main/data").text == page.text
    assert len(session.calls) == n


def test_zenodo_and_osf(tmp_path):
    zenodo = {"metadata": {"title": "Fake essays", "description": "<p>Essays by <b>500</b> high school students.</p>",
                           "keywords": ["writing"]}, "files": [{"key": "essays.csv"}]}
    osf = {"data": {"attributes": {"title": "Fake survey", "description": "Survey of teachers in Japan."}}}
    fetcher, _ = _fetcher(tmp_path, {
        "https://zenodo.org/api/records/111": FakeResponse(data=zenodo, ctype="application/json"),
        "https://api.osf.io/v2/nodes/abcde/": FakeResponse(data=osf, ctype="application/json"),
    })
    z = fetcher.fetch("https://zenodo.org/records/111")
    assert z.kind == KIND_ZENODO and "500 high school students" in z.text and "essays.csv" in z.text
    o = fetcher.fetch("https://osf.io/abcde")
    assert o.kind == KIND_OSF and "teachers in Japan" in o.text


def test_non_text_file_is_not_read(tmp_path):
    fetcher, _ = _fetcher(tmp_path, {
        "https://example.org/data.zip": FakeResponse(text="PK....", ctype="application/zip"),
    })
    page = fetcher.fetch("https://example.org/data.zip")
    assert page.kind == KIND_HTML and page.text == "" and "文章ではないファイル" in page.error


def test_blocked_host_is_not_requested(tmp_path):
    fetcher, session = _fetcher(tmp_path, {})
    page = fetcher.fetch("https://dl.acm.org/doi/10.1145/123")
    assert page.text == "" and session.calls == []


def test_attach_pages_and_prompt_v2():
    item = MetaInput(title="Fake paper", datasets=["Fake data"], sentences=["We used Fake data."])
    attach_pages(item, [("D1", "https://github.com/example/repo", "README text " * 10), ("D2", "https://x.org", "")])
    assert len(item.pages) == 1 and item.pages[0][0] == "D1"
    text = load_meta_prompt("meta_v2").render_user(item)
    assert "[D1] https://github.com/example/repo" in text and "{{" not in text
    # meta_v1 にはページを差し込む場所がない（ページの効果を比べるため）
    assert "{{pages}}" not in load_meta_prompt("meta_v1").user_template
    json.dumps(item.pages)  # 保存できる形
