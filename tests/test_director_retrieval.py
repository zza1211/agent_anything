"""Unit tests for the offline synthetic retrieval tool."""

import copy
import itertools
import json
import re
import sys
import unittest
from pathlib import Path
from types import MappingProxyType

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director import retrieval  # noqa: E402


def config(tokenizer, expansion, title_weight):
    return {
        "tokenizer": tokenizer,
        "expansion": expansion,
        "title_weight": title_weight,
    }


BASELINE = config("char_bigram", "none", 1)
IMPROVED = config("char_bigram", "synonyms", 1)
IMPROVED_HYBRID = config("hybrid", "synonyms", 1)
DEGRADED_DOMAIN = config("domain_word", "none", 1)
DEGRADED_TITLE = config("hybrid", "none", 3)
CROSS_SPLIT_TRADEOFF = config("domain_word", "synonyms", 3)
OVER_WEIGHTED_TITLE = config("char_bigram", "synonyms", 3)
ALL_CONFIGS = tuple(
    config(tokenizer, expansion, title_weight)
    for tokenizer, expansion, title_weight in itertools.product(
        ("char_bigram", "domain_word", "hybrid"),
        ("none", "synonyms"),
        (1, 3),
    )
)


class SpecTests(unittest.TestCase):
    def test_spec_is_complete_json_data_with_a_small_bounded_space(self):
        spec = retrieval.SPEC
        self.assertIs(type(spec), dict)
        self.assertEqual(
            set(spec),
            {"name", "description", "space", "baseline", "metric", "direction"},
        )
        self.assertIs(type(spec["name"]), str)
        self.assertTrue(spec["name"])
        self.assertIs(type(spec["description"]), str)
        self.assertIn("合成", spec["description"])
        self.assertIn("虚构", spec["description"])
        self.assertEqual(spec["direction"], "max")
        self.assertIn("Top-1", spec["metric"])
        self.assertIn("hits/total", spec["metric"])

        encoded = json.dumps(spec, ensure_ascii=False)
        self.assertEqual(json.loads(encoded), spec)

        space = spec["space"]
        self.assertIs(type(space), dict)
        self.assertGreater(len(space), 0)
        self.assertLessEqual(len(space), 3)
        for name, values in space.items():
            self.assertIs(type(values), list)
            self.assertGreater(len(values), 0)
            self.assertEqual(len(values), len(set(values)))
            self.assertIn(name, spec["description"])
            json.dumps(values)
        combinations = list(itertools.product(*space.values()))
        self.assertLessEqual(len(combinations), 24)

        baseline = spec["baseline"]
        self.assertIs(type(baseline), dict)
        self.assertEqual(set(baseline), set(space))
        for name, value in baseline.items():
            self.assertIn(value, space[name])
        self.assertIn(tuple(baseline[name] for name in space), combinations)

    def test_description_states_every_parameter_range_and_split(self):
        description = retrieval.SPEC["description"]
        for value in ("char_bigram", "domain_word", "hybrid", "none", "synonyms"):
            self.assertIn(value, description)
        for value in ("1", "3", "dev", "confirm"):
            self.assertIn(value, description)
        self.assertIn("标题", description)
        self.assertIn("同义", description)
        self.assertIn("不调用模型、网络或真实文档", description)

    def test_dev_queries_and_confirm_queries_are_disjoint_and_large_enough(self):
        dev = retrieval._DEV_QUERIES
        confirm = retrieval._CONFIRM_QUERIES
        self.assertGreaterEqual(len(dev), 12)
        self.assertGreaterEqual(len(confirm), 12)
        self.assertTrue(set(q.text for q in dev).isdisjoint(q.text for q in confirm))
        self.assertTrue(set(q.target for q in dev).isdisjoint(q.target for q in confirm))

        documents = retrieval._DOCUMENTS
        identifiers = [document.identifier for document in documents]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertTrue(all(document.title and document.body for document in documents))
        for query in dev + confirm:
            self.assertTrue(query.text)
            self.assertIn(query.target, identifiers)


class ResultContractTests(unittest.TestCase):
    def assert_contract(self, result, query_count):
        self.assertIs(type(result), dict)
        self.assertEqual(set(result), {"score", "hits", "total", "evidence"})
        self.assertIs(type(result["score"]), float)
        self.assertIs(type(result["hits"]), int)
        self.assertIs(type(result["total"]), int)
        self.assertIs(type(result["evidence"]), str)
        self.assertEqual(result["total"], query_count)
        self.assertGreaterEqual(result["hits"], 0)
        self.assertLessEqual(result["hits"], result["total"])
        self.assertEqual(result["score"], result["hits"] / result["total"])
        self.assertGreaterEqual(result["score"], 0.0)
        self.assertLessEqual(result["score"], 1.0)
        self.assertGreater(len(result["evidence"]), 0)
        self.assertLessEqual(len(result["evidence"]), 100)
        self.assertIsNotNone(re.search(r"[\u4e00-\u9fff]", result["evidence"]))

    def test_all_configurations_and_both_splits_satisfy_result_contract(self):
        for candidate in ALL_CONFIGS:
            for split, query_count in (
                ("dev", len(retrieval._DEV_QUERIES)),
                ("confirm", len(retrieval._CONFIRM_QUERIES)),
            ):
                with self.subTest(params=candidate, split=split):
                    self.assert_contract(retrieval.evaluate(candidate, split), query_count)

    def test_evidence_does_not_expose_queries_targets_or_titles(self):
        for candidate in (BASELINE, IMPROVED, DEGRADED_DOMAIN, CROSS_SPLIT_TRADEOFF):
            for split, queries in (
                ("dev", retrieval._DEV_QUERIES),
                ("confirm", retrieval._CONFIRM_QUERIES),
            ):
                evidence = retrieval.evaluate(candidate, split)["evidence"]
                for query in queries:
                    self.assertNotIn(query.text, evidence)
                for document in retrieval._DOCUMENTS:
                    self.assertNotIn(document.identifier, evidence)
                    self.assertNotIn(document.title, evidence)

    def test_scores_recompute_from_actual_top_one_ranking(self):
        for candidate in (
            BASELINE,
            IMPROVED,
            DEGRADED_DOMAIN,
            CROSS_SPLIT_TRADEOFF,
        ):
            for split, queries in (
                ("dev", retrieval._DEV_QUERIES),
                ("confirm", retrieval._CONFIRM_QUERIES),
            ):
                with self.subTest(params=candidate, split=split):
                    hits = 0
                    for query in queries:
                        ranked = retrieval._rank(query.text, **candidate)
                        self.assertEqual(len(ranked), 1)
                        hits += query.target in ranked
                    result = retrieval.evaluate(candidate, split)
                    self.assertEqual(result["hits"], hits)
                    self.assertEqual(result["total"], len(queries))
                    self.assertEqual(result["score"], hits / len(queries))


class ValidationTests(unittest.TestCase):
    def assert_value_error(self, params, split):
        with self.assertRaises(ValueError):
            retrieval.evaluate(params, split)

    def test_only_dev_and_confirm_strings_are_accepted(self):
        for split in ("train", "test", "DEV", "confirm ", " dev", "", None, True, 1, [], {"split": "dev"}):
            with self.subTest(split=split):
                self.assert_value_error(dict(BASELINE), split)

    def test_params_must_be_a_plain_dict_with_exact_keys(self):
        for params in (
            None,
            [],
            (),
            "baseline",
            1,
            True,
            set(),
            MappingProxyType(dict(BASELINE)),
        ):
            with self.subTest(params=params):
                self.assert_value_error(params, "dev")

        for params in (
            {},
            {"tokenizer": "char_bigram", "expansion": "none"},
            {"tokenizer": "char_bigram", "title_weight": 1},
            {"expansion": "none", "title_weight": 1},
            dict(BASELINE, extra=1),
            {"tokenizer": "char_bigram", "expansion": "none", "weight": 1},
        ):
            with self.subTest(params=params):
                self.assert_value_error(params, "dev")

    def test_parameter_values_are_checked_including_bool_and_unhashables(self):
        invalid_values = (
            ("tokenizer", "char"),
            ("tokenizer", "CHAR_BIGRAM"),
            ("tokenizer", "hybrid "),
            ("tokenizer", None),
            ("tokenizer", 1),
            ("tokenizer", True),
            ("tokenizer", ["hybrid"]),
            ("expansion", "on"),
            ("expansion", "none "),
            ("expansion", None),
            ("expansion", False),
            ("expansion", 0),
            ("expansion", ["none"]),
            ("title_weight", True),
            ("title_weight", False),
            ("title_weight", 1.0),
            ("title_weight", "1"),
            ("title_weight", 0),
            ("title_weight", 2),
            ("title_weight", 5),
            ("title_weight", None),
            ("title_weight", [1]),
        )
        for name, value in invalid_values:
            with self.subTest(name=name, value=value):
                candidate = dict(BASELINE)
                candidate[name] = value
                self.assert_value_error(candidate, "dev")
                self.assert_value_error(candidate, "confirm")

    def test_invalid_calls_do_not_change_later_valid_results(self):
        expected = retrieval.evaluate(BASELINE, "dev")
        self.assert_value_error(dict(BASELINE), "holdout")
        self.assert_value_error(dict(BASELINE, title_weight=True), "dev")
        self.assert_value_error({"tokenizer": "hybrid"}, "confirm")
        self.assertEqual(retrieval.evaluate(BASELINE, "dev"), expected)


class RetrievalEffectsTests(unittest.TestCase):
    def test_improvements_are_strict_on_both_dev_and_confirm(self):
        for candidate in (IMPROVED, IMPROVED_HYBRID):
            for split in ("dev", "confirm"):
                with self.subTest(params=candidate, split=split):
                    baseline = retrieval.evaluate(BASELINE, split)
                    improved = retrieval.evaluate(candidate, split)
                    self.assertGreater(improved["hits"], baseline["hits"])
                    self.assertGreater(improved["score"], baseline["score"])

    def test_degradations_are_strict_on_both_dev_and_confirm(self):
        for candidate in (DEGRADED_DOMAIN, DEGRADED_TITLE):
            for split in ("dev", "confirm"):
                with self.subTest(params=candidate, split=split):
                    baseline = retrieval.evaluate(BASELINE, split)
                    degraded = retrieval.evaluate(candidate, split)
                    self.assertLess(degraded["hits"], baseline["hits"])
                    self.assertLess(degraded["score"], baseline["score"])

    def test_one_configuration_trades_dev_gain_for_confirm_loss(self):
        baseline_dev = retrieval.evaluate(BASELINE, "dev")
        baseline_confirm = retrieval.evaluate(BASELINE, "confirm")
        tradeoff_dev = retrieval.evaluate(CROSS_SPLIT_TRADEOFF, "dev")
        tradeoff_confirm = retrieval.evaluate(CROSS_SPLIT_TRADEOFF, "confirm")
        self.assertGreater(tradeoff_dev["hits"], baseline_dev["hits"])
        self.assertLess(tradeoff_confirm["hits"], baseline_confirm["hits"])
        self.assertGreater(tradeoff_dev["score"], baseline_dev["score"])
        self.assertLess(tradeoff_confirm["score"], baseline_confirm["score"])

    def test_title_weight_can_undo_a_synonym_improvement(self):
        equal_weight = retrieval.evaluate(IMPROVED, "dev")
        tripled_weight = retrieval.evaluate(OVER_WEIGHTED_TITLE, "dev")
        self.assertLess(tripled_weight["hits"], equal_weight["hits"])
        equal_confirm = retrieval.evaluate(IMPROVED, "confirm")
        tripled_confirm = retrieval.evaluate(OVER_WEIGHTED_TITLE, "confirm")
        self.assertEqual(tripled_confirm["hits"], equal_confirm["hits"])
        self.assertEqual(tripled_confirm["score"], equal_confirm["score"])

    def test_measured_effect_not_a_single_constant(self):
        baseline_dev = retrieval.evaluate(BASELINE, "dev")["hits"]
        baseline_confirm = retrieval.evaluate(BASELINE, "confirm")["hits"]
        observations = {
            (
                retrieval.evaluate(candidate, "dev")["hits"],
                retrieval.evaluate(candidate, "confirm")["hits"],
            )
            for candidate in ALL_CONFIGS
        }
        self.assertGreater(len(observations), 1)
        self.assertTrue(any(dev > baseline_dev for dev, _ in observations))
        self.assertTrue(any(dev < baseline_dev for dev, _ in observations))
        self.assertTrue(any(confirm > baseline_confirm for _, confirm in observations))
        self.assertTrue(any(confirm < baseline_confirm for _, confirm in observations))

    def test_zero_match_boundary_is_safe_and_uses_stable_identifier_order(self):
        for tokenizer in ("char_bigram", "domain_word", "hybrid"):
            with self.subTest(tokenizer=tokenizer):
                self.assertEqual(
                    retrieval._rank(
                        "",
                        tokenizer=tokenizer,
                        expansion="none",
                        title_weight=1,
                    ),
                    ("C01",),
                )


class RepeatabilityTests(unittest.TestCase):
    def test_repeated_and_reordered_calls_return_equal_fresh_results(self):
        for candidate in (BASELINE, IMPROVED, DEGRADED_DOMAIN, CROSS_SPLIT_TRADEOFF):
            reordered = {name: candidate[name] for name in reversed(tuple(candidate))}
            for split in ("dev", "confirm"):
                with self.subTest(params=candidate, split=split):
                    first = retrieval.evaluate(candidate, split)
                    second = retrieval.evaluate(reordered, split)
                    third = retrieval.evaluate(candidate, split)
                    self.assertEqual(first, second)
                    self.assertEqual(first, third)
                    self.assertIsNot(first, third)

    def test_evaluate_does_not_mutate_params_or_share_mutable_results(self):
        candidate = dict(BASELINE)
        original_params = copy.deepcopy(candidate)
        first = retrieval.evaluate(candidate, "dev")
        expected = copy.deepcopy(first)
        self.assertEqual(candidate, original_params)
        self.assertIsNot(first, expected)

        first["score"] = -1.0
        first["hits"] = -1
        first["evidence"] = "篡改"
        second = retrieval.evaluate(candidate, "confirm")
        third = retrieval.evaluate(candidate, "dev")
        self.assertEqual(candidate, original_params)
        self.assertEqual(third, expected)
        self.assertNotEqual(second, first)


if __name__ == "__main__":
    unittest.main()
