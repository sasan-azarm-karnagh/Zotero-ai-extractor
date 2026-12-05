import shutil
import subprocess
import sys
from pathlib import Path

from core.processing_state import ProcessingState


def test_show_status_is_offline_and_reads_sqlite(tmp_path):
    project = Path(__file__).resolve().parents[1]
    test_project = tmp_path / "project"
    test_project.mkdir()

    # Isolate the CLI from the user's real data directory. The CLI resolves
    # PROJECT_ROOT from its working directory, so all required runtime files
    # are copied into this temporary project.
    shutil.copy2(project / "run_batch.py", test_project / "run_batch.py")
    shutil.copy2(project / "config.py", test_project / "config.py")
    shutil.copytree(project / "core", test_project / "core")
    (test_project / "data").mkdir()

    state = ProcessingState(test_project / "data" / "processing_state.sqlite3")
    state.upsert("TEST_STATUS", "RETRY_PENDING")

    result = subprocess.run(
        [sys.executable, "run_batch.py", "--show-status"],
        cwd=test_project,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "RETRY_PENDING:" in result.stdout
