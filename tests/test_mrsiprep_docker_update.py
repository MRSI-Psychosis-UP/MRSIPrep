"""Tests for mrsiprep-docker's --update flag (wrapper/src/mrsiprep_docker).

The wrapper is a separate, independently-published package (not part of the
mrsiprep package itself), so its source directory is added to sys.path here
rather than being installed as a dependency.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

WRAPPER_SRC = str(Path(__file__).resolve().parent.parent / "wrapper" / "src")
if WRAPPER_SRC not in sys.path:
    sys.path.insert(0, WRAPPER_SRC)

from mrsiprep_docker.__main__ import main  # noqa: E402


class UpdateFlagTests(unittest.TestCase):
    def test_pulls_the_configured_image_and_exits_zero(self):
        with patch("mrsiprep_docker.__main__.check_docker", return_value=1), patch(
            "mrsiprep_docker.__main__.subprocess.run"
        ) as run, patch("sys.argv", ["mrsiprep-docker", "--update"]):
            run.return_value.returncode = 0
            code = main()
        self.assertEqual(code, 0)
        run.assert_called_once_with(["docker", "pull", "mrsiup/mrsiprep:cpu"])

    def test_respects_a_custom_image(self):
        with patch("mrsiprep_docker.__main__.check_docker", return_value=1), patch(
            "mrsiprep_docker.__main__.subprocess.run"
        ) as run, patch("sys.argv", ["mrsiprep-docker", "--update", "--image", "mrsiup/mrsiprep:gpu"]):
            run.return_value.returncode = 0
            code = main()
        self.assertEqual(code, 0)
        run.assert_called_once_with(["docker", "pull", "mrsiup/mrsiprep:gpu"])

    def test_does_not_require_bids_dir_or_output_dir(self):
        """--update alone must not fall into the no-args-shows-help branch."""
        with patch("mrsiprep_docker.__main__.check_docker", return_value=1), patch(
            "mrsiprep_docker.__main__.subprocess.run"
        ) as run, patch("builtins.print") as mock_print, patch("sys.argv", ["mrsiprep-docker", "--update"]):
            run.return_value.returncode = 0
            main()
        printed = " ".join(str(call.args[0]) for call in mock_print.call_args_list if call.args)
        self.assertNotIn("usage:", printed)

    def test_propagates_a_failed_pull(self):
        with patch("mrsiprep_docker.__main__.check_docker", return_value=1), patch(
            "mrsiprep_docker.__main__.subprocess.run"
        ) as run, patch("sys.argv", ["mrsiprep-docker", "--update"]):
            run.return_value.returncode = 1
            code = main()
        self.assertEqual(code, 1)

    def test_fails_cleanly_when_docker_is_not_installed(self):
        with patch("mrsiprep_docker.__main__.check_docker", return_value=-1), patch(
            "mrsiprep_docker.__main__.subprocess.run"
        ) as run, patch("sys.argv", ["mrsiprep-docker", "--update"]):
            code = main()
        self.assertEqual(code, 1)
        run.assert_not_called()


class MemoryLimitTests(unittest.TestCase):
    def _run_command(self, *extra):
        with patch("mrsiprep_docker.__main__.check_docker", return_value=1), patch(
            "mrsiprep_docker.__main__.check_image", return_value=True
        ), patch("mrsiprep_docker.__main__.subprocess.run") as run, patch(
            "mrsiprep_docker.__main__.os.makedirs"
        ), patch("builtins.print"), patch("sys.argv", ["mrsiprep-docker", "/bids", "/out", *extra]):
            run.return_value.returncode = 0
            main()
        return run.call_args.args[0]

    def test_defaults_to_a_fraction_of_host_ram(self):
        with patch("mrsiprep_docker.__main__.default_memory_limit", return_value="1000m"):
            command = self._run_command()
        self.assertIn("--memory=1000m", command)

    def test_explicit_limit_overrides_default(self):
        command = self._run_command("--memory", "32g")
        self.assertIn("--memory=32g", command)
        self.assertNotIn("--memory", command[command.index("mrsiup/mrsiprep:cpu"):])

    def test_none_disables_the_limit(self):
        command = self._run_command("--memory", "none")
        self.assertFalse(any(arg.startswith("--memory") for arg in command))


class T1SelectorTests(unittest.TestCase):
    """--t1 files and tables on the host must be visible inside the container."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.bids = root / "bids"
        self.inside = self.bids / "sub-01" / "ses-V1" / "anat" / "sub-01_ses-V1_acq-mprage_T1w.nii.gz"
        self.outside = root / "elsewhere" / "subject2_t1.nii.gz"
        for path in (self.inside, self.outside):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, *extra):
        """The docker command and, if a table copy was mounted, its text as docker saw it."""
        seen = {}

        def fake_run(command):
            for arg in command:
                if arg.endswith((":/tmp/t1.tsv:ro", ":/tmp/t1.csv:ro")):
                    seen["table"] = Path(arg.split(":")[0]).read_text()
            return MagicMock(returncode=0)

        with patch("mrsiprep_docker.__main__.check_docker", return_value=1), patch(
            "mrsiprep_docker.__main__.check_image", return_value=True
        ), patch("mrsiprep_docker.__main__.subprocess.run", side_effect=fake_run) as run, patch(
            "mrsiprep_docker.__main__.os.makedirs"
        ), patch("builtins.print"), patch("sys.argv", ["mrsiprep-docker", str(self.bids), "/out", "participant", *extra]):
            main()
        return run.call_args.args[0], seen.get("table")

    def test_patterns_pass_through(self):
        command, _ = self._run("--t1", "acq-memprage_T1w,acq-mprage_T1w")
        self.assertEqual(command[command.index("--t1") + 1], "acq-memprage_T1w,acq-mprage_T1w")

    def test_file_inside_the_dataset_maps_under_data(self):
        command, _ = self._run(f"--t1={self.inside}")
        self.assertIn("--t1=/data/sub-01/ses-V1/anat/sub-01_ses-V1_acq-mprage_T1w.nii.gz", command)

    def test_file_outside_the_dataset_gets_its_own_mount(self):
        command, _ = self._run("--t1", str(self.outside))
        self.assertIn(f"{self.outside}:/t1w/0/subject2_t1.nii.gz:ro", command)
        self.assertEqual(command[command.index("--t1") + 1], "/t1w/0/subject2_t1.nii.gz")

    def test_table_is_copied_with_host_paths_translated(self):
        table = Path(self._tmp.name) / "t1.tsv"
        table.write_text(
            "participant_id\tsession\tt1\n"
            f"sub-01\tV1\t{self.inside}\n"
            f"sub-02\tV1\t{self.outside}\n"
            "sub-03\t\tacq-mprage_T1w,acq-memprage_T1w\n"
        )
        command, text = self._run("--t1", str(table))
        self.assertEqual(command[command.index("--t1") + 1], "/tmp/t1.tsv")
        self.assertIn(f"{self.outside}:/t1w/0/subject2_t1.nii.gz:ro", command)
        self.assertEqual(
            text.splitlines(),
            [
                "participant_id\tsession\tt1",
                "sub-01\tV1\t/data/sub-01/ses-V1/anat/sub-01_ses-V1_acq-mprage_T1w.nii.gz",
                "sub-02\tV1\t/t1w/0/subject2_t1.nii.gz",
                "sub-03\t\tacq-mprage_T1w,acq-memprage_T1w",
            ],
        )
        # The copy is removed once the container exits.
        mount = next(arg for arg in command if arg.endswith(":/tmp/t1.tsv:ro"))
        self.assertFalse(Path(mount.split(":")[0]).exists())


if __name__ == "__main__":
    unittest.main()
