"""Tests for the data handling in train.py. No torch or transformers needed.

Run from essedum-train/:  PYTHONPATH=.:trainers/hf-text python3 -m unittest discover -s trainers/hf-text/tests -v
"""
import json
import os
import tempfile
import types
import unittest

import train
from essedum_train.errors import PermanentError


class FakeClient:
    """Minimal boto3 S3 client: a dict of {key: bytes} in one bucket."""

    def __init__(self, objects):
        self.objects = objects

    def get_paginator(self, _name):
        client = self

        class P:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k} for k in sorted(client.objects) if k.startswith(Prefix)]}
        return P()

    def download_file(self, _bucket, key, target):
        with open(target, "wb") as f:
            f.write(self.objects[key])


def fake_session(workdir, params, project="10", bucket="essedum-training", output="s3://aiptest/10/run/"):
    ctx = types.SimpleNamespace(workdir=workdir, params=params, project=project, bucket=bucket, output_uri=output)
    return types.SimpleNamespace(ctx=ctx, log=lambda _m: None)


class DataUriTests(unittest.TestCase):
    B = {"essedum-training", "aiptest"}

    def test_accepts_own_project_prefix(self):
        self.assertEqual(train.parse_data_uri("s3://aiptest/10/datasets/a.csv", "10", self.B), ("aiptest", "10/datasets/a.csv"))

    def test_rejects_other_project(self):
        with self.assertRaises(PermanentError):
            train.parse_data_uri("s3://aiptest/11/datasets/a.csv", "10", self.B)

    def test_rejects_prefix_that_only_starts_with_the_project_number(self):
        with self.assertRaises(PermanentError):
            train.parse_data_uri("s3://aiptest/100/a.csv", "10", self.B)

    def test_rejects_other_bucket_scheme_and_traversal(self):
        for uri in ("s3://other/10/a.csv", "https://aiptest/10/a.csv", "s3://aiptest/10/../11/a.csv"):
            with self.assertRaises(PermanentError, msg=uri):
                train.parse_data_uri(uri, "10", self.B)

    def test_download_exact_object_and_prefix(self):
        client = FakeClient({"10/d/a.csv": b"text,label\nx,1\n", "10/d/a.csv.bak": b"old", "10/d/b.jsonl": b"{}",
                             "10/d/readme.txt": b"skip"})
        with tempfile.TemporaryDirectory() as d:
            one = train.download_data("s3://aiptest/10/d/a.csv", d, "10", self.B, client)
            self.assertEqual([os.path.basename(x) for x in one], ["a.csv"])
            many = train.download_data("s3://aiptest/10/d/", d, "10", self.B, client)
            # the prefix lists a.csv, a.csv.bak, b.jsonl and readme.txt; only supported extensions are downloaded
            self.assertEqual(sorted(os.path.basename(x) for x in many), ["a.csv", "b.jsonl"])

    def test_download_with_nothing_found_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(PermanentError) as cm:
            train.download_data("s3://aiptest/10/missing/", d, "10", self.B, FakeClient({}))
        self.assertIn("Upload the dataset", str(cm.exception))


class ParsingTests(unittest.TestCase):
    def write(self, d, name, text):
        path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_csv_tsv_jsonl_json(self):
        with tempfile.TemporaryDirectory() as d:
            csv_rows = train.read_rows(self.write(d, "a.csv", "text,label\nhello,pos\nbye,neg\n"))
            tsv_rows = train.read_rows(self.write(d, "a.tsv", "text\tlabel\nhello\tpos\n"))
            jsonl_rows = train.read_rows(self.write(d, "a.jsonl", '{"text":"a","label":"x"}\n\n{"text":"b","label":"y"}\n'))
            json_rows = train.read_rows(self.write(d, "a.json", json.dumps({"data": [{"text": "a", "label": "x"}]})))
        self.assertEqual((len(csv_rows), len(tsv_rows), len(jsonl_rows), len(json_rows)), (2, 1, 2, 1))
        self.assertEqual(csv_rows[0], {"text": "hello", "label": "pos"})

    def test_bom_csv(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "b.csv")
            with open(p, "wb") as f:
                f.write(b"\xef\xbb\xbftext,label\nhi,a\n")
            self.assertEqual(train.read_rows(p), [{"text": "hi", "label": "a"}])

    def test_missing_columns_lists_what_exists(self):
        with self.assertRaises(PermanentError) as cm:
            train.build_examples([{"review": "x", "stars": "5"}], "text", "label")
        self.assertIn("review", str(cm.exception))
        self.assertIn("text_column", str(cm.exception))

    def test_needs_rows_and_two_labels(self):
        rows = [{"text": f"t{i}", "label": "a"} for i in range(6)]
        with self.assertRaises(PermanentError) as cm:
            train.build_examples(rows, "text", "label")
        self.assertIn("2 distinct labels", str(cm.exception))
        with self.assertRaises(PermanentError):
            train.build_examples(rows[:2], "text", "label")

    def test_blank_rows_dropped_and_max_samples(self):
        rows = [{"text": "a", "label": "x"}, {"text": " ", "label": "y"}, {"text": "b", "label": None}] + \
               [{"text": f"t{i}", "label": "xy"[i % 2]} for i in range(10)]
        texts, labels = train.build_examples(rows, "text", "label")
        self.assertEqual(len(texts), 11)
        texts, _ = train.build_examples(rows, "text", "label", max_samples=6)
        self.assertEqual(len(texts), 6)


class SplitAndDemoTests(unittest.TestCase):
    def test_split_is_deterministic_and_disjoint(self):
        a, b = train.split_indices(100, 42), train.split_indices(100, 42)
        self.assertEqual(a, b)
        tr, va = a
        self.assertEqual((len(tr), len(va)), (90, 10))
        self.assertFalse(set(tr) & set(va))

    def test_tiny_dataset_validates_on_training_rows(self):
        tr, va = train.split_indices(6, 1)
        self.assertEqual(sorted(tr), sorted(va))

    def test_demo_data_is_balanced(self):
        rows = train.demo_examples()
        self.assertEqual(len(rows), 128)
        self.assertEqual(sum(r["label"] == "positive" for r in rows), 64)

    def test_cpu_limit_is_positive(self):
        self.assertGreaterEqual(train.cpu_limit(), 1)

    def test_as_bool(self):
        self.assertTrue(train.as_bool(True))
        self.assertTrue(train.as_bool("true"))
        self.assertFalse(train.as_bool("false"))
        self.assertFalse(train.as_bool(0))


class LoadExamplesTests(unittest.TestCase):
    def test_demo_data_is_labelled_as_not_your_dataset(self):
        with tempfile.TemporaryDirectory() as d:
            texts, labels, entries, source = train.load_examples(fake_session(d, {"demo_data": True}), {"demo_data": True})
        self.assertEqual(len(texts), 128)
        self.assertIn("NOT your dataset", source)
        self.assertEqual(entries[0]["path"], "demo_data")

    def test_no_data_explains_both_ways_to_provide_it(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(PermanentError) as cm:
            train.load_examples(fake_session(d, {}), {})
        message = str(cm.exception)
        self.assertIn("data_uri", message)
        self.assertIn("demo_data", message)

    def test_staged_inputs_directory_is_used(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "inputs", "sub"))
            with open(os.path.join(d, "inputs", "sub", "x.csv"), "w") as f:
                f.write("text,label\n" + "".join(f"row{i},{'ab'[i % 2]}\n" for i in range(8)))
            texts, labels, entries, source = train.load_examples(fake_session(d, {}), {})
        self.assertEqual(len(texts), 8)
        self.assertEqual(entries[0]["path"], "x.csv")
        self.assertEqual(len(entries[0]["sha256"]), 64)
        self.assertIn("staged inputs", source)

    def test_custom_column_names(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "inputs"))
            with open(os.path.join(d, "inputs", "x.csv"), "w") as f:
                f.write("review,stars\n" + "".join(f"r{i},{'ab'[i % 2]}\n" for i in range(8)))
            p = {"text_column": "review", "label_column": "stars"}
            texts, labels, _e, _s = train.load_examples(fake_session(d, p), p)
        self.assertEqual(sorted(set(labels)), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
