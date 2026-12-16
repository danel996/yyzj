"""统一启动入口。直接使用项目自带的解释器 .pixi/envs/default/python.exe，不需要系统装 Python。

用法（在本文件所在目录执行，Windows 下 .bat 是同样命令的双击版本）：

    python run.py serve       # 大屏 + API：http://127.0.0.1:8000/
    python run.py check       # 自检：解释器、依赖、配置库、工作面、前端产物
    python run.py test        # 运行 pytest
    python run.py web-build   # 构建前端（需要 Node.js，产物已在仓库内）

开发/应急命令：

    python run.py trainer ... # 训练器 CLI；现场请用页面“系统运维”
    python run.py sim ...     # OPC mock：逐刀回放 40109 真实数据（等 serve 的开始指令，--start-cut 可跳过等待）
    python run.py reset ...   # 删除运行数据；现场请用页面的清空/删除操作

所有命令都支持 `--config-db <path>`（默认 `config/yyzj.db`）；不再读取 TOML。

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
    ("joblib", "joblib"), ("lightgbm", "lightgbm"), ("torch", "torch"),
    ("asyncua", "asyncua"),
    ("python_multipart", "python-multipart"),
]
# TensorFlow 2.20 没有 3.13 以上、3.9 以下的官方轮子
MIN_MINOR, MAX_MINOR = 10, 13

COMMANDS = {
    "bootstrap": "导入历史数据并训练初始模型",
    "sim": "启动 OPC UA mock 服务器（本地演示）",
    "serve": "大屏 + API 服务",
    "trainer": "训练器（默认 daemon；可跟 bootstrap / once）",
    "reset": "清空运行数据 var/（可 --face 只清某面）",
    "export": "导出当前工作面的全部刀为标准逐刀表（xlsx）",
    "test": "运行测试",
    "check": "环境与配置自检",
    "web-build": "构建前端 web/dist（需要 Node.js）",
    "eval-horizon": "多步预测误差增长评估（研究用）",
    "machine-code": "导出本机机器码（用于申请序列号）",
    "activate": "输入序列号激活本机授权",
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
    config_db = None
    if "--config-db" in argv:
        i = argv.index("--config-db")
        if i + 1 >= len(argv):
            print("× --config-db 需要一个路径")
            return 1
        config_db = argv[i + 1]
    kind = interpreter_kind()
    # 自检输出经常被截图/贴进工单：项目内的路径一律按项目根目录截断成相对路径
    try:
        from yyzj.logs import strip_project_path
    except Exception:                    # 连日志模块都坏了也要能把自检跑完
        def strip_project_path(text):
            return str(text)
    print(f"解释器：{strip_project_path(sys.executable)}（{kind}）")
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
        cfg = load_config(config_db=config_db)
        from yyzj.core.algorithms import enabled_algorithms
        print(f"√ 配置库 {strip_project_path(cfg.config_db)}：默认工作面 {cfg.app.default_face or '（空）'}，"
              f"监听 {cfg.server.host}:{cfg.server.port}")
        from yyzj.ingest.recognizer import plugins
        specs = plugins.scan()
        print(f"√ 识别器 {len(specs)} 个：" + ("、".join(specs) or "无") + "（recognizers/）")
        for rec_id, reason in plugins.load_errors().items():
            print(f"× 识别器 {rec_id} 加载失败，已跳过：{reason}")
            ok = False
        # 冒烟：真喂一段合成分钟数据把判刀函数跑一遍。插件能导入不代表判刀能执行
        # （2026-11-21 现场 40108 少导入 nanarr，判刀每周期抛 NameError，14 小时没出刀）。
        from yyzj.ingest.recognizer import smoke
        passed, failed = smoke.check_all()
        for item in passed:
            print(f"√ 识别器 {item['id']} 冒烟通过：" + (
                f"{item['decisions']} 次判刀、候选刀 {item['events']} 条"
                if item["warmup"] else f"逐刀快照，候选刀 {item['events']} 条"))
        for rec_id, reason in failed.items():
            print(f"× 识别器 {rec_id} 冒烟失败（判刀跑不通）：{reason}")
            ok = False
        if not cfg.face_ids:
            print("· 还没有工作面；启动 serve 后打开页面新建第一个工作面")
        for fid in cfg.face_ids:
            fc = cfg.for_face(fid)
            rec_id = getattr(fc.recognizer, "id", None) or plugins.DEFAULT_ID
            if rec_id not in specs:
                print(f"× face={fid} 使用的识别器 {rec_id} 不存在或加载失败；该面 OPC 任务将无法启动")
                ok = False
            print(f"  · face={fid} {fc.face.name or '-'}：{fc.face.n_supports} 台支架，"
                  f"source=opcua，算法={', '.join(enabled_algorithms(fc)) or '无'}")
            print(f"    {fc.db_path.exists() and '√' or '·'} 本地库 {strip_project_path(fc.db_path)}")
            try:
                from yyzj.storage.db import Db
                if fc.db_path.exists():
                    cuts = Db(fc.db_path).max_cut(fid)
                    print(f"    {'√' if cuts else '·'} 历史/实时数据 已入库 {cuts} 刀")
            except Exception:
                pass
        if (cfg.path("web") / "dist" / "index.html").exists():
            print("√ 前端产物 web/dist 已就绪")
        else:
            print("· 未找到 web/dist，serve 只提供 API；请先执行 web-build 构建大屏")
    except Exception:
        print("× 读取配置失败：")
        traceback.print_exc()
        ok = False
    try:
        from yyzj import license
        status = license.license_status(argv, config_db)
        print(f"{'√' if status == '有效' else '·'} 授权状态：{status}")
        if status not in ("有效", "授权未启用（开发模式）"):
            ok = False
    except Exception:
        pass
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
    "recognizer": "按面训练切刀识别模型：--face <id> [--force]",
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
    config_db = None
    if "--config-db" in argv:
        i = argv.index("--config-db")
        if i + 1 < len(argv):
            config_db = argv[i + 1]
    cfg = load_config(config_db=config_db)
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


def cmd_eval_horizon(argv: list[str]) -> int:
    from algorithms.rf_lstm.horizon_eval import main
    return main(argv) or 0


def _face_config(argv: list[str]):
    """解析 --config-db / --face，返回该工作面的独立 Config。"""
    from yyzj.config import load_config
    config_db = None
    if "--config-db" in argv:
        i = argv.index("--config-db")
        if i + 1 < len(argv):
            config_db = argv[i + 1]
    face = None
    if "--face" in argv:
        i = argv.index("--face")
        if i + 1 >= len(argv):
            raise SystemExit("--face 需要一个工作面 id")
        face = argv[i + 1]
    cfg = load_config(config_db=config_db)
    if face is None:
        face = cfg.app.default_face or (cfg.face_ids[0] if cfg.face_ids else "")
    if not face or face not in cfg.face_ids:
        raise SystemExit(f"未知或未指定工作面：{face!r}；可用 --face 指定，"
                         f"现有工作面：{', '.join(cfg.face_ids) or '（空）'}")
    return cfg.for_face(face)


def cmd_export(argv: list[str]) -> int:
    from yyzj.core import exporter
    from yyzj.storage.db import Db
    fc = _face_config(argv)
    out = None
    if "--out" in argv:
        i = argv.index("--out")
        if i + 1 >= len(argv):
            raise SystemExit("--out 需要一个文件路径")
        out = argv[i + 1]
    try:
        path = exporter.export_to_file(fc, Db(fc.db_path), out)
    except ValueError as exc:
        print(f"× {exc}")
        return 1
    try:
        from yyzj.logs import strip_project_path
    except Exception:
        strip_project_path = str
    print(f"√ 已导出：{strip_project_path(path)}")
    return 0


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


def cmd_machine_code(argv: list[str]) -> int:
    from yyzj import license
    print(license.machine_code())
    return 0


def cmd_activate(argv: list[str]) -> int:
    from yyzj import license

    argv = list(argv or [])
    serial = None
    i = 0
    while i < len(argv):
        if argv[i] in ("--license", "--config-db"):
            i += 2
            continue
        if not argv[i].startswith("-"):
            serial = argv[i]
            break
        i += 1
    if not serial:
        print("× 请提供序列号：run.py activate <序列号>")
        return 2
    try:
        license.activate(serial, argv, None)
    except license.LicenseError as exc:
        print(f"× {exc}")
        return 2
    print("√ 已激活")
    return 0


HANDLERS = {
    "bootstrap": cmd_bootstrap, "sim": cmd_sim, "serve": cmd_serve,
    "trainer": cmd_trainer, "reset": cmd_reset, "test": cmd_test,
    "export": cmd_export,
    "web-build": cmd_web_build, "eval-horizon": cmd_eval_horizon,
    "check": cmd_check,
    "machine-code": cmd_machine_code, "activate": cmd_activate,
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
        if cmd not in ("check", "machine-code", "activate", "web-build", "test"):
            from yyzj import license
            try:
                license.check_license(rest, None)
            except license.LicenseError as exc:
                print(f"× {exc}")
                return 2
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
