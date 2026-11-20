"""データセットの元の論文を見つける部品（research/dataset_origin.py）と、参考文献の取得のテスト。値はすべて架空のもの。"""

from research.dataset_origin import find_original, is_specific_name
from research.meta_judge import load_meta_prompt
from research.metadata_input import MetaInput
from research.semantic_scholar import SemanticScholarClient

REFS = [
    {"contexts": ["We use the Fraction Logs dataset [3] collected from middle schools."],
     "citedPaper": {"paperId": "p3", "title": "A tutoring system study"}},
    {"contexts": ["Knowledge tracing models [4] are popular."],
     "citedPaper": {"paperId": "p4", "title": "Deep knowledge tracing"}},
    {"contexts": [], "citedPaper": {"paperId": "p5", "title": "EssayBank: a corpus of student essays"}},
]


def test_specific_names_only():
    assert is_specific_name("Fraction Logs")
    assert is_specific_name("EssayBank")
    assert not is_specific_name("the study's data set")
    assert not is_specific_name("interaction logs")


def test_find_original_by_context_and_title():
    assert find_original("Fraction Logs", REFS)["paperId"] == "p3"
    # 引用している文がなくても、題名に名前があれば見つける
    assert find_original("EssayBank", REFS)["paperId"] == "p5"
    assert find_original("Unknown Corpus", REFS) is None
    assert find_original("the study's data set", REFS) is None
    # 自分自身（分析した論文）は除く
    assert find_original("Fraction Logs", REFS, exclude_ids=("p3",)) is None


class _Resp:
    def __init__(self, status, data):
        self.status_code, self._data, self.headers, self.text = status, data, {}, ""

    def json(self):
        return self._data


class _Session:
    def __init__(self):
        self.headers, self.calls = {}, []

    def request(self, method, url, **kwargs):
        self.calls.append(url)
        return _Resp(200, {"data": REFS + [{"contexts": [], "citedPaper": None}]})


def test_get_references_is_cached(tmp_path):
    session = _Session()
    client = SemanticScholarClient(api_key="", cache_dir=tmp_path, session=session, sleep=lambda s: None)
    refs = client.get_references("paper1")
    assert len(refs) == 3 and refs[0]["citedPaper"]["paperId"] == "p3"  # 論文情報のない参考文献は除く
    assert client.get_references("paper1") == refs
    assert len(session.calls) == 1  # 2回目は保存した結果を使う


def test_meta_v3_prompt_renders_originals():
    item = MetaInput(title="Fake paper", datasets=["Fraction Logs"], sentences=["We used Fraction Logs."])
    item.originals = [("D1", "A tutoring system study", ["Data came from 812 students in Ohio in 2018."])]
    text = load_meta_prompt("meta_v3").render_user(item)
    assert "[D1] A tutoring system study" in text and "812 students in Ohio" in text and "{{" not in text
    # v2 には元の論文を差し込む場所がない（元の論文の効果を比べるため）
    assert "{{originals}}" not in load_meta_prompt("meta_v2").user_template
