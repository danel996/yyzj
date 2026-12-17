# -*- coding: utf-8 -*-
"""验证 deploy 包的服务端授权闸门是否在 Nuitka pyd 内生效。

需在重编 pyd 之后运行：
    .pixi\\envs\\default\\python.exe tools\\verify_deploy_gate.py

原理：按 deploy 规则搭一个临时目录树，绕过 run.py 直接加载 create_app
（等价于 uvicorn 以 factory 方式启动）。期望无 config/license.lic 时被
LicenseError 拦截。

脚本同时检测 pyd 内的 create_app 是否真的带 license 闸门：若仍是改动前
的旧 pyd，会明确提示需要重编，而不是把"放行"误判成授权逻辑失效。

退出码：0 = 闸门生效；1 = 闸门未拦截；2 = 前置条件不满足（缺 pyd / 旧 pyd）。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import package  # noqa: E402

PROBE = textwrap.dedent('''\
    import sys
    from pathlib import Path

    import yyzj.license as lic
    from yyzj.config import load_config
    from yyzj.server.app import create_app

    gate = "license" in create_app.__globals__
    pem = lic.PUBLIC_KEY_PEM
    print("GATE=" + str(gate).lower())
    print("PEM_LEN=" + str(len(pem) if isinstance(pem, str) else len(pem)))
    print("LIC_PATH=" + str((Path.cwd() / "config" / "license.lic").resolve()))

    if not gate:
        print("RESULT=STALE_PYD")
        sys.exit(0)

    try:
        cfg = load_config()
        create_app(cfg)
        print("RESULT=BYPASS")
    except lic.LicenseError as e:
        print("RESULT=BLOCKED")
        print("MSG=" + str(e))
    except Exception as e:
        # 旧 pyd 里的 integrity 仍找 yyzj/pyd_hashes.json；新布局（清单在包根、无 yyzj/）
        # 下会报"既无 .pyd 也无 license.py"，说明 pyd 未随 integrity 改动重编。
        if type(e).__name__ == "IntegrityError" and ("既无" in str(e) or "license.py 回退" in str(e)):
            print("RESULT=STALE_MANIFEST")
            print("MSG=" + str(e))
        else:
            print("RESULT=OTHER")
            print("MSG=" + type(e).__name__ + ": " + str(e))
''')


def main() -> int:
    built = ROOT / "build" / "nuitka-yyzj"
    pyds = sorted(built.glob("yyzj*.pyd"))
    if not pyds:
        print(f"[FAIL] 缺少 {built}\\yyzj*.pyd，请先运行 tools\\build-yyzj-nuitka.bat")
        return 2
    print(f"[info] pyd: {pyds[0].name}  ({pyds[0].stat().st_size} bytes)")

    with tempfile.TemporaryDirectory(prefix="yyzj-gate-") as td:
        stage = Path(td) / "stage"
        shutil.copytree(ROOT, stage, ignore=package._deploy_ignore, symlinks=True)
        package.install_nuitka_pyd(stage)
        package.compile_sources_to_pyc(stage)
        package.rewrite_bat_entries(stage)

        # 闸门口径固定为 config/license.lic；确保临时目录里没有它。
        lic_file = stage / "config" / "license.lic"
        if lic_file.exists():
            lic_file.unlink()

        probe = stage / "_gate_probe.py"
        probe.write_text(PROBE, encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(probe)], cwd=str(stage),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        )

    info: dict[str, str] = {}
    for line in (r.stdout or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k] = v

    print(f"[info] pyd 内 create_app 含 license 闸门: {info.get('GATE', '?')}")
    print(f"[info] pyd 内公钥长度: {info.get('PEM_LEN', '?')}")
    print(f"[info] 授权文件路径: {info.get('LIC_PATH', '?')}")

    result = info.get("RESULT")
    if result == "STALE_PYD":
        print("\n[FAIL] 当前 pyd 是旧版：create_app 内没有 license 闸门。")
        print("       源码已改但尚未编进 pyd。请运行 tools\\build-yyzj-nuitka.bat 重编后重跑本脚本。")
        return 2
    if result == "STALE_MANIFEST":
        print("\n[FAIL] 当前 pyd 是旧版：integrity 仍按老布局找 yyzj/pyd_hashes.json。")
        print(f"       探针消息：{info.get('MSG', '')}")
        print("       源码已把清单移到包根并删除 yyzj/，但改动尚未编进 pyd。")
        print("       请运行 tools\\build-yyzj-nuitka.bat 重编后重跑本脚本。")
        return 2
    if result == "BLOCKED":
        print(f"\n[PASS] 绕过 run.py 直接起服务被授权闸门拦截：{info.get('MSG', '')}")
        return 0
    if result == "BYPASS":
        print("\n[FAIL] create_app 未拦截无授权启动——闸门未生效。")
        return 1

    print(f"\n[FAIL] 未能判定（RESULT={result}, exit={r.returncode}）。")
    if info.get("MSG"):
        print("       探针消息:", info["MSG"])
    if r.stderr:
        print("       探针 stderr（尾部）:")
        print("\n".join(r.stderr.splitlines()[-10:]))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
