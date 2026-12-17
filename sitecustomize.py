"""Deploy only: make ``python -m yyzj.*`` work with the Nuitka single-pyd build.

Nuitka's module loader has no ``get_code``, which ``runpy`` calls for ``-m``.
The compiled code still spawns ``python -m yyzj.trainer ...`` children; without
this shim they die before the trainer starts. Harmless for normal source runs.
"""
import importlib.util
import runpy

_orig_get_module_details = runpy._get_module_details


def _get_module_details(mod_name, error=ImportError):
    try:
        return _orig_get_module_details(mod_name, error)
    except AttributeError as exc:
        if "get_code" not in str(exc):
            raise
        code = compile(
            "import sys\n"
            "from %s import main\n"
            "sys.exit(main())\n" % mod_name,
            "<%s>" % mod_name,
            "exec",
        )
        return mod_name, importlib.util.find_spec(mod_name), code


runpy._get_module_details = _get_module_details
