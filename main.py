"""直接執行：python main.py。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from github_private_manager.main import main  # noqa: E402


if __name__ == "__main__":
    main()
