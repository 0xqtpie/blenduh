"""blendy — production Blender 5.x toolkit: ``import blendy as B``.

Placeholder entry point: re-exports the verified ``_compat`` foundation as flat verbs.
Tool modules (geometry, textures, materials, uv_inspect, camera, motion) are re-exported
automatically once they exist; a missing module is skipped, a broken one raises.
"""

from __future__ import annotations

import importlib
import importlib.util

from . import _compat
from ._compat import *  # noqa: F401,F403 - flat ergonomic verb surface
from ._compat import __all__ as _compat_all

__version__ = "0.1.0"

_TOOL_MODULES = ("geometry", "textures", "materials", "uv_inspect", "camera", "motion")

__all__ = list(_compat_all)

for _name in _TOOL_MODULES:
    if importlib.util.find_spec(f"{__name__}.{_name}") is None:
        continue
    _mod = importlib.import_module(f"{__name__}.{_name}")
    for _verb in getattr(_mod, "__all__", ()):
        globals()[_verb] = getattr(_mod, _verb)
        if _verb not in __all__:
            __all__.append(_verb)

if _compat.bpy is not None:
    _compat.check_blender_version()

del importlib, _name
