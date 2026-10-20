"""直接執行：python main.py。"""

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

if __name__ == "__main__":
    importlib.import_module("github_private_manager.main").main()
