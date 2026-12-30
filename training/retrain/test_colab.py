"""Exercise the actual notebook launcher without a GPU or a Colab session."""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path


NOTEBOOK = Path(__file__).resolve().parents[1] / "colab" / "FinMate_Retrain.ipynb"


class ColabLauncher(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scope = dict(HOME=self.root, KIT=self.root, re=re, os=os, sys=sys, subprocess=subprocess)
        for cell in json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]:
            if cell["cell_type"] == "code":
                code = compile("".join(cell["source"]), cell["id"], "exec")
                if cell["id"] == "finmate-07":
                    with redirect_stdout(io.StringIO()):
                        exec(code, self.scope)
        self.scope["gpu_status"] = lambda: "GPU 98%"

    def test_live_progress_before_process_exit(self):
        marker = self.root / "seen"

        class Output(io.StringIO):
            def write(self, text):
                if "Step 1/1682" in text:
                    marker.touch()
                return super().write(text)

        (self.root / "runner.py").write_text(
            "from pathlib import Path\n"
            "import time, sys\n"
            "print('Step 1/1682  loss 2.5')\n"
            "for _ in range(100):\n"
            "    if Path('seen').exists(): break\n"
            "    time.sleep(.05)\n"
            "else: sys.exit('Progress was buffered')\n"
            "print('validation report', file=sys.stderr)\n"
        )
        with redirect_stdout(Output()) as output:
            self.scope["run"]("train")
        self.assertIn("Waiting for first checkpoint", output.getvalue())
        self.assertIn("validation report", output.getvalue())
        self.assertIn("train 1.5B finished", output.getvalue())

    def test_quiet_job_and_failure(self):
        (self.root / "resume.pt").touch()
        command = [sys.executable, "-c", "import time,sys; time.sleep(.15); sys.exit('failed job')"]
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(subprocess.CalledProcessError):
            self.scope["stream"](command, "train", self.root, heartbeat=.04)
        self.assertGreater(output.getvalue().count("GPU 98%"), 1)
        self.assertIn("Latest checkpoint", output.getvalue())
        self.assertIn("failed job", output.getvalue())
        self.assertNotIn("finished", output.getvalue())
