import unittest
from validation import parse_input
from handler import process_input

class FakeModel:
    def predict(self, pairs, *, batch_size, convert_to_numpy, show_progress_bar):
        assert batch_size == 16
        assert convert_to_numpy is True
        assert show_progress_bar is False
        return [0.75 if "σχετικό" in passage else 0.25 for _, passage in pairs]

class TestWorker(unittest.TestCase):
    def test_scores_order(self):
        pairs = [["query", "σχετικό"], ["query", "άλλο"]]
        res = process_input({"pairs": pairs, "request_id": "abc"}, predictor=FakeModel())
        self.assertEqual(res["scores"], [0.75, 0.25])
        self.assertEqual((res["batch_size"], res["max_length"], res["dtype"]), (16, 1024, "float32"))
        self.assertEqual(res["request_id"], "abc")

    def test_bad_pair(self):
        with self.assertRaises(ValueError):
            parse_input({"pairs": [["query"]]})

    def test_pair_limit(self):
        with self.assertRaises(ValueError):
            parse_input({"pairs": [["a", "b"]] * 201})

    def test_settings_cannot_be_overridden_by_client(self):
        with self.assertRaises(ValueError):
            parse_input({"pairs": [["a", "b"]], "max_length": 512})

class TestParity(unittest.TestCase):
    def test_tiny_drift(self):
        from scripts.check_parity import compare
        cpu = {"model": "BAAI/bge-reranker-v2-m3", "max_length": 1024,
               "batch_size": 16, "dtype": "float32",
               "pairs": [["q", "a"], ["q", "b"]], "scores": [0.1, 0.9]}
        gpu = {**cpu, "scores": [0.10001, 0.90001]}
        self.assertTrue(compare(cpu, gpu)["pass"])
        gpu2 = {**cpu, "scores": [0.9, 0.1]}
        self.assertFalse(compare(cpu, gpu2)["pass"])
        self.assertEqual(compare(cpu, gpu2)["meaningful_rank_inversions"], 1)

if __name__ == "__main__":
    unittest.main()
