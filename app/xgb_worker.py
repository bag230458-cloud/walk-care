from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--metadata", default=None)
    args = parser.parse_args(argv)
    try:
        from xgboost import XGBClassifier

        model = XGBClassifier()
        model.load_model(args.model)
        feature_names = []
        if args.metadata and Path(args.metadata).is_file():
            meta = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
            feature_names = [str(x) for x in meta.get("feature_names", [])]
        sys.stdout.write(json.dumps({"ready": True, "feature_names": feature_names, "pid": __import__("os").getpid()}) + "\n")
        sys.stdout.flush()
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
                values = payload.get("features")
                if not isinstance(values, list):
                    raise ValueError("features must be a list")
                vector = np.asarray([values], dtype=np.float64)
                proba = model.predict_proba(vector)[0]
                sys.stdout.write(json.dumps({"probability_walking": float(proba[1]), "probability_standing": float(proba[0])}) + "\n")
            except Exception as exc:
                sys.stdout.write(json.dumps({"error": f"{type(exc).__name__}: {exc}"}) + "\n")
            sys.stdout.flush()
    except Exception as exc:
        sys.stdout.write(json.dumps({"ready": False, "error": f"{type(exc).__name__}: {exc}"}) + "\n")
        sys.stdout.flush()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
