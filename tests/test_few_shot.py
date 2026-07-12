import sqlglot

from index.few_shot import FEW_SHOT_TOP_K, load_few_shot


def test_top_k_is_single_source():
    assert FEW_SHOT_TOP_K == 3


def test_examples_load_with_input_and_output():
    ex = load_few_shot()
    assert len(ex) >= 15
    for e in ex:
        assert e["input"].strip() and e["output"].strip()


def test_every_example_is_a_single_valid_sqlite_select():
    for e in load_few_shot():
        parsed = [p for p in sqlglot.parse(e["output"], read="sqlite") if p is not None]
        assert len(parsed) == 1, f"not a single statement: {e['input']}"
        assert parsed[0].key in ("select", "union"), f"not a SELECT/UNION: {e['input']}"


def test_cjk_literal_preserved_in_examples():
    joined = "\n".join(e["output"] for e in load_few_shot())
    assert "台灣嘉碩科技股份有限公司" in joined  # CJK literal intact, no ascii strip
