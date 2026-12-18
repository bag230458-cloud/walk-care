# 공개 데이터셋 조사 — 압력 인솔 + IMU 보행 균형·안정성

조사일: 2026-12-19 (KST). 아래 내용은 공개 Landing page/README/논문 페이지에서 확인한 범위이며, 명시되지 않은 항목은 **미확인**으로 표기했다. 실제 다운로드·재배포 전에는 각 데이터의 라이선스·이용약관을 원문에서 다시 확인해야 한다.

## 요약 판단

- **우리 하드웨어와 정확히 같은 공개 데이터는 이번 조사에서 확인하지 못했다.** 우리 구성은 양발 각각 `FSR402 2개(뒤꿈치·발볼) + MPU-6050 1개`, 50Hz, 1초 전송, 좌우 독립 ESP32-C3·Wi-Fi 전송, 스마트폰 GPS 별도 수집이다.
- 조사한 공개 데이터는 대부분 **(a) 압력 채널이 8~32개/발로 훨씬 많고**, **(b) 64~100Hz이며**, **(c) 실험실 보행/특정 활동만 포함**하거나, 50Hz 데이터(CAPPIMU)는 IMU가 발이 아닌 신체 다른 부위에 부착되어 있다.
- **기존 학습 모델을 재학습하거나 교체하는 용도로는 직접 사용하지 않는다.** 공개 데이터는 ① 지표 정의·이벤트 검출 알고리즘의 외부 참고, ② 라이선스 확인 후 feature/도메인 적응 연구, ③ 데이터 품질·전처리 비교의 참고용으로만 검토한다.
- 균형·안정성 검증은 우리 하드웨어로 수집한 **양발·비포화·독립 정답이 있는 데이터**가 우선이다. 현재 확보한 오른발 1개 파일은 정답·왼발·GPS가 없고 압력 포화가 심해 데이터 품질/탐색적 회전 활동량 이상의 결론을 내리기 어렵다.

## 후보 데이터셋 비교

| 데이터셋 | 수집 대상·규모 | 압력 센서 | IMU·관성 센서 | 샘플링 | 라벨·프로토콜 | 라이선스/접근 | 우리 하드웨어 적합성 |
|---|---|---|---|---|---|---|---|
| **Smart-Insole Dataset** (Chatzaki et al., Sensors 2021) | 29명: 건강한 성인·노인·파킨슨병 환자 | Moticon SCIENCE 인솔: 압력 16개/발 | 인솔 내장 6축 IMU(가속도·각속도) | **100Hz** | WST(10m 직선+180° 회전, slow/normal/fast), 수정 TUG; 신경과 전문의 MDS-UPDRS 4항목 평가; 보행 이벤트 라벨(HES/FOF/HER/TOF) | 논문 open access(MDPI Sensors 2021, DOI 10.3390/s21082821); 데이터는 bmi.hmu.gr 공개라고 기재. 데이터 라이선스·이용약관은 페이지에서 **미확인** | 노인·PD 포함 균형/보행 이상 비교에 가장 의미 있는 참고 데이터. 그러나 압력 16개/발·100Hz·IMU 내장 인솔로 우리 4-FSR/2-IMU·50Hz와 달라 **직접 학습 입력으로 사용 불가**. feature 정의·이벤트 검출 benchmark로 유용 |
| **A dataset of asymptomatic human gait and movements obtained from markers, IMUs, insoles and force plates** (Grouvel et al., Sci Data 2023) | 10명 무증상 성인, 337 trials | Moticon Insole3: 압력 16개/발 + 3D 가속도·3D 각속도 | 인솔 IMU 외 Physilog6S IMU 8개(발·정강이·허벅지·골반·몸통 등) | IMU 256Hz, 인솔 100Hz, 동기화 후 100Hz CSV 제공 | 정적, 10m 보행(느림/편안/빠름), 달리기, TUG, 스쿼트, 2분 보행, 보행 이벤트 라벨 등 | 논문 open access(Nature Sci Data 2023, DOI 10.1038/s41597-023-02077-3); 데이터 Yareta DOI 10.26037/yareta:xkxgaw6ewjdhfntdhtj7upepxy. 라이선스 원문 **미확인** | 실험실 참조 데이터. 인솔 16압력·100Hz, 다수 IMU·마커·지면반력으로 우리 2-FSR·50Hz·발 1 IMU와 차이가 큼. 정상 보행의 기준 패턴/이벤트 검출 평가 참고용 |
| **Multimodal Gait Dataset: Synchronized Sensorized-Insole (Pressure + IMU) and OptiTrack** (UCLM, Zenodo 22936249) | 15명(19~30세), 155 take | 압력 32채널/인솔, 0~4096, copX/copY/sumP 포함 | 인솔 CSV에 가속도·자이로 포함 | 공개 페이지에 **미기재(확인 필요)** | 동작 M1~M10, 좌우 인솔+OptiTrack 동기화 | Zenodo DOI 10.5281/zenodo.22936249, **CC BY 4.0**, 87.5MB zip | 압력 32채널·젊은 성인·실험실·샘플링 미확인으로 직접 학습 부적합. 향후 라이선스/샘플링 확인 후 압력·IMU feature 비교 참고 가능 |
| **Insole-GAITRite Dataset** (UCLM, Zenodo 19662017) | 23명(공개 P1~P24 일부), 1.7GB | 인솔 압력 32채널 + 가속도·자이로·copX/copY/sumP | 인솔 내 가속도·자이로(세부 부착·축 정보는 원문 확인 필요) | **인솔 64Hz**, GAITRite 180Hz, 영상 30fps | SP(70spm)·NP·FP 보행, STAND, SITDOWN; GAITRite 참조 | Zenodo DOI 10.5281/zenodo.19662017, **CC BY 4.0** | 압력 32채널·64Hz·실험실 보행으로 직접 학습 부적합. 압력 이벤트/시공간 지표의 외부 benchmark로 참고 가능 |
| **CAPPIMU** (GitHub `quiqi/CAPPIMU`) | 30명 남성(20~25세), 21개 활동(낙상·걷기·계단? 아닌 실내 ADL) | ZNX-01 스마트 인솔: FSR 8개/발 | BWT901CL 9축 IMU를 **머리·팔·손목·가슴·바지 주머니·정강이 위쪽 등 9곳**에 부착(발 부착 아님) | **50Hz** | 21개 활동: falling, walking, jogging, cycling, eating, TV 시청 등 | GitHub 공개(README에 다운로드용 Google Drive/Baidu 링크). 저장소 라이선스 파일 **확인되지 않음**; 이용 전 확인 필요 | **50Hz는 우리와 같지만** IMU가 발에 없고 압력 8개/발·신체 부착 IMU 위치가 달라 발 압력+발 IMU 균형 모델의 직접 학습 데이터가 아님. 활동/낙상 인식의 사전학습·도메인 적응 후보로만 연구 가능, 현재 모델에는 미적용 |
| **DKU Smart Insole Gait Dataset** (GitHub `MLPA-DKU/smart_insole_gait_dataset`) | 14명 성인, walking | 압력 8개/발(좌우 모두 p1~p8) | 6축 IMU(ACC/GYRO) **좌우 모두** 포함 | 원시 CSV 타임스탬프 간격 10ms → **100Hz**로 보임 | 걷기 데이터(`type_walk/01_01.csv` 등)만 확인. 라벨·나이·성별·라이선스 README에 **미기재** | GitHub 공개; 라이선스 파일·약관 **미확인** | 양발 압력+6축 IMU라는 구조는 가깝지만 8압력/발, 100Hz, 14명 걷기만, 임상 라벨 없음. 라이선스 확인 전에는 참고 불가. 확인 후에도 **직접 학습보다는 지표/동기화 참고** |
| **MovePort** (Figshare 25202183 / IEEE 10601196) | 재활 훈련 대상, (세부 인원은 원문 미확인) | 인솔 압력 230개/발 | IMU 6개, EMG 16개, 26센서 모션캡처 | 미확인(원문 확인 필요) | 재활 훈련 동작·자세·이상 보행 | Figshare/IEEE; 라이선스·다운로드 조건 **미확인** | 센서 수·실험 환경·목적이 크게 달라 우리 4-FSR/50Hz에 직접 적용 불가. 고밀도 압력 연구 참고 수준 |
| (제외) UNB StepUP-P150 | 150명, 보행로 | 압력 감지 **보행로**(4센서/cm²), 웨어러블 인솔 아님 | IMU 없음 | 보행로 데이터 | 보행 인식 벤치마크 | Nature Sci Data 2025 / arXiv 2502.17244 | 웨어러블이 아니고 IMU가 없어 **제외** |

## 우리 하드웨어와의 핵심 차이

| 항목 | 우리 스마트 슬리퍼 | 공개 데이터 대부분 | 영향 |
|---|---|---|---|
| 압력 센서 수·위치 | 2개/발 (뒤꿈치·발볼) | 8개/발(DKU·CAPPIMU), 16개/발(Smart-Insole·Grouvel), 32개/발(UCLM) | 좌우/부위별 CoP·아치/발가락 하중 등 고차원 균형 지표는 직접 비교 불가. 우리는 4지점 상대 패턴 지표로 한정해야 함 |
| 압력 샘플링 | 50Hz, 1초 전송 | 50Hz(CAPPIMU), 64Hz(Insole-GAITRite), 100Hz(Smart-Insole·Grouvel·DKU) | 공개 데이터를 50Hz/2초로 리샘플하면 고주파 이벤트·시간 해상도 손실; 원 모델 재학습 근거로 부족 |
| IMU | MPU-6050 1개/발(발 부착), ±8g/±500dps(문서 기준), 50Hz | 인솔 내장 IMU 100Hz, 발·정강이 등 다수 IMU, CAPPIMU는 신체 9곳(발 아님) 등 | 축·장착 방향·신호 크기·단위·필터가 달라 그대로 학습하면 도메인 이동 위험. CAPPIMU는 발 IMU가 아니어서 특히 부적합 |
| 동기화·전송 | 좌우 독립 ESP32-C3, 휴대폰 핫스팟 경유, 보드별 시각 | 실험실 유선/전용 동기화, 별도 기준장비, 100~256Hz | 패킷 지연·비동기·시계 오차가 공개 데이터에 없음. 실시간 품질 검증은 자체 수집 필요 |
| 위치·속도 | 스마트폰 GPS 별도 수집 예정(현재 데이터 없음) | 실험실 보행로 거리 기반 속도(10m 등) 또는 GPS 없음 | GPS 기반 보행 속도·야외 이동성 지표는 공개 데이터와 직접 비교 불가; 별도 동의·정렬 필요 |
| 대상·라벨 | 노인 돌봄 대상, 독립 정답 아직 없음 | 젊은 건강인 다수, 일부 노인/PD(Smart-Insole), 낙상/활동 라벨(CAPPIMU) | 공개 데이터의 건강인 성능을 우리 대상의 임상·낙상 위험 성능으로 해석할 수 없음 |

## 라이선스·사용 전 확인 사항

- **UCLM Zenodo 2건(22936249, 19662017)**: CC BY 4.0 명시 확인. 출처 표시·변경 표시 조건 준수 필요. 원본 다운로드 전 파일 크기·포맷·결측 규칙 확인 필요.
- **Smart-Insole**: 논문은 MDPI open access. 데이터는 bmi.hmu.gr에서 공개한다고 기재되어 있으나 데이터 라이선스·재배포 조건은 **원문/포털에서 추가 확인 필요**.
- **Grouvel et al.**: 논문 open access. Yareta 데이터 라이선스는 **원문에서 추가 확인 필요**.
- **CAPPIMU**: GitHub에 라이선스 파일이 보이지 않음. 다운로드 전 저장소/저자에게 이용 조건 확인 필요.
- **DKU Smart Insole**: GitHub에 라이선스 파일 없음. 데이터 재사용 전 저자 확인 필요.
- **MovePort**: Figshare/IEEE 라이선스·접근 조건 확인 필요.

## 출처 (2026-12-19 확인)

- Smart-Insole: https://www.mdpi.com/1424-8220/21/8/2821 (DOI 10.3390/s21082821)
- Grouvel et al.: https://www.nature.com/articles/s41597-023-02077-3 (DOI 10.1038/s41597-023-02077-3); dataset https://doi.org/10.26037/yareta:xkxgaw6ewjdhfntdhtj7upepxy
- UCLM Multimodal Gait Dataset: https://zenodo.org/records/22936249 (DOI 10.5281/zenodo.22936249)
- UCLM Insole-GAITRite: https://zenodo.org/records/19662017 (DOI 10.5281/zenodo.19662017)
- CAPPIMU: https://github.com/quiqi/CAPPIMU
- DKU Smart Insole Gait Dataset: https://github.com/MLPA-DKU/smart_insole_gait_dataset
- MovePort: https://figshare.com/articles/dataset/MovePort_Multimodal_Dataset_of_EMG_IMU_MoCap_and_Insole_Pressure_for_Analyzing_Abnormal_Movements_and_Postures_in_Rehabilitation_Training/25202183
- UNB StepUP-P150(제외): https://www.nature.com/articles/s41597-025-05792-1 / https://arxiv.org/abs/2502.17244
