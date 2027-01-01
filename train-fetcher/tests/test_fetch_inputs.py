"""Tests for fetch_inputs. Standard library only, with a fake S3 client:
    cd train-fetcher && python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import fetch_inputs as F  # noqa: E402

BUCKET = "essedum-training"
PROJECT = "42"


class FakeS3:
    def __init__(self, objects):
        self.objects = objects  # {key: bytes}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, Bucket, Prefix):
        assert Bucket == BUCKET
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        yield {"Contents": [{"Key": k} for k in keys]} if keys else {}

    def download_file(self, Bucket, Key, Filename):
        with open(Filename, "wb") as f:
            f.write(self.objects[Key])


class FetchInputsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"ESSEDUM_STORAGE_BUCKET": BUCKET, "ESSEDUM_PROJECT": PROJECT, "ESSEDUM_WORKDIR": self.tmp.name}

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, uri, objects):
        return F.main({**self.env, "ESSEDUM_INPUT_URI": uri}, client=FakeS3(objects))

    def test_no_input_uri_is_a_noop(self):
        self.assertEqual(F.main({**self.env, "ESSEDUM_INPUT_URI": ""}, client=FakeS3({})), F.EXIT_OK)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "inputs")))

    def test_copies_objects_under_prefix_keeping_relative_paths(self):
        objects = {f"{PROJECT}/datasets/imdb/v3/train.csv": b"a", f"{PROJECT}/datasets/imdb/v3/sub/test.csv": b"b",
                   f"{PROJECT}/other/ignored.txt": b"c"}
        rc = self.run_with(f"s3://{BUCKET}/{PROJECT}/datasets/imdb/v3/", objects)
        self.assertEqual(rc, F.EXIT_OK)
        inputs = os.path.join(self.tmp.name, "inputs")
        with open(os.path.join(inputs, "train.csv"), "rb") as f:
            self.assertEqual(f.read(), b"a")
        with open(os.path.join(inputs, "sub", "test.csv"), "rb") as f:
            self.assertEqual(f.read(), b"b")
        self.assertFalse(os.path.exists(os.path.join(inputs, "ignored.txt")))

    def test_prefix_without_trailing_slash_does_not_match_sibling_prefix(self):
        objects = {f"{PROJECT}/ds/v1/a.bin": b"a", f"{PROJECT}/ds/v10/b.bin": b"b"}
        self.assertEqual(self.run_with(f"s3://{BUCKET}/{PROJECT}/ds/v1", objects), F.EXIT_OK)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "inputs", "a.bin")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "inputs", "b.bin")))

    def test_empty_prefix_is_permanent(self):
        self.assertEqual(self.run_with(f"s3://{BUCKET}/{PROJECT}/missing/", {}), F.EXIT_PERMANENT)

    def test_rejects_other_bucket_and_other_project(self):
        self.assertEqual(self.run_with(f"s3://other-bucket/{PROJECT}/x/", {}), F.EXIT_PERMANENT)
        self.assertEqual(self.run_with(f"s3://{BUCKET}/99/x/", {}), F.EXIT_PERMANENT)

    def test_rejects_non_s3_uri(self):
        self.assertEqual(self.run_with("https://example.com/x", {}), F.EXIT_PERMANENT)

    def test_storage_error_is_retryable(self):
        class Broken(FakeS3):
            def paginate(self, Bucket, Prefix):
                raise OSError("connection reset")
        rc = F.main({**self.env, "ESSEDUM_INPUT_URI": f"s3://{BUCKET}/{PROJECT}/x/"}, client=Broken({}))
        self.assertEqual(rc, F.EXIT_RETRYABLE)

    def test_key_that_escapes_inputs_is_permanent(self):
        rc = self.run_with(f"s3://{BUCKET}/{PROJECT}/x/", {f"{PROJECT}/x/../../evil": b"e"})
        self.assertEqual(rc, F.EXIT_PERMANENT)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "evil")))


if __name__ == "__main__":
    unittest.main()
