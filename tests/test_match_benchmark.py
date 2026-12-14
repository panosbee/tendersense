from backend.core.evaluation.benchmark import BenchmarkCase, evaluate


def test_metrics_and_sector_breakdown():
    cases = [
        BenchmarkCase("ict", "software", "licence", True),
        BenchmarkCase("ict", "software", "fuel", False),
        BenchmarkCase("construction", "works", "school", True),
        BenchmarkCase("construction", "works", "software", False),
    ]
    out = evaluate(cases, lambda c: c.label)
    assert out["n"] == 4
    assert out["overall"]["precision"] == 1.0
    assert out["overall"]["recall"] == 1.0
    assert set(out["by_sector"]) == {"ict", "construction"}


def test_weak_labels_are_counted():
    cases = [BenchmarkCase("energy", "fuel", "fuel", True, "weak_rule", needs_review=True)]
    out = evaluate(cases, lambda c: True)
    assert out["weak_labels"] == 1
    assert out["needs_review"] == 1
