"""Launch 冒冒大王 from start.cmd or python app.py."""
import multiprocessing
import os
from pathlib import Path
import sys


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if getattr(sys, "frozen", False):
        # OCR writes its cache relative to cwd; installed files may be read-only.
        data = Path(os.environ["LOCALAPPDATA"]) / "冒冒大王"
        data.mkdir(parents=True, exist_ok=True)
        os.chdir(data)
    if len(sys.argv) == 3 and sys.argv[1] == "--self-check":
        from maomao.self_check import check
        check(Path(sys.argv[2]))
    else:
        from maomao.app import main
        main()
