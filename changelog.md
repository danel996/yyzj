# Changelog

## 2026-12-08

范围：今日 5 次纯代码提交（`e0e3b28`..`eb99fc3`）。数据库快照与现场配置库的数据调整不在本文。

### 新增

- **OPC 原始数据查看与冻结体检**（`e0e3b28`）
  - 后端 `GET /api/v1/opc/fingerprint?hours=6`：只返回指纹，不回传 221 路数组；以库内最新分钟为窗口终点，兼容 ISO/T 时间戳。
  - `Db.minute_fingerprint()` 按完整 `(left, right)` 快照判定；最新快照连续 ≥30 分钟不变即 `frozen=true`。
  - 大屏 OPC 状态弹层新增「查看原始数据」：原始分钟表格、抽样压力值、冻结告警。
  - 新增 `tests/test_opc_fingerprint.py`，覆盖 29/30 行边界、左右分列变化、空库。

### 修复

- **断线重连不再清空预热窗口**（`3683e6b`）
  - `mark_reconnect_gap()` 带 `maintenance_gap_after` 时间戳；只有断线后的判断周期才跳过补空 bin，断线前的 pending 分钟不会提前消费缺口标记。
  - 80 个有效 bin 的预热窗口在长断连后保留，`effective` 不跌破 36，重连后直接恢复判刀。
  - 新增 `tests/test_maintenance.py` 回归测试。

### 变更

- **审核改为“软升级全关、硬质检保留”**（`380ae7b`）
  - `ReviewCfg` 默认值：`sample_rate=0`、`dev_supports=0`、`escalate_on_regression=false`、`upgrade_excluded_ratio=0.15`。
  - 质检拦截规则未变：invalid / over_range / order / shape / excluded>15% 仍转待审。
  - 相关测试断言同步更新。

- **仓库与打包卫生**（`ceaedaa`）
  - `.claude/`、`.agents/`、`.comet/`、`openspec/` 加入 `.gitignore`；28 个已跟踪文件取消跟踪（磁盘保留）。
  - `scripts/package.py` 与 `tests/test_package.py` 排除并测试上述目录及 `skills-lock.json`。

- **输出面板表头简化**（`eb99fc3`）
  - 移除副标题里的基准刀与模型版本后缀，仅保留 `#K 实测 vs #N 预测`。

### 提交

```
e0e3b28 feat(opc): 增加原始数据查看与冻结体检入口
3683e6b fix(opc): 重连后跳过补空 bin，保住识别预热窗口
380ae7b chore(review): 关闭模型类升级与抽样，保留硬质检
ceaedaa chore(repo): 忽略并排除 Agent 工作流目录
eb99fc3 refactor(dashboard): 简化输出面板表头副标题
```

### 验证

- 前端 `typecheck`、`build` 通过。
- 新增 fingerprint 测试直接运行通过；package 测试通过。
- 本机缺 `joblib` / `pytest` 与 vitest 环境问题，相关套件未完整执行。
