import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import warnings
from pathlib import Path

from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import MinMaxScaler
from sklearn.metrics import mean_absolute_error, mean_squared_error

import tensorflow as tf
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import LSTM, Dense, Dropout
from tensorflow.keras.callbacks import EarlyStopping

warnings.filterwarnings('ignore')

# ================== ✅ 高清绘图设置 ==================
plt.rcParams['font.sans-serif'] = ['SimHei', 'DejaVu Sans']
plt.rcParams['axes.unicode_minus'] = False
plt.rcParams['figure.dpi'] = 150      # 屏幕显示清晰
plt.rcParams['savefig.dpi'] = 600     # 保存论文级分辨率
plt.rcParams['font.size'] = 12
# ===================================================

# =====================================================
# 1. 数据读取
# =====================================================
def load_data(file_path):
    df = pd.read_excel(file_path)
    df = df.sort_values(
        by=['工作面距离/m', '工作面长度/m']
    ).reset_index(drop=True)

    # 数据中 -1 表示无效读数：置为缺失、不插值，构建特征后整行丢弃（见 drop_invalid）
    df.loc[df['顶板压力/Mpa'] == -1, '顶板压力/Mpa'] = np.nan

    return df


def fill_neighbor(feature_df, col, primary, secondary, ref):
    """邻域特征缺失值：优先用 ref 中相同 primary 位置的有效压力均值，
    其次相同 secondary 位置的均值，最后用 ref 的总体均值。"""
    for key in (primary, secondary):
        mean_map = ref.groupby(key)['顶板压力/Mpa'].mean()
        feature_df[col] = feature_df[col].fillna(feature_df[key].map(mean_map))
    feature_df[col] = feature_df[col].fillna(ref['顶板压力/Mpa'].mean())


def drop_invalid(feature_df):
    """丢弃目标为无效值（-1）的样本。"""
    return feature_df[feature_df['顶板压力/Mpa'].notna()].reset_index(drop=True)

# =====================================================
# 2. RF 特征
#    长度前 m 段：同一推进位置沿工作面长度方向的相邻支架
#    距离前/后 n 段：同一长度位置沿推进方向的前后刀
#    邻域缺失（端部或 -1）优先用训练集相同推进位置/长度位置的有效压力均值填充
# =====================================================
def create_rf_features(df, df_train):
    feature_df = df.copy()

    for m in range(1, 6):
        col = f'长度前{m}段'
        feature_df[col] = feature_df.groupby(
            '工作面距离/m'
        )['顶板压力/Mpa'].shift(-m)
        fill_neighbor(feature_df, col, '工作面距离/m', '工作面长度/m', df_train)

    for n in [-2, -1, 1, 2]:
        col = f'距离{"前" if n < 0 else "后"}{abs(n)}段'
        feature_df[col] = feature_df.groupby(
            '工作面长度/m'
        )['顶板压力/Mpa'].shift(-n)
        fill_neighbor(feature_df, col, '工作面长度/m', '工作面距离/m', df_train)

    feature_df = drop_invalid(feature_df)

    X = feature_df.drop(
        columns=['顶板压力/Mpa', '工作面距离/m', '工作面长度/m']
    )
    y = feature_df['顶板压力/Mpa']

    return X, y


# =====================================================
# 3. RF 模型
# =====================================================
def train_rf(X_train, y_train):
    rf = RandomForestRegressor(
        n_estimators=120,
        max_depth=10,
        min_samples_split=4,
        min_samples_leaf=2,
        max_features='sqrt',
        random_state=42,
        n_jobs=-1
    )
    rf.fit(X_train, y_train)
    print("✅ RF 模型训练完成")
    return rf


# =====================================================
# 4. LSTM 序列构造
# =====================================================
def create_lstm_sequences(series, time_steps):
    X, y = [], []
    for i in range(len(series) - time_steps):
        X.append(series[i:i + time_steps])
        y.append(series[i + time_steps])
    return np.array(X), np.array(y)


# =====================================================
# 5. LSTM 自动选参
# =====================================================
def train_lstm_auto_noleak(y_train, time_steps_list=[3, 5, 7]):
    scaler = MinMaxScaler()
    y_scaled = scaler.fit_transform(y_train)

    best_mae = np.inf

    for ts in time_steps_list:
        X_seq, y_seq = create_lstm_sequences(y_scaled, ts)

        split = int(len(X_seq) * 0.8)
        X_tr, X_val = X_seq[:split], X_seq[split:]
        y_tr, y_val = y_seq[:split], y_seq[split:]

        X_tr = X_tr.reshape(-1, ts, 1)
        X_val = X_val.reshape(-1, ts, 1)

        model = Sequential([
            LSTM(64, return_sequences=True),
            Dropout(0.2),
            LSTM(32),
            Dense(1)
        ])
        model.compile(optimizer='adam', loss='mae')

        model.fit(
            X_tr, y_tr,
            validation_data=(X_val, y_val),
            epochs=50,
            batch_size=16,
            verbose=0,
            callbacks=[EarlyStopping(patience=5, restore_best_weights=True)]
        )

        pred = model.predict(X_val, verbose=0)
        mae = mean_absolute_error(y_val, pred)

        print(f"time_steps={ts}, val_MAE={mae:.4f}")

        if mae < best_mae:
            best_mae = mae
            best_model = model
            best_ts = ts

    print(f"\n✅ 最优 LSTM：time_steps={best_ts}, MAE={best_mae:.4f}")
    return best_model, scaler, best_ts


# =====================================================
# 6. LSTM 递推预测
# =====================================================
def lstm_predict_no_leakage(model, scaler, y_train, y_test, ts):
    y_train_scaled = scaler.transform(y_train.reshape(-1, 1))
    y_test_scaled = scaler.transform(y_test.reshape(-1, 1))

    X_train_seq, _ = create_lstm_sequences(y_train_scaled, ts)
    y_lstm_train = scaler.inverse_transform(
        model.predict(X_train_seq, verbose=0)
    ).flatten()

    history = y_train_scaled[-ts:].copy()
    preds = []

    # 单步递推用 tf.function 编译后的前向计算，避免 model.predict() 每次调用的高额开销
    step = tf.function(lambda x: model(x, training=False))
    for _ in range(len(y_test)):
        pred = step(history.reshape(1, ts, 1).astype(np.float32)).numpy()[0, 0]
        preds.append(pred)
        history = np.roll(history, -1)
        history[-1] = pred

    y_lstm_test = scaler.inverse_transform(
        np.array(preds).reshape(-1, 1)
    ).flatten()

    return y_lstm_train, y_lstm_test


# =====================================================
# 7. CDF 评估（横轴到 100%）
# =====================================================
def evaluate_cdf(y_true, y_pred, title):
    rel_err = np.abs(y_pred - y_true) / (y_true + 1e-6) * 100
    rel_err = np.sort(rel_err)
    cdf = np.arange(1, len(rel_err) + 1) / len(rel_err)

    p10 = np.mean(rel_err < 10) * 100
    p20 = np.mean(rel_err < 20) * 100
    p30 = np.mean(rel_err < 30) * 100

    mae = mean_absolute_error(y_true, y_pred)
    rmse = np.sqrt(mean_squared_error(y_true, y_pred))

    plt.figure(figsize=(9, 6))

    plt.fill_betweenx(cdf, 0, 10, color="#4CAF50", alpha=0.35, label="<10%")
    plt.fill_betweenx(cdf, 10, 20, color="#81C784", alpha=0.35, label="10–20%")
    plt.fill_betweenx(cdf, 20, 30, color="#FFF176", alpha=0.35, label="20–30%")

    plt.plot(rel_err, cdf, 'k', linewidth=2.5)

    for x in [10, 20, 30]:
        plt.axvline(x, linestyle="--", color="gray")

    plt.text(
        70, 0.25,
        f"<10%: {p10:.2f}%\n"
        f"<20%: {p20:.2f}%\n"
        f"<30%: {p30:.2f}%\n\n"
        f"MAE={mae:.3f} MPa\n"
        f"RMSE={rmse:.3f} MPa",
        bbox=dict(facecolor='white', edgecolor='black')
    )

    plt.xlabel("Relative Error (%)")
    plt.ylabel("Cumulative Probability")
    plt.title(title)
    plt.xlim(0, 100)
    plt.ylim(0, 1.02)
    plt.grid(True, linestyle='--', alpha=0.4)
    plt.legend()
    plt.tight_layout()
    plt.savefig("cdf_plot.png", dpi=600, bbox_inches='tight')
    plt.show()

    return mae, rmse


# =====================================================
# 8. 主流程
# =====================================================
def main():
    data_path = Path(__file__).resolve().parent / "datas" / "40109总推进距离矿压数据集.xlsx"

    df = load_data(data_path)

    split = int(len(df) * 0.7)
    df_train = df.iloc[:split]
    df_test = df.iloc[split:]

    X_train, y_train = create_rf_features(df_train, df_train)
    X_test, y_test = create_rf_features(df_test, df_train)

    rf = train_rf(X_train, y_train)
    y_rf_train = rf.predict(X_train)
    y_rf_test = rf.predict(X_test)

    lstm, scaler, ts = train_lstm_auto_noleak(
        y_train.values.reshape(-1, 1)
    )

    y_lstm_train, y_lstm_test = lstm_predict_no_leakage(
        lstm, scaler,
        y_train.values,
        y_test.values,
        ts
    )

    meta_X_train = np.vstack([
        y_rf_train[ts:], y_lstm_train
    ]).T

    meta = LinearRegression()
    meta.fit(meta_X_train, y_train.values[ts:])

    meta_X_test = np.vstack([
        y_rf_test, y_lstm_test
    ]).T

    y_final = meta.predict(meta_X_test)

    print(f"\n✅ 融合权重：RF={meta.coef_[0]:.3f}, "
          f"LSTM={meta.coef_[1]:.3f}, bias={meta.intercept_:.3f}")

    evaluate_cdf(y_test.values, y_final, "（2段）RF + LSTM 融合模型 CDF（0–100%）")

    print("\n✅ 全流程完成（ CDF 100%）")


if __name__ == "__main__":
    main()
