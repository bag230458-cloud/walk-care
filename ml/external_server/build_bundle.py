from __future__ import annotations

import hashlib
import json
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "ml" / "external_server" / "farming_ml_bundle.tar.gz"
MANIFEST = ROOT / "ml" / "external_server" / "bundle_manifest.json"
ALLOWED = [
    "app/__init__.py",
    "app/imu_contract.py",
    "app/imu_preprocess.py",
    "app/imu_features.py",
    "app/ml_model.py",
    "ml/data/download_simul.sh",
    "ml/preprocessing/prepare_dataset.py",
    "ml/preprocessing/prepare_dl_windows.py",
    "ml/training/eda_simul.py",
    "ml/training/metrics_utils.py",
    "ml/training/train_models.py",
    "ml/training/dl_models.py",
    "ml/training/train_dl.py",
    "ml/training/train_cnn1d.py",
    "ml/training/train_cnn_lstm.py",
    "ml/training/evaluate_dl.py",
    "ml/training/compare_models.py",
    "ml/training/make_figures.py",
    "ml/inference/local_inference_test.py",
    "ml/external_server/requirements.txt",
    "ml/external_server/run_gpu.sh",
    "ml/external_server/README.md",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    files = []
    for rel in ALLOWED:
        path = ROOT / rel
        if not path.is_file():
            raise FileNotFoundError(rel)
        files.append(path)
    with tarfile.open(OUT, "w:gz") as tar:
        for path in files:
            tar.add(path, arcname=str(path.relative_to(ROOT)), recursive=False)
    manifest = {
        "bundle": str(OUT.relative_to(ROOT)),
        "bundle_size_bytes": OUT.stat().st_size,
        "excluded": [".env", "data/*.db", "static/", "tests/", "ml/data/raw/", "ml/data/processed/", "ml/models/", ".venv/", "CONTRACT.md", "PROGRESS.md"],
        "files": [
            {"path": str(path.relative_to(ROOT)), "size_bytes": path.stat().st_size, "sha256": sha256(path)}
            for path in files
        ],
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"bundle": manifest["bundle"], "size_bytes": manifest["bundle_size_bytes"], "file_count": len(files)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
