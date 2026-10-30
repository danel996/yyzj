"""统一启动入口。直接使用项目自带的解释器 .pixi/envs/default/python.exe，不需要系统装 Python。

用法（在本文件所在目录执行，Windows 下 .bat 是同样命令的双击版本）：

    python run.py bootstrap   # 导入 40109 历史数据并训练初始模型 v0001
    python run.py sim         # 仿真“对方数据库”，每 10 s 一刀
    python run.py serve       # 大屏 + API：http://127.0.0.1:8000/
    python run.py trainer     # 训练器守护进程（trainer daemon 的简写）
    python run.py trainer once --mode full
    python run.py reset       # 清空运行数据（var/ 整个删除），回到首次运行前的状态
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
    ("uvicorn", "uvicorn"), ("websockets", "websockets"), ("sqlalchemy", "SQLAlchemy"),
    ("tomli", "tomli"), ("joblib", "joblib"),
]
# TensorFlow 2.20 没有 3.13 以上、3.9 以下的官方轮子
MIN_MINOR, MAX_MINOR = 10, 13

COMMANDS = {
    "bootstrap": "导入历史数据并训练初始模型",
    "p5-import": "导入 5 分钟双通道 Excel（pb_hgb）：--dir <目录>",
    "sim": "仿真对方数据库",
    "serve": "大屏 + API 服务",
    "trainer": "训练器（默认 daemon；可跟 bootstrap / once）",
    "reset": "清空运行数据 var/（本地库、模型、仿真库全部删除）",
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


def cmd_check() -> int:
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
        cfg = load_config()
        print(f"√ 配置 config.toml：工作面 {cfg.face.id}，{cfg.face.n_supports} 台支架，"
              f"监听 {cfg.server.host}:{cfg.server.port}，数据源 {cfg.source.url}")
        from yyzj.core.algorithms import enabled_algorithms
        print(f"√ 启用算法：{', '.join(enabled_algorithms(cfg)) or '无（见 config.toml [algorithm]）'}")
        hist = cfg.path(cfg.face.history_xlsx)
        print(f"{'√' if hist.exists() else '×'} 历史数据 {hist}")
        if cfg.db_path.exists():
            print(f"√ 本地库 {cfg.db_path}")
            try:
                from yyzj.ingest.p5 import p5_summary
                from yyzj.storage.db import Db
                s = p5_summary(Db(cfg.db_path), cfg)
                print(f"{'√' if s['covered'] else '·'} 5 分钟数据 p5：{s['rows']} 行"
                      f"（A {s['A']} / B {s['B']}），{s['first_ts'] or '-'} ~ {s['last_ts'] or '-'}")
            except Exception as e:
                print(f"× 读取 5 分钟数据失败：{e}")
        else:
            print(f"· 本地库 {cfg.db_path}（首次运行会创建；需先执行 bootstrap）")
        if (cfg.path("web") / "dist" / "index.html").exists():
            print("√ 前端产物 web/dist 已就绪")
        else:
            print("· 未找到 web/dist，serve 将回退到旧版静态页 web/legacy")
    except Exception:
        print("× 读取配置失败：")
        traceback.print_exc()
        ok = False
    return 0 if ok else 1


def cmd_bootstrap(argv: list[str]) -> int:
    from yyzj.trainer.__main__ import main
    return main(["bootstrap", *argv]) or 0


def cmd_sim(argv: list[str]) -> int:
    from yyzj.ingest.simulator import main
    return main(argv) or 0


def cmd_p5_import(argv: list[str]) -> int:
    """导入 5 分钟双通道 Excel；目录未给时用 [source5].history_dir。"""
    import argparse

    from yyzj.config import load_config
    from yyzj.ingest.p5 import import_excel_dir, p5_summary
    from yyzj.storage.db import Db

    ap = argparse.ArgumentParser(prog="run.py p5-import", description="导入 5 分钟双通道 Excel（pb_hgb）")
    ap.add_argument("--dir", default=None, help="Excel 目录（默认 [source5].history_dir）")
    args = ap.parse_args(argv)
    cfg = load_config()
    folder = cfg.path(args.dir or cfg.source5.history_dir)
    db = Db(cfg.db_path)
    stats = import_excel_dir(folder, db, cfg)
    s = p5_summary(db, cfg)
    print(f"p5：{s['rows']} 行（A {s['A']} / B {s['B']}），{s['first_ts']} ~ {s['last_ts']}")
    return 0 if stats["written"] else 1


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
    """删除整个运行数据目录 var/：本地库、模型版本、仿真库一并清空，回到首次运行前的状态。

    等价于手工删除 var/，但会做路径校验、先提示停掉进程，并在失败时给出原因
    （Windows 下 sqlite 文件被占用时删不掉）。
    """
    from yyzj.config import load_config
    var = load_config().var_dir
    if not argv or argv[0] != "--yes":
        print(f"将删除 {var}（本地库 yyzj.db、模型版本、仿真库 sim_remote.db 全部清空）。")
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


def cmd_eval_horizon(argv: list[str]) -> int:
    from rf_lstm.horizon_eval import main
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
    "bootstrap": cmd_bootstrap, "p5-import": cmd_p5_import, "sim": cmd_sim, "serve": cmd_serve,
    "trainer": cmd_trainer, "reset": cmd_reset, "test": cmd_test,
    "web-build": cmd_web_build, "eval-horizon": cmd_eval_horizon,
    "check": lambda argv: cmd_check(),
}


def _enable_ctrl_c() -> None:
    """Drop the "ignore Ctrl+C" handler that Windows installs for new process groups.

    The .bat launchers now run Python in the foreground of the console, so this is
    a no-op there. It stays as a safety net for anyone who starts the command via
    `start /b` (new process group, Ctrl+C disabled by default) or another wrapper
    that detaches the process: without it the simulator/serve/trainer would ignore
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
