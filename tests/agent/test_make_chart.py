from agent.nodes.make_chart import ChartConfig, make_chart


def test_make_chart_returns_the_drafted_config(make_fake_llm):
    fake_llm = make_fake_llm(
        ChartConfig(chart_type="bar", x="vendor_name", y="unit_price", title="Price by vendor")
    )

    state = {
        "question": "compare prices across vendors",
        "rows": [("VendorA", 12.5), ("VendorB", 9.9)],
    }

    result = make_chart(state, llm=fake_llm)

    assert result["chart_config"] == {
        "chart_type": "bar",
        "x": "vendor_name",
        "y": "unit_price",
        "title": "Price by vendor",
    }
    (entry,) = result["llm_calls"]
    assert entry["node"] == "make_chart"
    assert entry["model"] == "gemini-2.5-flash"
