# SIMUL ML 외부 GPU 서버 실행 번들

이 디렉터리는 공개 SIMUL 데이터 학습·평가만을 위한 최소 실행 환경입니다. 인증키, 개인정보, 상담 기록, 프로젝트 SQLite DB, `static/`, `tests/`, `.env`는 포함하지 않습니다.

## 구성

- `requirements.txt`: 검증에 사용한 Python 패키지 버전 (Python 3.13 기준)
- `run_gpu.sh`: 데이터 다운로드 → EDA → 특징 데이터 생성 → ML 학습 → DL 데이터 생성 → 1D-CNN/CNN-LSTM 학습 → 평가/내보내기 → 비교·그래프
- `app/imu_contract.py`, `app/imu_preprocess.py`, `app/imu_features.py`, `app/ml_model.py`: 학습과 동일한 전처리·특징·모델 계약 모듈만 포함
- `ml/data/download_simul.sh`: 공식 GitHub 저장소에서 SIMUL 데이터 다운로드
- `ml/preprocessing/`, `ml/training/`, `ml/inference/`: 데이터 생성·학습·평가·로컬 추론 코드

## GPU 서버 실행

```bash
python3 -m venv .venv
source .venv/bin/activate
# CUDA 환경에 맞는 PyTorch wheel을 먼저 설치한 뒤 requirements.txt를 설치합니다.
pip install -r ml/external_server/requirements.txt
bash ml/external_server/run_gpu.sh
```

개별 실행:

```bash
bash ml/data/download_simul.sh
python ml/training/eda_simul.py
python ml/preprocessing/prepare_dataset.py
python ml/training/train_models.py
python ml/preprocessing/prepare_dl_windows.py
python ml/training/train_dl.py --model cnn1d --device auto --epochs 30 --patience 6
python ml/training/train_dl.py --model cnn_lstm --device auto --epochs 30 --patience 6
python ml/training/evaluate_dl.py
python ml/training/compare_models.py
python ml/training/make_figures.py
```

- `--device auto`는 CUDA → MPS → CPU 순서로 자동 선택합니다.
- 학습 재개: `python ml/training/train_dl.py --model cnn_lstm --device auto --epochs 40 --resume ml/models/dl/cnn_lstm_last.pt`
- 출력: `ml/data/processed`, `ml/models`, `ml/figures`, `ml/evaluation`, `ml/reports`
- 데이터 라이선스: SIMUL dataset, CC-BY-SA-4.0, commit `ee7eb4e89bf33a17cafb4268207b802773427493`
