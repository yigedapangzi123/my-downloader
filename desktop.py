import os
import sys
import multiprocessing
from pathlib import Path


def setup_environment():
    if getattr(sys, "frozen", False):
        base_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base_dir = Path(__file__).resolve().parent

    paths = [
        str(base_dir),
        str(base_dir / "bin"),
        str(Path(sys.executable).parent / "bin"),
    ]

    if sys.platform == "darwin":
        paths.extend([
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin"
        ])

    os.environ["PATH"] = os.pathsep.join(
        paths + [os.environ.get("PATH", "")]
    )


if __name__ == "__main__":
    multiprocessing.freeze_support()
    setup_environment()
    from main import run
    run()
