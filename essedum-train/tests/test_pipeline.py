import contextlib
import io
import json
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from essedum_train import pipeline
from essedum_train.run import run
from essedum_train.storage import LocalStorage
from test_sdk import make_ctx


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "code").mkdir()
        self.env = patch.dict(os.environ, {"ESSEDUM_WORKDIR": str(self.root), "ESSEDUM_RESUME_FROM": "",
                                           "ESSEDUM_PARAMS": '{"epochs":2}'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_plain_script_reads_parameters_and_real_dataset_and_imports_sibling(self):
        (self.root / "inputs").mkdir()
        dataset = self.root / "inputs" / "data.json"
        dataset.write_text('[{"value":7}]')
        (self.root / "code" / "helper.py").write_text("FACTOR = 3\n")
        (self.root / "code" / "train.py").write_text(
            "import json, os\nfrom helper import FACTOR\n"
            "from pathlib import Path\n"
            "data = json.loads(Path(os.environ['ESSEDUM_DATASET_PATH']).read_text())\n"
            "Path('result.json').write_text(json.dumps({'trained': data[0]['value'] * FACTOR,"
            "'epochs': json.loads(os.environ['ESSEDUM_PARAMS'])['epochs']}))\n")
        with patch.dict(os.environ, {"ESSEDUM_DATASET_PATH": str(dataset)}):
            self.assertEqual(pipeline.main(["SCRIPT", "train.py"]), 0)
        self.assertEqual(json.loads((self.root / "code" / "result.json").read_text()), {"trained": 21, "epochs": 2})
        sys.modules.pop("helper", None)

    def test_script_exit_codes_and_missing_or_escaping_entrypoints(self):
        (self.root / "code" / "train.py").write_text("raise SystemExit(42)\n")
        self.assertEqual(pipeline.main(["SCRIPT", "train.py"]), 42)
        self.assertEqual(pipeline.main(["SCRIPT", "../train.py"]), 42)
        self.assertEqual(pipeline.main(["SDK", "missing.py:main"]), 42)
        with patch.dict(os.environ, {"ESSEDUM_RESUME_FROM": "s3://bucket/checkpoint/"}):
            self.assertEqual(pipeline.main(["SCRIPT", "train.py"]), 42)

    def test_sdk_function_restores_checkpoint_from_previous_attempt(self):
        (self.root / "code" / "train.py").write_text(
            "def main(session):\n"
            "    import json\n"
            "    resume = session.resume_state()\n"
            "    step = resume.step + 1 if resume else 0\n"
            "    session.save_checkpoint({'state.json': json.dumps({'step': step}).encode()}, step=step, wait=True)\n"
            "    session.log_metric('loss', 0.5, step)\n")
        storage = LocalStorage(str(self.root / "storage"))
        ctx = make_ctx(str(self.root))

        def execute(train):
            return run(train, ctx=ctx, storage=storage, send=lambda *args: 200)

        with patch.object(pipeline.training, "run", side_effect=execute):
            self.assertEqual(pipeline.main(["SDK", "train.py:main"]), 0)
            checkpoint = next((self.root / "storage").rglob("MANIFEST.json"))
            uri = ctx.output_prefix + "ckpt/" + checkpoint.parent.name + "/"
            ctx = replace(ctx, attempt=2, resume_from=uri)
            self.assertEqual(pipeline.main(["SDK", "train.py:main"]), 0)
        checkpoints = list((self.root / "storage").rglob("MANIFEST.json"))
        self.assertEqual(sorted(json.loads(p.read_text())["step"] for p in checkpoints), [0, 1])

    def test_module_cli_executes_pipeline_in_subprocess(self):
        (self.root / "code" / "train.py").write_text("print('saved-pipeline-executed', flush=True)\n")
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        result = subprocess.run([sys.executable, "-m", "essedum_train.pipeline", "SCRIPT", "train.py"],
                                env=env, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("saved-pipeline-executed", result.stdout)

    def test_sdk_package_relative_imports_and_session_exit_cleanup(self):
        package = self.root / "code" / "pipeline_pkg"
        package.mkdir()
        (package / "__init__.py").write_text("")
        (package / "helper.py").write_text("STATE = b'trained'\n")
        for name in ("pipeline_pkg", "pipeline_pkg.helper"):
            self.addCleanup(sys.modules.pop, name, None)
        ctx = make_ctx(str(self.root))
        storage = LocalStorage(str(self.root / "storage"))

        def execute(train):
            return run(train, ctx=ctx, storage=storage, send=lambda *args: 200)

        for code, expected in ((0, 0), (42, 42), (43, 43), (3, 1)):
            with self.subTest(exit=code):
                filename = f"train_{code}.py"
                (package / filename).write_text(
                    "from .helper import STATE\n"
                    "def main(session):\n"
                    f"    session.save_checkpoint({{'state': STATE}}, step={code})\n"
                    f"    raise SystemExit({code})\n")
                with patch.object(pipeline.training, "run", side_effect=execute):
                    self.assertEqual(pipeline.main(["SDK", f"pipeline_pkg/{filename}:main"]), expected)
                self.assertTrue(list((self.root / "storage").rglob(f"{code:09d}/MANIFEST.json")))


class PermanentScriptFailureTests(unittest.TestCase):
    """Failures a retry cannot fix must exit 42 at once with a message that says what to change."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "code").mkdir()
        self.env = patch.dict(os.environ, {"ESSEDUM_WORKDIR": str(self.root), "ESSEDUM_RESUME_FROM": "",
                                           "ESSEDUM_PARAMS": "{}"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_script(self, source, mode="SCRIPT", entrypoint="train.py"):
        (self.root / "code" / "train.py").write_text(source)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = pipeline.main([mode, entrypoint])
        return code, stderr.getvalue()

    # `--no-index` makes pip fail in about a second without touching the network, like an offline or non-root pod.
    FAILING_PIP = ("import subprocess, sys\n"
                   "subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--quiet', "
                   "'--disable-pip-version-check', '--no-index', 'essedum-no-such-package'])\n"
                   "print('SCRIPT-BODY-REACHED')\n")

    def test_failed_pip_install_is_permanent_with_a_clear_message(self):
        code, log = self.run_script(self.FAILING_PIP)
        self.assertEqual(code, 42)
        self.assertIn("Dependency install failed", log)
        self.assertIn("essedum-no-such-package", log)
        self.assertIn("runtime template's image", log)
        self.assertNotIn("retryable", log)

    def test_failed_pip_install_in_an_sdk_function_is_permanent(self):
        (self.root / "code" / "train.py").write_text(
            "def main(session):\n" + "".join("    " + line + "\n" for line in self.FAILING_PIP.splitlines()))
        ctx = make_ctx(str(self.root))
        storage = LocalStorage(str(self.root / "storage"))

        def execute(train):
            return run(train, ctx=ctx, storage=storage, send=lambda *args: 200)

        stderr = io.StringIO()
        with patch.object(pipeline.training, "run", side_effect=execute), contextlib.redirect_stderr(stderr):
            self.assertEqual(pipeline.main(["SDK", "train.py:main"]), 42)
        self.assertIn("Dependency install failed", stderr.getvalue())

    def test_missing_package_is_permanent_and_names_the_module(self):
        code, log = self.run_script("import essedum_no_such_module\n")
        self.assertEqual(code, 42)
        self.assertIn("'essedum_no_such_module' was not found", log)

    def test_syntax_error_is_permanent_and_names_the_line(self):
        code, log = self.run_script("import json\nCHECK TEST\n")
        self.assertEqual(code, 42)
        self.assertIn("Syntax error in train.py, line 2", log)

    def test_other_failures_stay_retryable(self):
        for name, source in (
                ("plain exception", "raise RuntimeError('boom')\n"),
                ("non-pip subprocess failure", "import subprocess, sys\n"
                                               "subprocess.check_call([sys.executable, '-c', 'raise SystemExit(3)'])\n"),
                ("script exits 1", "raise SystemExit(1)\n")):
            with self.subTest(name):
                code, _ = self.run_script(source)
                self.assertEqual(code, 1)

    def test_pip_detection_covers_the_forms_a_script_can_use(self):
        for cmd in ([sys.executable, "-m", "pip", "install", "x"], ["pip", "install", "x"],
                    ["/usr/local/bin/pip3", "install", "x"], "python -m pip install x"):
            with self.subTest(cmd=cmd):
                self.assertTrue(pipeline._is_pip_command(cmd))
        for cmd in ([sys.executable, "-c", "print(1)"], ["pipenv", "install"], "ls /tmp"):
            with self.subTest(cmd=cmd):
                self.assertFalse(pipeline._is_pip_command(cmd))
