from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training.train_dl import main

if __name__ == "__main__":
    raise SystemExit(main(["--model", "cnn_lstm", *sys.argv[1:]]))
