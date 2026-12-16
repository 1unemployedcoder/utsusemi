# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (a package of a few modules written here).
"""The digest of the code a set of definitions reaches (utsusemi.common.codedigest): a change to a definition the roots
reach changes it (through attributes, re-exports, imports inside functions, a module used whole, a decorator's
registry, an extension's C sources and build flags); a change to one they do not reach, to a docstring, a comment or
the layout, to what only an annotation or a `TYPE_CHECKING` import names, or to a global a parameter hides, keeps it."""

from __future__ import annotations

from pathlib import Path

import pytest

from utsusemi.common import codedigest as cd

FILES = {
    "__init__.py": '"""The package."""\nfrom .a import used\n',
    "a.py": '''"""Module a."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import b
from .c import helper

if TYPE_CHECKING:
    from . import d

CONST = 3


def used(x: d.Thing) -> int:
    """Uses helper, b.VALUE and CONST."""
    return helper(x) + b.VALUE + CONST  # a comment


def unused() -> int:
    return b.OTHER


def shadow(helper: int) -> int:
    return helper


def comprehension(items: list[int]) -> tuple[list[int], int]:
    return [helper for helper in items], helper(1)


def lazy() -> int:
    from . import e

    return e.f()


def whole() -> object:
    return b


def native() -> bytes:
    from . import _native

    return _native.go()
''',
    "b.py": "VALUE = 1\nOTHER = 2\n",
    "c.py": "def helper(x):\n    return x\n",
    "d.py": "class Thing:\n    pass\n",
    "e.py": "def f():\n    return 1\n\n\ndef g():\n    return 2\n",
    "reg.py": (
        "TABLE = {}\n\n\ndef register(f):\n    TABLE[f.__name__] = f\n    return f\n\n\n@register\ndef one():\n"
        "    return 1\n"
    ),
    "user.py": "from . import reg\n\n\ndef call():\n    return reg.TABLE['one']()\n",
    "_native.c": "/* the extension */\n",
}


def _tree(tmp: Path) -> Path:
    for name, text in FILES.items():
        (tmp / "pkg" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp / "pkg" / name).write_text(text, encoding="utf-8")
    (tmp / "setup.py").write_text("FLAGS = ['-O2']\n", encoding="utf-8")
    return tmp


def _digest(tmp: Path, *roots: cd.Root) -> str:
    return cd.digest(roots, package="pkg", root=tmp / "pkg", setup=tmp / "setup.py")


def _edit(tmp: Path, name: str, old: str, new: str) -> None:
    p = tmp / name
    text = p.read_text(encoding="utf-8")
    assert old in text, (name, old)
    p.write_text(text.replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize(
    ("root", "file", "old", "new"),
    [
        (("pkg.a", "used"), "pkg/a.py", "+ CONST", "- CONST"),  # its own body
        (("pkg.a", "used"), "pkg/b.py", "VALUE = 1", "VALUE = 5"),  # `b.VALUE`: a name through an attribute
        (("pkg.a", "used"), "pkg/c.py", "return x", "return -x"),  # `from .c import helper`
        (("pkg.a", "used"), "pkg/a.py", "CONST = 3", "CONST = 4"),  # a global of its module
        (("pkg", "used"), "pkg/c.py", "return x", "return -x"),  # re-exported by the package
        (("pkg.a", "comprehension"), "pkg/c.py", "return x", "return -x"),  # a comprehension's target hides only there
        (("pkg.a", "lazy"), "pkg/e.py", "return 1", "return 3"),  # an import inside the function
        (("pkg.a", "whole"), "pkg/b.py", "OTHER = 2", "OTHER = 7"),  # a module used whole
        (("pkg.user", "call"), "pkg/reg.py", "return 1", "return 9"),  # a decorator's registry runs on import
        (("pkg.a", "native"), "pkg/_native.c", "extension", "extension, changed"),  # its C sources
        (("pkg.a", "native"), "setup.py", "-O2", "-O3"),  # its build flags
    ],
)
def test_a_change_the_roots_reach_changes_the_digest(
    tmp_path: Path, root: cd.Root, file: str, old: str, new: str
) -> None:
    tmp = _tree(tmp_path)
    before = _digest(tmp, root)
    _edit(tmp, file, old, new)
    assert _digest(tmp, root) != before, f"a change to {file} that {root} reaches kept the digest"


@pytest.mark.parametrize(
    ("root", "file", "old", "new"),
    [
        (("pkg.a", "used"), "pkg/a.py", "return b.OTHER", "return -b.OTHER"),  # a function it does not call
        (("pkg.a", "used"), "pkg/b.py", "OTHER = 2", "OTHER = 7"),  # a global of a module it uses, not this one
        (("pkg.a", "used"), "pkg/a.py", "Uses helper", "Takes helper"),  # a docstring
        (("pkg.a", "used"), "pkg/a.py", "# a comment", "# another comment"),  # a comment
        (("pkg.a", "used"), "pkg/a.py", "helper(x) + b.VALUE", "helper( x )  +  b.VALUE"),  # the layout
        (("pkg.a", "used"), "pkg/d.py", "pass", "x = 1"),  # named by an annotation and a TYPE_CHECKING import only
        (("pkg.a", "shadow"), "pkg/c.py", "return x", "return -x"),  # a parameter hides the global
        (("pkg.a", "lazy"), "pkg/e.py", "return 2", "return 3"),  # the imported module's other function
        (("pkg.a", "used"), "pkg/_native.c", "extension", "extension, changed"),  # no extension reached
    ],
)
def test_a_change_the_roots_do_not_reach_keeps_the_digest(
    tmp_path: Path, root: cd.Root, file: str, old: str, new: str
) -> None:
    tmp = _tree(tmp_path)
    before = _digest(tmp, root)
    _edit(tmp, file, old, new)
    assert _digest(tmp, root) == before, f"a change to {file} that {root} does not reach changed the digest"


def test_a_root_the_package_does_not_hold_fails_and_one_outside_it_adds_nothing(tmp_path: Path) -> None:
    tmp = _tree(tmp_path)
    with pytest.raises(cd.CodeDigestError, match="no definition 'gone'"):
        _digest(tmp, ("pkg.a", "gone"))
    assert _digest(tmp, ("pkg.a", "used"), ("test_elsewhere", "Fake")) == _digest(tmp, ("pkg.a", "used"))
