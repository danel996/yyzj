"""统一启动入口。直接使用项目自带的解释器 .pixi/envs/default/python.exe，不需要系统装 Python。

用法（在本文件所在目录执行，Windows 下 .bat 是同样命令的双击版本）：

    python run.py bootstrap   # 按工作面 profile 导入历史并训练初始模型（每次一个算法）
    python run.py sim         # 启动 OPC UA mock 服务器（本地演示）
    python run.py serve       # 大屏 + API：http://127.0.0.1:8000/
    python run.py trainer     # 训练器守护进程（trainer daemon 的简写）
    python run.py trainer once --face <id> --mode full
    python run.py reset       # 清空运行数据（var/ 整个删除）；reset --face <id> 只清一个面
    python run.py migrate-faces # 旧单工作面 var/ 迁移到 var/faces/<旧face>/
    python run.py test        # 运行 pytest
    python run.py check       # 自检：Python 版本、依赖、配置、数据文件
    python run.py web-build   # 构建前端（需要 Node.js，产物已在仓库内）

任何命令后面的参数都会原样透传给对应的子命令，例如：

    python run.py serve --host 0.0.0.0 --port 8080
    python run.py sim --scenario faulty --seed 3 --count 20

本文件只依赖标准库，导入各业务模块放在命令内部，这样 check 在依赖损坏时也能跑。
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))

# Windows 控制台/管道默认按 ANSI 代码页（中文系统为 GBK）编码，日志重定向到文件或
# 别的终端时会乱码。统一按 UTF-8 输出；.bat 里已 chcp 65001。
if sys.platform == "win32":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# 依赖包名 -> pip 包名（import 名与安装名不一致的写在这里）
REQUIRED = [
    ("numpy", "numpy"), ("pandas", "pandas"), ("sklearn", "scikit-learn"),
    ("tensorflow", "tensorflow"), ("openpyxl", "openpyxl"), ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"), ("websockets", "websockets"),
    ("tomli", "tomli"), ("joblib", "joblib"), ("lightgbm", "lightgbm"), ("torch", "torch"),
    ("asyncua", "asyncua"),
]
# TensorFlow 2.20 没有 3.13 以上、3.9 以下的官方轮子
MIN_MINOR, MAX_MINOR = 10, 13

COMMANDS = {
    "bootstrap": "导入历史数据并训练初始模型",
    "sim": "启动 OPC UA mock 服务器（本地演示）",
    "serve": "大屏 + API 服务",
    "trainer": "训练器（默认 daemon；可跟 bootstrap / once）",
    "reset": "清空运行数据 var/（可 --face 只清某面）",
    "migrate-faces": "把旧单工作面 var/ 迁移到 var/faces/<旧face>/",
    "test": "运行测试",
    "check": "环境与配置自检",
    "web-build": "构建前端 web/dist（需要 Node.js）",
    "eval-horizon": "多步预测误差增长评估（研究用）",
}


def usage(code: int = 0) -> int:
    print(__doc__.strip().split("任何命令")[0].strip())
    print("\n可用命令：")
    for k, v in COMMANDS.items():
        print(f"  {k:<14}{v}")
    return code


def check_python() -> bool:
    if sys.version_info[:2] < (3, MIN_MINOR):
        print(f"× 当前 Python {sys.version.split()[0]} 过旧，需要 3.10–3.13。")
        return False
    if sys.version_info[1] > MAX_MINOR:
        print(f"× 当前 Python {sys.version.split()[0]} 过新，TensorFlow 2.20 没有对应轮子，"
              f"请安装 Python 3.10（推荐）或 3.11–3.12。")
        return False
    print(f"√ Python {sys.version.split()[0]}")
    return True


def check_deps() -> list[str]:
    missing = []
    for mod, pkg in REQUIRED:
        if importlib.util.find_spec(mod) is None:
            missing.append(pkg)
    return missing


def interpreter_kind() -> str:
    """当前解释器是不是项目自带的 .pixi 环境。"""
    exe = os.path.realpath(sys.executable).replace("\\", "/").lower()
    root = os.path.realpath(ROOT).replace("\\", "/").lower()
    return "项目自带 .pixi" if exe.startswith(root + "/.pixi/") else "非自带解释器"


def cmd_check(argv: list[str] | None = None) -> int:
    argv = list(argv or [])
    faces_dir = None
    if "--faces-dir" in argv:
        i = argv.index("--faces-dir")
        if i + 1 >= len(argv):
            print("× --faces-dir 需要一个目录")
            return 1
        faces_dir = argv[i + 1]
    kind = interpreter_kind()
    print(f"解释器：{sys.executable}（{kind}）")
    ok = check_python()
    if kind != "项目自带 .pixi":
        print("！ 当前不是项目自带的解释器。现场请用 .pixi\\envs\\default\\python.exe，"
              "或直接双击 .bat 文件。")
    missing = check_deps()
    if missing:
        print(f"× 缺少依赖：{', '.join(missing)}\n"
              f"  说明：项目自带环境应已包含全部依赖；若已损坏，需重新复制 .pixi 目录。")
        ok = False
    else:
        print(f"√ 依赖齐全（{len(REQUIRED)} 个核心包）")
    try:
        from yyzj.config import load_config
        cfg = load_config(faces_dir=faces_dir, require_profiles=False)
        from yyzj.core.algorithms import enabled_algorithms
        if not cfg.face_ids:
            print(f"× 未找到工作面 profile：{cfg.profiles_dir}")
            print("  请从 configs\\faces.example\\ 复制一个 .toml 到该目录后重试。")
            ok = False
        else:
            print(f"√ 配置 config.toml：默认工作面 {cfg.app.default_face}，"
                  f"监听 {cfg.server.host}:{cfg.server.port}，profile 目录 {cfg.profiles_dir}")
            for fid in cfg.face_ids:
                fc = cfg.for_face(fid)
                print(f"  · face={fid} {fc.face.name or '-'}：{fc.face.n_supports} 台支架，"
                      f"source=opcua，算法={', '.join(enabled_algorithms(fc)) or '无'}")
                hist = fc.path(fc.face.history_xlsx)
                print(f"    {'√' if hist.exists() else '×'} 历史数据 {hist}")
                print(f"    {'√' if fc.db_path.exists() else '·'} 本地库 {fc.db_path}")
        if (cfg.path("web") / "dist" / "index.html").exists():
            print("√ 前端产物 web/dist 已就绪")
        else:
            print("· 未找到 web/dist，serve 只提供 API；请先执行 web-build 构建大屏")
    except Exception:
        print("× 读取配置失败：")
        traceback.print_exc()
        ok = False
    return 0 if ok else 1


def cmd_bootstrap(argv: list[str]) -> int:
    from yyzj.trainer.__main__ import main
    return main(["bootstrap", *argv]) or 0


def cmd_sim(argv: list[str]) -> int:
    from yyzj.ingest.mock_opcua import main
    return main(argv) or 0


def cmd_serve(argv: list[str]) -> int:
    from yyzj.server.__main__ import main
    return main(argv) or 0


TRAINER_SUBS = {
    "daemon": "守护进程（默认）：处理训练请求，按新增审核通过数据自动更新模型",
    "once": "立即训练一次：--mode finetune|full",
    "bootstrap": "导入历史数据并训练初始模型：--force",
}


def cmd_trainer(argv: list[str]) -> int:
    from yyzj.trainer.__main__ import main
    if argv and argv[0] in ("-h", "--help"):
        print("python run.py trainer [子命令] [参数]\n\n子命令（省略则等同 daemon）：")
        for k, v in TRAINER_SUBS.items():
            print(f"  {k:<12}{v}")
        return 0
    if argv and argv[0] in TRAINER_SUBS:
        return main(argv) or 0
    return main(["daemon", *argv]) or 0


def cmd_reset(argv: list[str]) -> int:
    """删除运行数据。

    默认删除整个 var/；多工作面可指定 --face <id> 只删该面工作区，
    或 --all 删除 var/faces/ 下所有工作区。
    """
    from yyzj.config import load_config
    cfg = load_config(require_profiles=False)
    face = None
    if "--face" in argv:
        i = argv.index("--face")
        if i + 1 >= len(argv):
            print("× --face 需要一个工作面 id")
            return 1
        face = argv[i + 1]
    if face is not None:
        var = cfg.workspaces_dir / face
        desc = f"工作面 {face} 的工作区"
    elif "--all" in argv:
        var = cfg.workspaces_dir
        desc = "所有工作面工作区"
    else:
        var = cfg.var_dir
        desc = "整个运行目录 var/"
    if "--yes" not in argv:
        print(f"将删除 {var}（{desc}：本地库、模型版本、日志全部清空）。")
        print("已导入的真实历史数据、模型版本与运行时设置都会丢失，需重新执行 bootstrap。")
        ans = input("确认删除请输入 yes：").strip().lower()
        if ans != "yes":
            print("已取消")
            return 1
    if not var.exists():
        print(f"{var} 不存在，无需清理")
        return 0
    try:
        shutil.rmtree(var)
    except OSError as e:
        print(f"× 删除失败：{e}")
        print("  常见原因：serve.bat / trainer.bat 仍在运行，数据库文件被占用。"
              "请先关闭它们再重试。")
        return 1
    print(f"√ 已删除 {var}。下次 bootstrap 会重新创建。")
    return 0


def cmd_migrate_faces(argv: list[str]) -> int:
    """把旧单工作面 var/ 迁移到 var/faces/<旧 face_id>/。"""
    import sqlite3
    from yyzj.config import load_config
    cfg = load_config(require_profiles=False)
    source = cfg.var_dir
    db_file = source / "yyzj.db"
    if not db_file.exists():
        print(f"× 未找到旧数据库 {db_file}，无需迁移")
        return 1
    try:
        c = sqlite3.connect(db_file)
        faces = [r[0] for r in c.execute("SELECT DISTINCT face_id FROM cuts").fetchall()]
        c.close()
    except sqlite3.Error as e:
        print(f"× 读取旧数据库失败：{e}")
        return 1
    if len(faces) > 1:
        print(f"× 旧库包含多个 face_id：{', '.join(map(str, faces))}，请人工拆分后再迁移")
        return 1
    if not faces:
        print("× 旧库没有 cuts 记录，无法确定工作面 id")
        return 1
    legacy_id = str(faces[0])
    if "--face" in argv:
        i = argv.index("--face")
        if i + 1 >= len(argv):
            print("× --face 需要一个工作面 id")
            return 1
        if argv[i + 1] != legacy_id:
            print(f"× --face={argv[i + 1]} 与旧库 face_id={legacy_id} 不一致")
            return 1
    target = cfg.workspaces_dir / legacy_id
    if target.exists():
        print(f"· 目标工作区已存在 {target}，不覆盖")
        return 0
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_file, target / "yyzj.db")
    for name in ("models", "logs"):
        src_dir = source / name
        if src_dir.is_dir():
            shutil.copytree(src_dir, target / name)
    print(f"√ 已迁移到 {target}（旧文件保留，未删除）")
    return 0


def cmd_eval_horizon(argv: list[str]) -> int:
    from RF_LSTM.horizon_eval import main
    return main(argv) or 0


def cmd_test(argv: list[str]) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", "-q", "tests", *argv], cwd=ROOT)


def cmd_web_build(argv: list[str]) -> int:
    web = os.path.join(ROOT, "web")
    if not os.path.isdir(os.path.join(web, "node_modules")):
        print("首次构建，先安装前端依赖（需要 Node.js）……", flush=True)
        rc = subprocess.call("npm install", shell=True, cwd=web)
        if rc != 0:
            return rc
    return subprocess.call("npm run build", shell=True, cwd=web)


HANDLERS = {
    "bootstrap": cmd_bootstrap, "sim": cmd_sim, "serve": cmd_serve,
    "trainer": cmd_trainer, "reset": cmd_reset, "test": cmd_test,
    "migrate-faces": cmd_migrate_faces,
    "web-build": cmd_web_build, "eval-horizon": cmd_eval_horizon,
    "check": cmd_check,
}


def _enable_ctrl_c() -> None:
    """Drop the "ignore Ctrl+C" handler that Windows installs for new process groups.

    The .bat launchers now run Python in the foreground of the console, so this is
    a no-op there. It stays as a safety net for anyone who starts the command via
    `start /b` (new process group, Ctrl+C disabled by default) or another wrapper
    that detaches the process: without it sim/serve/trainer would ignore
    Ctrl+C instead of shutting down.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    _enable_ctrl_c()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        return usage(0 if argv else 1)
    cmd, rest = argv[0], argv[1:]
    if cmd not in HANDLERS:
        print(f"未知命令：{cmd}\n")
        return usage(1)
    if cmd != "check" and not check_python():
        return 1
    os.chdir(ROOT)  # 所有相对路径以项目根目录为准，双击批处理时同样成立
    sys.path.insert(0, ROOT)
    try:
        return HANDLERS[cmd](rest)
    except ModuleNotFoundError as e:
        print(f"× 缺少依赖 {e.name}。项目自带的 .pixi 环境应已包含该包，"
              f"若已损坏请重新复制 .pixi 目录。")
        return 1
    except KeyboardInterrupt:
        print("\n已停止")
        return 130


if __name__ == "__main__":
    sys.exit(main())
