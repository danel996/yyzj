# -*- coding: utf-8 -*-
"""向 deploy 包的 .pixi site-packages 注入 Python 启动钩子。

只对 `python run.py ...` 生效；放行命令与 run.py 入口一致。dev 环境不注入。
"""
from __future__ import annotations

import sys
from pathlib import Path

ALLOWED = ("check", "machine-code", "activate", "web-build", "test")

HOOK = '''# 由 yyzj 打包流程生成；仅在 run.py 入口校验授权。
import sys
_ALLOWED = {allowed}
_arg = sys.argv[1] if len(sys.argv) > 1 else ""
if _arg.replace("/", "\\\\").endswith("run.py"):
    _cmd = sys.argv[2] if len(sys.argv) > 2 else ""
    if _cmd and _cmd not in _ALLOWED:
        try:
            from yyzj.license import check_license
            check_license(sys.argv[3:], None)
        except SystemExit:
            raise
        except Exception as _exc:
            print("× 授权校验失败：" + str(_exc))
            raise SystemExit(2)
'''.format(allowed=repr(ALLOWED))


def inject(site_packages: Path) -> Path:
    target = Path(site_packages) / "sitecustomize.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(HOOK, encoding="utf-8")
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: inject_sitecustomize.py <site-packages>")
    print(inject(Path(sys.argv[1])))
