# 现场授权保护与序列号激活 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把授权模块编成 `.pyd`，用"机器码→序列号"离线激活替代随包明文校验，使拷贝整包无法直接使用。

**Architecture:** 新增单一授权模块 `yyzj/license.py`，dev 期明文、deploy 期由 Cython 编成 `license.cp310-win_amd64.pyd`；序列号自带机器指纹哈希和 RSA-PSS 签名，私钥只在授权管理方工具 `tools/license_tool.py`。`run.py` 增加 `machine-code`/`activate` 命令和入口校验；deploy 另注入 `sitecustomize.py` 启动钩子，与入口调用形成两层防删。

**Tech Stack:** Python 3.10.9 / Cython / MSVC v142 14.29.30133 / `cryptography` 50.0.2 / RSA-2048 + RSA-PSS SHA256 / base32 + base64url

**Spec:** `docs/superpowers/specs/2026-12-16-code-protection-license-design.md`

## Global Constraints

- Python 解释器固定 `python = "3.10.9.*"`（`pixi.toml:34`）；`.pyd` 产物必须是 `license.cp310-win_amd64.pyd`。
- 编译器用 v142 `C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\MSVC\14.29.30133\bin\HostX64\x64\cl.exe`，不用 MinGW、不用 v143。
- `cryptography` 版本锁 `50.0.2`（已在 `.pixi` 环境，当前为传递依赖）。
- 序列号 token：`b"Y1" + machine_bytes(32) + issued_sec(4, big-endian uint32) + sig(256)`；签名 = RSA-PSS/SHA256，salt length = 32。
- 机器码格式 `YYZJ-MC-` + base32(32-byte SHA256 digest) 按 4 字符分组、`-` 分隔。
- 序列号格式 `YYZJ-` + base64url(token) 去 padding。
- 授权文件默认 `<config-db 同目录>/license.lic`，可用 `--license <path>` 覆盖；内容即序列号字符串。
- 放行命令：`check`、`machine-code`、`activate`、`web-build`、`test`；其余命令必须校验。
- dev 产物：`PUBLIC_KEY_PEM = ""`，所有校验函数直接返回/报告"未启用"，开发者无需序列号。
- 失败一律打印明确原因并返回退出码 2，不抛 traceback。
- `run.py` 模块层保持 stdlib-only；`cryptography` 只在 `yyzj/license.py` 内部导入。
- `scripts/package.py` 的 `ALWAYS_EXCLUDE` 增加 `tools`（授权管理方工具与私钥不进交付包）。

## Review Focus

1. 换硬件后机器码变化 → 必须报"机器码不符"并给出新机器码，而不是"签名无效"。测试：`tests/test_license.py::test_machine_mismatch_reason`。
2. 序列号被改一个字符 → 必须验签失败且不能激活。测试：`tests/test_license.py::test_tampered_serial_rejected`。
3. `license.lic` 缺失/为空/损坏 → 必须打印"未授权"原因并返回 2，无 traceback。测试：`tests/test_license.py::test_missing_and_broken_license_file`。
4. 无 license 时 `check` / `machine-code` / `activate` 仍可用 → 测试：`tests/test_run_license_cli.py::test_allowed_commands_without_license`。
5. deploy 包里 `yyzj/license.py` 无源码残留、`tools/` 不进包、`sitecustomize.py` 落在 `.pixi` 的 site-packages → 测试：`tests/test_package_protection.py::test_deploy_staging`。

---

### Task 1: 授权模块 `yyzj/license.py`

**Files:**
- Create: `yyzj/license.py`
- Test: `tests/test_license.py`

**Interfaces:**
- Consumes: `cryptography` 50.0.2（延迟导入），Python stdlib。
- Produces:
  - `PUBLIC_KEY_PEM: str = ""`（构建时注入；空串 = dev 未启用）
  - `class LicenseError(Exception)`
  - `fingerprint() -> str` — 32 字节 SHA256 的 hex
  - `machine_code() -> str` — `YYZJ-MC-...`
  - `_parse_machine_code(code: str) -> bytes`
  - `encode_serial(machine: str, private_pem: bytes) -> str`
  - `parse_serial(serial: str, public_pem: bytes) -> dict` — 返回 `{"machine": hex, "issued": int}`，失败抛 `LicenseError`
  - `resolve_license_path(argv: list[str], config_db: str | None) -> str`
  - `activate(serial: str, argv: list[str], config_db: str | None) -> None`
  - `check_license(argv: list[str], config_db: str | None) -> None`
  - `license_status(argv: list[str], config_db: str | None) -> str`

- [ ] **Step 1: 写失败测试——机器码格式与确定性**

```python
def test_machine_code_shape_and_stability(monkeypatch):
    import yyzj.license as lic
    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(range(32)))
    code = lic.machine_code()
    assert code.startswith("YYZJ-MC-")
    assert re.fullmatch(r"YYZJ-MC-(?:[A-Z2-7]{4})(?:-[A-Z2-7]{4}){12}", code)
    assert code == lic.machine_code()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_license.py::test_machine_code_shape_and_stability -v`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现机器码与骨架**

在 `yyzj/license.py` 定义上述接口。`fingerprint()` 用 `ctypes.windll.kernel32.GetVolumeInformationW` 取 `C:\` 卷序列号（非 Windows 时用固定测试值）、`uuid.getnode()` 取 MAC，转大写去分隔符后 `hashlib.sha256`；`_machine_bytes()` 单独抽出便于测试 monkeypatch。模块顶层不导入 `cryptography`，在验签/签发函数内部 `from cryptography.hazmat.primitives... import`。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_license.py::test_machine_code_shape_and_stability -v`
Expected: PASS

- [ ] **Step 5: 写失败测试——序列号签发与验签**

```python
def test_serial_roundtrip_and_tamper(monkeypatch, rsa_keys):
    import yyzj.license as lic
    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(range(32)))
    pub, priv = rsa_keys
    serial = lic.encode_serial(lic.machine_code(), priv)
    payload = lic.parse_serial(serial, pub)
    assert payload["machine"] == lic.fingerprint()
    bad = serial[:-2] + ("AA" if serial[-2:] != "AA" else "BB")
    with pytest.raises(lic.LicenseError, match="签名无效"):
        lic.parse_serial(bad, pub)
```

`rsa_keys` fixture 用 `cryptography` 现场生成 RSA-2048 密钥对，返回 PEM bytes。

- [ ] **Step 6: 跑测试确认失败**

Run: `pytest tests/test_license.py::test_serial_roundtrip_and_tamper -v`
Expected: FAIL

- [ ] **Step 7: 实现 `encode_serial` / `parse_serial`**

按 Global Constraints 的 token 布局编码；`parse_serial` 校验前缀、版本、长度，验签失败抛 `LicenseError("签名无效")`，格式错误抛 `LicenseError("序列号格式错误")`。

- [ ] **Step 8: 跑测试确认通过**

Run: `pytest tests/test_license.py::test_serial_roundtrip_and_tamper -v`
Expected: PASS

- [ ] **Step 9: 写失败测试——机器码不符、文件缺失、dev 放行**

```python
def test_machine_mismatch_reason(monkeypatch, rsa_keys, tmp_path):
    import yyzj.license as lic
    pub, priv = rsa_keys
    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(range(32)))
    serial = lic.encode_serial(lic.machine_code(), priv)
    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(reversed(range(32))))
    with pytest.raises(lic.LicenseError, match="机器码不符"):
        lic.activate(serial, ["--license", str(tmp_path / "license.lic")], None)

def test_missing_and_broken_license_file(tmp_path):
    import yyzj.license as lic
    with pytest.raises(lic.LicenseError, match="未授权"):
        lic.check_license(["--license", str(tmp_path / "none.lic")], None)

def test_dev_mode_is_noop(monkeypatch):
    import yyzj.license as lic
    monkeypatch.setattr(lic, "PUBLIC_KEY_PEM", "")
    assert lic.check_license([], None) is None
    assert "未启用" in lic.license_status([], None)
```

- [ ] **Step 10: 跑测试确认失败**

Run: `pytest tests/test_license.py::test_machine_mismatch_reason tests/test_license.py::test_missing_and_broken_license_file tests/test_license.py::test_dev_mode_is_noop -v`
Expected: FAIL

- [ ] **Step 11: 实现激活与校验**

`activate()`：验签 → 比对 `fingerprint()`（不符抛"机器码不符"并附当前机器码）→ 写授权文件。`check_license()`：`PUBLIC_KEY_PEM` 为空则直接返回；命令在放行名单则直接返回；读文件 → 空/缺失抛 `LicenseError("未授权")` → 验签 → 比对机器码。`license_status()` 返回"有效"或具体原因，不抛异常。路径用 `resolve_license_path()`：`--license` 优先，其次 `--config-db` 同目录的 `license.lic`，最后 `config/license.lic`。

- [ ] **Step 12: 跑测试确认通过**

Run: `pytest tests/test_license.py -v`
Expected: PASS

- [ ] **Step 13: Commit**

```bash
git add yyzj/license.py tests/test_license.py
git commit -m "feat(license): add machine code, serial codec and offline activation core"
```

---

### Task 2: 授权管理方侧序列号生成器

**Files:**
- Create: `tools/license_tool.py`
- Test: `tests/test_license_tool.py`

**Interfaces:**
- Consumes: `yyzj.license.encode_serial`（Task 1）
- Produces: CLI `python tools/license_tool.py keygen` 与 `python tools/license_tool.py issue --machine <code> --out <path>`；内部函数 `issue(machine: str, private_pem: bytes) -> str`。

- [ ] **Step 1: 写失败测试——keygen 与 issue 落盘**

```python
def test_keygen_and_issue(tmp_path):
    from tools import license_tool
    license_tool.keygen(tmp_path / "private.pem", tmp_path / "public.pem")
    assert (tmp_path / "private.pem").exists() and (tmp_path / "public.pem").exists()
    machine = "YYZJ-MC-" + "-".join(["AAAA"] * 13)
    out = tmp_path / "serial.txt"
    license_tool.issue(machine, (tmp_path / "private.pem").read_bytes(), out)
    assert out.read_text().startswith("YYZJ-")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_license_tool.py::test_keygen_and_issue -v`
Expected: FAIL

- [ ] **Step 3: 实现 `tools/license_tool.py`**

`keygen()` 用 `cryptography` 生成 RSA-2048 私钥（PKCS8 PEM）和公钥（SubjectPublicKeyInfo PEM），仅授权管理方侧运行。`issue()` 调 `encode_serial()` 写文本。`__main__` 解析 `keygen` / `issue --machine --out`。私钥路径固定 `tools/private.pem`，公钥 `tools/public.pem`。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_license_tool.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tools/license_tool.py tests/test_license_tool.py
git commit -m "feat(license): add vendor-side keygen and serial issuer"
```

---

### Task 3: `run.py` 命令与入口校验

**Files:**
- Modify: `run.py:52-68`（`COMMANDS`）、`run.py:101-178`（`cmd_check`）、`run.py:330-345`（`HANDLERS`）、`run.py:358-378`（`main`）
- Test: `tests/test_run_license_cli.py`

**Interfaces:**
- Consumes: `yyzj.license.activate/check_license/license_status/machine_code`（Task 1）
- Produces: `cmd_machine_code(argv) -> int`、`cmd_activate(argv) -> int`；`main()` 在 `sys.path.insert(0, ROOT)` 之后、调用 handler 之前执行校验。

- [ ] **Step 1: 写失败测试——无 license 下放行命令可用**

```python
def test_allowed_commands_without_license(tmp_path):
    import run
    assert run.cmd_machine_code([]) == 0
    rc = run.cmd_activate(["--license", str(tmp_path / "none.lic"), "YYZJ-BROKEN"])
    assert rc == 2
    assert run.cmd_check(["--config-db", str(tmp_path / "yyzj.db")]) in (0, 1)

def test_entry_gate_blocks_business_command(tmp_path, monkeypatch):
    import run
    monkeypatch.setattr(run, "check_python", lambda: True)
    monkeypatch.setattr(run.os, "chdir", lambda *a: None)
    called = []
    monkeypatch.setitem(run.HANDLERS, "serve", lambda argv: called.append(1) or 0)
    rc = run.main(["serve", "--license", str(tmp_path / "none.lic")])
    assert rc == 2
    assert called == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_run_license_cli.py -v`
Expected: FAIL（命令与入口校验都不存在）

- [ ] **Step 3: 加命令与放行名单**

`COMMANDS` 增加 `machine-code`、`activate`。新增 `cmd_machine_code()` 打印 `license.machine_code()`；`cmd_activate(argv)` 取第一个非选项参数为序列号，`--license`/`--config-db` 透传，成功打印"√ 已激活"返回 0，抛 `LicenseError` 打印 `× <原因>` 返回 2。`HANDLERS` 注册两条新命令。

- [ ] **Step 4: 跑测试确认失败（入口校验未加）**

Run: `pytest tests/test_run_license_cli.py::test_entry_gate_blocks_business_command -v`
Expected: FAIL（`serve` 仍直接调用 handler，未被拦截）

- [ ] **Step 5: 加入口校验**

在 `main()` 的 `sys.path.insert(0, ROOT)` 之后：`if cmd not in ("check", "machine-code", "activate", "web-build", "test")` 调 `license.check_license(rest, None)`；捕获 `LicenseError` 打印原因并返回 2。`cmd_check` 末尾追加一行 `license.license_status(argv, config_db)` 的输出（无效时把 `ok` 置 False，但命令本身不放行校验）。

- [ ] **Step 6: 跑测试确认通过**

Run: `pytest tests/test_run_license_cli.py -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add run.py tests/test_run_license_cli.py
git commit -m "feat(license): add machine-code/activate commands and entry gate"
```

---

### Task 4: Cython 编译与 deploy 打包集成

**Files:**
- Create: `tools/build_license_pyd.py`、`tools/inject_sitecustomize.py`
- Modify: `scripts/package.py:43-46`（`ALWAYS_EXCLUDE`）、`scripts/package.py:118-145`（`build`）、`.gitignore`
- Test: `tests/test_package_protection.py`

**Interfaces:**
- Consumes: `yyzj/license.py`（Task 1）；`tools/public.pem`（Task 2）
- Produces: `scripts/package.py.protect_authorization(stage, mode)` 及其可 monkeypatch 的辅助 `_inject_public_key(stage)`、`_compile_license_pyd(stage)`、`_inject_sitecustomize(stage)`；deploy staging 中 `yyzj/license.cp310-win_amd64.pyd`、无 `yyzj/license.py`、`.pixi/envs/default/Lib/site-packages/sitecustomize.py` 存在且含授权钩子调用；dev staging 保持明文且无钩子。

- [ ] **Step 1: 写失败测试——deploy/dev staging 差异**

```python
def test_deploy_staging(tmp_path, monkeypatch):
    import scripts.package as pkg
    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    (stage / "yyzj" / "license.py").write_text("PUBLIC_KEY_PEM = ''\n")
    sp = stage / ".pixi" / "envs" / "default" / "Lib" / "site-packages"
    sp.mkdir(parents=True)
    monkeypatch.setattr(pkg, "_inject_public_key", lambda *a, **k: None)
    monkeypatch.setattr(pkg, "_compile_license_pyd",
                        lambda s: (s / "yyzj" / "license.cp310-win_amd64.pyd").write_text("stub"))
    pkg.protect_authorization(stage, mode="deploy")
    assert (stage / "yyzj" / "license.py").exists() is False
    assert list((stage / "yyzj").glob("license*.pyd"))
    assert (sp / "sitecustomize.py").exists()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_package_protection.py::test_deploy_staging -v`
Expected: FAIL

- [ ] **Step 3: 实现 Cython 构建脚本**

`tools/build_license_pyd.py`：读 `tools/public.pem` 替换 `yyzj/license.py` 里的 `PUBLIC_KEY_PEM = ""`（临时副本），用 `Cython.Build.cythonize` + `setuptools.Extension("yyzj.license", ["yyzj/license.py"])` 编 `.pyd`，输出到 staging，删除 staging 的 `license.py` 与临时 `.c`/`build/`。构建必须在 `vcvars64.bat` 环境下由 `subprocess` 调用（脚本自身负责拼命令，含 `%VS%...\vcvars64.bat && python -m ...`）。支持 `--verify`：编译后打印产物路径供 Step 7 验证。

- [ ] **Step 4: 实现启动钩子脚本**

`tools/inject_sitecustomize.py`：写 `sitecustomize.py` 到目标 site-packages，内容为 `sys.argv` 放行名单判断 + 调用 `yyzj.license.check_license()`；放行命令同 Task 3。

- [ ] **Step 5: 实现 `package.protect_authorization()` 并接入 `build()`**

`ALWAYS_EXCLUDE` 增加 `"tools"`；`build()` 在 `shutil.copytree` 之后、`_write_zip` 之前，deploy 模式调用 `protect_authorization(stage, "deploy")`，dev 模式跳过。`.gitignore` 增加 `tools/private.pem`、`tools/public.pem`、`*.pyd`、`license.c`、`build/`。

- [ ] **Step 6: 跑测试确认通过**

Run: `pytest tests/test_package_protection.py -v`
Expected: PASS（用 monkeypatch 跳过真实 Cython 编译；真实编译在 Step 7 手工验证）

- [ ] **Step 7: Commit**

```bash
git add tools/build_license_pyd.py tools/inject_sitecustomize.py scripts/package.py .gitignore tests/test_package_protection.py
git commit -m "feat(package): compile license module to pyd and inject startup hook in deploy"
```

- [ ] **Step 8: 真实编译与 import 手工验证（不可 monkeypatch）**

Run（VS 开发者命令行）:
```bat
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
.pixi\envs\default\python.exe -m pip install cython
.pixi\envs\default\python.exe tools\build_license_pyd.py --verify
```
Expected: 生成 `yyzj/license.cp310-win_amd64.pyd`；`.pixi\envs\default\python.exe -c "from yyzj.license import machine_code; print(machine_code())"` 正常输出。结束后删除本地生成的 `.pyd`/`.c`（验证产物不提交）。

---

### Task 5: 依赖声明、现场文档与端到端验收

**Files:**
- Modify: `pixi.toml:36-51`（`[pypi-dependencies]`）、`requirements.txt:5-19`、`docs/现场与Mock运行.md`
- Test: 端到端手工验收（本 Task 无新单测）

**Interfaces:**
- Consumes: Task 1-4 全部产物。
- Produces: 可复现的现场激活流程文档；一份 deploy 包通过验收。

- [ ] **Step 1: 显式声明依赖**

`pixi.toml` 的 `[pypi-dependencies]` 增加 `cryptography = "==50.0.2"`；`requirements.txt` 增加同样一行（注释保持"开发机重建用"口径）。

- [ ] **Step 2: 写现场文档**

`docs/现场与Mock运行.md` 增加小节：首次激活三步（`run.py machine-code` → 授权管理方 `license_tool.py issue` → `run.py activate <序列号>`）、换硬件重签、`--license` 指定授权文件位置、`run.py check` 查看授权状态、四类失败原因含义。

- [ ] **Step 3: 端到端验收**

依次执行：
```bat
package-deploy.bat
.pixi\envs\default\python.exe run.py machine-code
.pixi\envs\default\python.exe run.py check
```
Expected: 包内 `yyzj/license.py` 不存在、`*.pyd` 存在、`.pixi` 的 `sitecustomize.py` 存在、`tools/` 和私钥不在包内；`check` 显示授权状态；把包拷到无授权机器执行 `run.py serve` 被拒（退出码 2）。

- [ ] **Step 4: Commit**

```bash
git add pixi.toml requirements.txt docs/现场与Mock运行.md
git commit -m "docs(license): declare cryptography and document field activation"
```
