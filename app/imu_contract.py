from __future__ import annotations

IMU_CONTRACT_VERSION = "imu-v1"
IMU_SOURCE_FS_HZ = 80
IMU_TARGET_FS_HZ = 50
IMU_WINDOW_SECONDS = 2.0
IMU_WINDOW_SAMPLES = 100
IMU_STEP_SECONDS = 1.0
IMU_STEP_SAMPLES = 50
IMU_LOWPASS_CUTOFF_HZ = 20.0
IMU_ACCEL_UNIT = "m/s^2"
IMU_GYRO_UNIT = "rad/s"
IMU_ACCEL_INCLUDES_GRAVITY = True
IMU_CLASSES = ("standing", "walking")
IMU_CLASS_KO = {"standing": "서 있기", "walking": "걷기"}
IMU_PEAK_PROMINENCE_RADS = 0.5
IMU_MIN_CONFIDENCE = 0.70
IMU_CANDIDATE_FEATURES = [
    "acc_mag_mean_left",
    "acc_mag_std_left",
    "acc_mag_min_left",
    "acc_mag_max_left",
    "acc_mag_rms_left",
    "acc_mag_variance_left",
    "acc_mag_energy_left",
    "jerk_mag_mean_left",
    "jerk_mag_std_left",
    "acc_mag_mean_right",
    "acc_mag_std_right",
    "acc_mag_min_right",
    "acc_mag_max_right",
    "acc_mag_rms_right",
    "acc_mag_variance_right",
    "acc_mag_energy_right",
    "jerk_mag_mean_right",
    "jerk_mag_std_right",
    "gyro_mag_mean_left",
    "gyro_mag_std_left",
    "gyro_mag_min_left",
    "gyro_mag_max_left",
    "gyro_mag_rms_left",
    "gyro_mag_variance_left",
    "gyro_mag_energy_left",
    "rotation_change_mean_left",
    "rotation_change_std_left",
    "gyro_mag_mean_right",
    "gyro_mag_std_right",
    "gyro_mag_min_right",
    "gyro_mag_max_right",
    "gyro_mag_rms_right",
    "gyro_mag_variance_right",
    "gyro_mag_energy_right",
    "rotation_change_mean_right",
    "rotation_change_std_right",
    "lr_accel_mean_abs_diff",
    "lr_gyro_mean_abs_diff",
    "lr_accel_corr",
    "lr_gyro_corr",
    "peak_count_left",
    "peak_count_right",
    "peak_rate_total_hz",
    "autocorr_max_left_gyro",
    "autocorr_max_right_gyro",
    "autocorr_lag_left_sec",
    "autocorr_lag_right_sec",
    "dominant_freq_left_hz",
    "dominant_freq_right_hz",
]
IMU_FEATURE_UNITS = {name: "derived" for name in IMU_CANDIDATE_FEATURES}
