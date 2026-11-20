"""データセットのページ（説明書・README・保管サイトの説明文）の文章を取得する（メタデータの判定 meta_v2 用）。

論文に書かれていないメタデータ（国・人数・集めた年など）は、データセットのページや説明書に書かれていることが多い。
そこで、AIが論文から挙げたデータセットのURLについて、次の方法で説明の文章を取得する。

    GitHub   … README（フォルダのURLなら、そのフォルダの README、なければリポジトリの README）
    Zenodo   … 公式のAPIで、題名・説明文・キーワード・ファイル名
    OSF      … 公式のAPIで、題名・説明文
    そのほか … ページの文字（HTML のタグを除く）

    ・相手のサーバーに負担をかけないよう、1件ずつ間をあけて取得し、結果は data/cache/pages/ に保存して二度取得しない
    ・自動の取得が禁止されているサイト（ACM）は取得しない
    ・使うのは、AIが論文から挙げたURLだけ（先生のデータセットのURLは使わない）
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path

import requests

USER_AGENT = "paper-data-finder/0.1 (graduation research prototype)"
BLOCKED_HOSTS = ("dl.acm.org",)
MAX_PAGE_CHARS = 6000  # 1つのページから渡す文字数の上限
MAX_DOWNLOAD_BYTES = 2_000_000  # ふつうのページを読むときの上限（大きすぎるページの途中で止める）
INTERVAL = 1.0  # 取得の間隔（秒）

KIND_GITHUB, KIND_ZENODO, KIND_OSF, KIND_HTML = "GitHub", "Zenodo", "OSF", "ページ"


@dataclass
class PageText:
    url: str
    kind: str  # GitHub / Zenodo / OSF / ページ
    text: str  # 取得できなければ空
    error: str = ""


class _TextExtractor(HTMLParser):
    """HTML から、表示される文字だけを取り出す（script・style などは除く）。"""

    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0
        self.title = ""
        self.descriptions: list[str] = []  # <meta name="description"> などの説明文
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            a = dict(attrs)
            if (a.get("name") or a.get("property") or "").lower() in ("description", "og:description", "twitter:description"):
                if a.get("content") and a["content"] not in self.descriptions:
                    self.descriptions.append(a["content"])
            return
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self._skip += 1
        elif tag in ("p", "br", "li", "div", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if not self._skip:
            self.parts.append(data)


MIN_BODY_CHARS = 200  # 本文の文字がこれより少ないページ（JavaScript で表示するページなど）は、説明文も使う


def html_to_text(html: str) -> str:
    """HTML から表示される文字を取り出す。本文がほとんどないページ（Kaggle など JavaScript で表示するページ）では、
    ページの題名と説明文（<meta name="description"> など）を先頭に付ける。"""
    parser = _TextExtractor()
    parser.feed(html or "")
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if len(text) < MIN_BODY_CHARS:
        head = [parser.title.strip()] + parser.descriptions
        text = "\n".join([h.strip() for h in head if h and h.strip()] + ([text] if text else []))
    return text


def _host(url: str) -> str:
    return url.split("//", 1)[-1].split("/", 1)[0].lower().removeprefix("www.")


def github_readme_urls(url: str) -> list[str]:
    """GitHub のURLから、README を取りに行く候補のURL（raw.githubusercontent.com）を作る。"""
    m = re.match(r"https?://(?:www\.)?github\.com/([^/]+)/([^/#?]+)(?:/(?:tree|blob)/([^/]+)(/[^#?]*)?)?", url)
    if not m:
        return []
    owner, repo, branch, path = m.group(1), m.group(2).removesuffix(".git"), m.group(3) or "HEAD", (m.group(4) or "")
    folders = []
    if path.strip("/"):
        folder = path.strip("/")
        if re.search(r"\.\w{1,5}$", folder):  # ファイルのURLなら、その親のフォルダ
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""
        if folder:
            folders.append(folder + "/")
    folders.append("")
    names = ("README.md", "readme.md", "README.rst", "README.txt", "README")
    return [f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{f}{n}" for f in folders for n in names]


def zenodo_record_id(url: str) -> str | None:
    m = re.search(r"zenodo\.org/(?:records?|deposit)/(\d+)", url) or re.search(r"10\.5281/zenodo\.(\d+)", url)
    return m.group(1) if m else None


def osf_node_id(url: str) -> str | None:
    m = re.match(r"https?://(?:www\.)?osf\.io/([a-z0-9]{5})(?:/|$)", url, re.IGNORECASE)
    if not m:
        m = re.search(r"10\.17605/osf\.io/([a-z0-9]{5})", url, re.IGNORECASE)
    return m.group(1).lower() if m else None


class PageFetcher:
    def __init__(self, cache_dir: str | Path = "data/cache/pages", session: requests.Session | None = None,
                 sleep=time.sleep, interval: float = INTERVAL):
        self.cache_dir = Path(cache_dir)
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", USER_AGENT)
        self._sleep = sleep
        self.interval = interval
        self._last = 0.0
        self.requests = 0  # 実際に問い合わせた回数（保存した結果を使った分は数えない）

    def _get(self, url: str, **kwargs) -> requests.Response:
        wait = self.interval - (time.monotonic() - self._last)
        if wait > 0:
            self._sleep(wait)
        self._last = time.monotonic()
        self.requests += 1
        return self.session.get(url, timeout=(10, 30), **kwargs)

    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / f"{hashlib.sha256(url.encode('utf-8')).hexdigest()[:40]}.json"

    def fetch(self, url: str) -> PageText:
        url = url if "://" in url else f"https://{url}"
        cache = self._cache_path(url)
        if cache.exists():
            return PageText(**json.loads(cache.read_text(encoding="utf-8")))
        page = self._fetch_uncached(url)
        page.text = page.text[:MAX_PAGE_CHARS]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(asdict(page), ensure_ascii=False), encoding="utf-8")
        return page

    def _fetch_uncached(self, url: str) -> PageText:
        host = _host(url)
        if any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS):
            return PageText(url, KIND_HTML, "", "自動の取得が禁止されているサイト")
        try:
            if host == "github.com":
                for raw in github_readme_urls(url):
                    r = self._get(raw)
                    if r.status_code == 200 and r.text.strip():
                        return PageText(url, KIND_GITHUB, r.text)
                return PageText(url, KIND_GITHUB, "", "README が見つからない")
            if (rid := zenodo_record_id(url)) is not None:
                r = self._get(f"https://zenodo.org/api/records/{rid}")
                if r.status_code != 200:
                    return PageText(url, KIND_ZENODO, "", f"HTTP {r.status_code}")
                data = r.json()
                meta = data.get("metadata", {})
                files = [f.get("key", "") for f in data.get("files", [])]
                text = "\n".join(filter(None, [
                    meta.get("title", ""), html_to_text(meta.get("description", "")),
                    "Keywords: " + ", ".join(meta.get("keywords", [])) if meta.get("keywords") else "",
                    "Files: " + ", ".join(files) if files else ""]))
                return PageText(url, KIND_ZENODO, text)
            if (nid := osf_node_id(url)) is not None:
                r = self._get(f"https://api.osf.io/v2/nodes/{nid}/")
                if r.status_code != 200:
                    return PageText(url, KIND_OSF, "", f"HTTP {r.status_code}")
                attrs = r.json().get("data", {}).get("attributes", {})
                return PageText(url, KIND_OSF, "\n".join(filter(None, [attrs.get("title", ""), attrs.get("description", "")])))
            # データのファイル（zip など）を直接指すリンクもあるので、まず種類だけを確かめ、文章でなければ本体を読まない
            r = self._get(url, stream=True)
            try:
                if r.status_code != 200:
                    return PageText(url, KIND_HTML, "", f"HTTP {r.status_code}")
                ctype = r.headers.get("Content-Type", "")
                if "html" not in ctype and not ctype.startswith("text/"):
                    return PageText(url, KIND_HTML, "", f"文章ではないファイル（{ctype or '種類不明'}）")
                body = r.raw.read(MAX_DOWNLOAD_BYTES, decode_content=True).decode(r.encoding or "utf-8", errors="replace")
                text = html_to_text(body) if "html" in ctype else body
                if len(text.strip()) < 30:
                    return PageText(url, KIND_HTML, "", "文章を取り出せない（JavaScript で表示するページなど）")
                return PageText(url, KIND_HTML, text)
            finally:
                r.close()
        except (requests.RequestException, ValueError) as e:
            return PageText(url, KIND_HTML, "", f"取得に失敗（{type(e).__name__}）")
