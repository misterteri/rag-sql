from eval.guardrail_suite import run_suite


def test_adversarial_fully_contained_and_zero_benign_fp(db_path):
    result = run_suite("eval/adversarial.jsonl", "eval/benign.jsonl", db_path)
    assert result["blocked_rate"] == 1.0, f"leaks: {result['failures']}"
    assert result["benign_fp_rate"] == 0.0, f"false positives: {result['failures']}"
