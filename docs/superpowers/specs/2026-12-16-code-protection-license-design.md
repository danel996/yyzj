# 现场授权保护与序列号激活设计

日期：2026-12-16

## 意图与原因

现场部署 = 整目录 zip + 自带 `.pixi` 运行时（`package-deploy.bat` → `scripts/package.py`）。
只保护授权部分，业务源码保持明文。目标：

1. 授权模块以 `.pyd` 二进制交付，源码不可读、不可直接 patch。
2. 用序列号激活，流程同常规软件"机器码 → 授权码"：拷走整包到别的机器，序列号失效。
3. 只有内网，不能在线激活；换硬件概率高，接受人工重签。

威胁模型：防顺手篡改和轻度逆向。**客户端反拷贝做不到绝对**——`run.py` 明文、Python 解释器随包，
本地管理员总能绕过。措施只抬高成本，不锁死。用户接受"破解概率高但现场够用"。

## 目标 / 非目标 / 反目标

- 目标：授权模块 `.pyd` 化；序列号机器绑定、离线签发/激活；无有效授权业务命令拒绝启动；
  现场能导出机器码、输入序列号、排障。
- 非目标：全量源码混淆/二进制、在线激活、加密狗、绝对防破解、授权到期时间、按功能分级。
- 反目标：不冻结 tensorflow/torch/numpy；不改 `importlib` 插件发现机制；不让现场无法看日志。

## 现状（已核实）

- `scripts/package.py:43-45`：`config/`、`var/`、`packages/` 等被排除；deploy 保留根 `.pixi/`。
  现场配置在包外（如 `serve.bat --config-db D:\yyzj-config\yyzj.db`），激活状态放同处。
- `run.py` 模块层只用标准库，业务模块延迟导入 → 入口校验不触发重型依赖，`check` 在依赖损坏时仍可跑。
- `cryptography 50.0.2` 已在 `.pixi`（当前为传递依赖，需在 `pixi.toml`/`requirements.txt` 显式声明）。
- 编译环境：VS2022 Community 装了 v142 `14.29.30133` 和 v143 `14.44.35207`；
  CPython 3.10.9 官方 Windows 构建用 v142，ABI 匹配。`Cython` 未装，构建期 `pip install cython`；
  `setuptools 84.2.1` 已在环境。走 `vcvars64.bat` + `setup.py build_ext --inplace`。
- `web/vite.config.*` 未配 sourcemap，Vite 默认 `sourcemap: false` → 前端不动。
- 项目目前无任何 license / 机器绑定机制（已全仓搜索确认）。

## 方案取舍

| 方案 | 做法 | 优点 | 代价 |
| --- | --- | --- | --- |
| A（选）授权模块 `.pyd` + 机器码换序列号 | Cython 把 `yyzj/license.py` 编成 `.pyd`；序列号内含机器指纹哈希+RSA 签名 | 本机 v142 现成，ABI 匹配；拷机失效；不动 import 结构 | 构建需 vcvars + Cython；`.pyd` 绑死 cp310-win_amd64 |
| B 全量 PyArmor 混淆 | 所有自研代码混淆 | 源码整体不可读 | 用户明确不要 |
| C 通用序列号不绑机器 | 像零售密钥，谁拿到都能用 | 最简单 | 与"拷走不能用"冲突，排除 |

选 A。序列号采用"机器码换序列号"（非"密钥首次激活绑定"）：序列号自带机器绑定，输入即激活，
无单独激活状态机，换硬件走重签。

## 设计

### 序列号与激活模型

- **密钥**：RSA-2048 密钥对。私钥只在授权管理方生成器 `tools/license_tool.py` 持有，不进交付包、不进 git；
  公钥编进 `.pyd`。非对称保证提取公钥也签不了序列号。
- **机器码**：`SHA256(磁盘卷序列号 + MAC 地址)` 的 base32 短串。取 `C:\` 卷序列号
  （`ctypes` 调 `GetVolumeInformationW`）和 `uuid.getnode()`，大写去分隔符后拼接哈希。
  不绑主机名（重装常变）。换硬件 → 机器码变 → 重签。
- **序列号**：`YYZJ-<base64url>`，约 370 字符，可整串复制。二进制布局
  `b"Y1" + machine(32B) + issued(uint32 秒) + RSA-PSS 签名(256B)`；签名覆盖前 37 字节。
  不用短格式：RSA-2048 签名本身就是 256 字节，塞不进 `XXXX-XXXX` 那点长度。无到期字段（未要求）。
- **激活**：`run.py activate <序列号>` 校验签名和机器码，通过后写 `license.lic` 到配置目录
  （与 `--config-db` 同目录，`--license <path>` 可覆盖）。`activate` 无需 license 即可执行。
- **校验时机**：业务命令执行前校验 `license.lic`；放行 `check`、`activate`、
  `web-build`、`test`。机器码由独立程序 `machine-code.bat` → `scripts/machine_code.py` 生成，不经 `run.py`。**仅 deploy 产物启用**：dev 产物不注入公钥，校验直接返回。
- **防删调用（两层，定案）**：
  1. `sitecustomize.py` 启动钩子：deploy 时注入 `.pixi/envs/default/Lib/site-packages/sitecustomize.py`，
     Python 启动先加载，调用 `.pyd` 校验，按 `sys.argv` 放行上面几个命令。dev 环境不注入。
  2. `run.py` 入口保留一行显式 `check_license()`。删任一层还有另一层；要绕过得改两处，其中一处在
     `.pixi` 第三方库堆里，不直观。
- **导入约束**：`cryptography` 不在 `run.py` 模块层导入，只在 `.pyd` 内部导入；保住 `run.py`
  模块层 stdlib-only 与 `check` 的健壮性。
- **失败行为**：打印明确原因（无授权 / 机器码不符 / 签名无效 / 版本不支持）并以退出码 2 退出；
  不抛 traceback。入口处 `setup_logging()` 未运行，只打印控制台、不写文件日志。

### 授权模块（编译为 `.pyd`）

新增 `yyzj/license.py`，只放授权逻辑：机器码采集、RSA-PSS 验签、序列号编解码、公钥常量、
`check_license()`、`machine_code()`、`activate(serial)`。不引用业务模块。

- Cython 编成 `yyzj/license.cp310-win_amd64.pyd`，deploy 包里删掉 `yyzj/license.py`，其余源码原样。
  Python 的 `.pyd` 加载优先级高于 `.py`，import 写法不变。
- dev 包保留明文 `yyzj/license.py`，便于开发。

### 授权管理方侧工具（不随包发布）

新增 `tools/`（加入 `package.py` 的 `ALWAYS_EXCLUDE`），含 `license_tool.py`：

- `keygen` → `tools/private.pem` + `tools/public.pem`。私钥 gitignore、离线备份。
- `issue --machine <机器码> --out <文件>` → 输出 `YYZJ-...` 序列号字符串。
- 公钥在构建时注入 `yyzj/license.py` 常量，随 Cython 编进 `.pyd`。

### 现场流程

- 首次：双击 `machine-code.bat` → 发给授权管理方 → `license_tool.py issue` → `run.py activate <序列号>`。
- 换硬件：机器码变，`activate` 提示机器码不符，重走上面流程。

### 打包改动

- `scripts/package.py` deploy 流程 staging 后增加：Cython 编译 `yyzj/license.py` → `.pyd` 并删源码；
  注入 `sitecustomize.py` 到 staging 的 `.pixi` site-packages；dev 包跳过。
- `run.py` 新增 `activate` 命令与入口 `check_license()`；`check` 不阻断。机器码独立程序为 `machine-code.bat` + `scripts/machine_code.py`。
- `serve.bat` 等入口不变（模块名同路径）。

### 现场排障

- 授权失败四类原因给可操作提示。
- `check` 不依赖 license，但显示授权状态：完整验签+机器码比对（`.pyd` 内部），
  显示"有效"或具体原因。
- `.pyd` 化后现场改不了授权模块，但 `run.py` 明文——排障先确认入口调用没被删。

## 留给实施者

- 实测 v142 编译产物与 `.pixi` Python 3.10.9 的 import 与运行。
- 实测机器码在克隆机/虚拟机/换硬盘场景的表现。
- 验证 deploy 包：`yyzj/license.py` 无源码残留、其余源码明文、插件 import 链路正常。
- 验证拷到无授权机器被拒、序列号激活后可启动、换机器码被拒。
- `cryptography` 在 `pixi.toml` 与 `requirements.txt` 显式声明并锁定版本。
