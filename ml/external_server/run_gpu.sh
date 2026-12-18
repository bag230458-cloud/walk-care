#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
bash ml/data/download_simul.sh
"$PYTHON" ml/training/eda_simul.py
"$PYTHON" ml/preprocessing/prepare_dataset.py
"$PYTHON" ml/training/train_models.py
"$PYTHON" ml/preprocessing/prepare_dl_windows.py
"$PYTHON" ml/training/train_cnn1d.py --device auto --epochs 30 --patience 6
"$PYTHON" ml/training/train_cnn_lstm.py --device auto --epochs 30 --patience 6
"$PYTHON" ml/training/evaluate_dl.py
"$PYTHON" ml/training/compare_models.py
"$PYTHON" ml/training/make_figures.py
"$PYTHON" ml/inference/local_inference_test.py
