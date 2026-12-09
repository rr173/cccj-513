#!/usr/bin/env python3
# Copyright 2026 The FontTools Authors. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Dependency free test runner for environments without pytest installed.

The real CI uses pytest; this runner implements the tiny subset of the
pytest API the plate font tests rely on (``raises``, ``fixture``,
``tmp_path``, ``capsys``) so the suite can also be executed with a plain
interpreter::

    python -I run_tests.py
"""

import contextlib
import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import traceback
import types

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.abspath(os.path.join(HERE, "..", "..", "Lib"))
for path in (LIB, HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

# --------------------------------------------------------------------- shim
try:
    import pytest  # type: ignore  # noqa: E402  (real pytest if available)
except ModuleNotFoundError:
    pytest = None

_HAVE_REAL_PYTEST = pytest is not None and hasattr(pytest, "fixture")


def _install_shim():
    shim = types.ModuleType("pytest")

    class _Raises:
        def __init__(self, expected):
            self.expected = expected
            self.value = None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            if exc_type is None:
                raise AssertionError(
                    "expected %s to be raised" % (self.expected,)
                )
            if not issubclass(exc_type, self.expected):
                return False
            self.value = exc
            return True

    def raises(expected):
        return _Raises(expected)

    class _Fixture:
        _is_shim_fixture = True

        def __init__(self, func):
            self.func = func
            self.__name__ = getattr(func, "__name__", "fixture")

        def __call__(self, *args, **kwargs):
            return self.func(*args, **kwargs)

    def fixture(*args, **kwargs):
        if args and callable(args[0]):
            return _Fixture(args[0])

        def decorator(func):
            return _Fixture(func)

        return decorator

    class _Capsys:
        def __init__(self):
            self._out = io.StringIO()
            self._err = io.StringIO()

        def readouterr(self):
            class _Result:
                def __init__(self, out, err):
                    self.out = out.getvalue()
                    self.err = err.getvalue()

            return _Result(self._out, self._err)

    shim.raises = raises
    shim.fixture = fixture
    shim._Capsys = _Capsys
    sys.modules["pytest"] = shim
    return shim


if not _HAVE_REAL_PYTEST:
    pytest = _install_shim()


# ----------------------------------------------------------------- runner
class _Collector:
    def __init__(self):
        self.fixtures = {}

    def collect_fixtures(self, module):
        for name in dir(module):
            value = getattr(module, name)
            if getattr(value, "_is_shim_fixture", False):
                self.fixtures[name] = value

    def build_fixture(self, name, tmp_root, cache, overrides=None):
        if name in cache:
            return cache[name]
        if overrides and name in overrides:
            cache[name] = overrides[name]
            return cache[name]
        if name == "tmp_path":
            value = pathlib.Path(tempfile.mkdtemp(dir=str(tmp_root)))
            cache[name] = value
            return value
        if name == "capsys":
            value = pytest._Capsys()
            cache[name] = value
            return value
        if name not in self.fixtures:
            raise KeyError("unknown fixture %r" % name)

        fixture = self.fixtures[name]
        code = fixture.func.__code__
        arg_names = fixture.func.__code__.co_varnames[: code.co_argcount]
        kwargs = {
            arg: self.build_fixture(arg, tmp_root, cache, overrides)
            for arg in arg_names
        }
        value = fixture.func(**kwargs)
        cache[name] = value
        return value


def _load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="platefont-tests-"))
    test_files = sorted(
        name
        for name in os.listdir(HERE)
        if name.endswith("_test.py")
    )

    collector = _Collector()
    modules = []
    for name in ("conftest", *[n[:-3] for n in test_files]):
        path = os.path.join(
            HERE, "conftest.py" if name == "conftest" else name + ".py"
        )
        module = _load_module(path, "platefont_test_" + name)
        collector.collect_fixtures(module)
        if name != "conftest":
            modules.append(module)

    passed = 0
    failed = []
    for module in modules:
        test_names = sorted(
            name
            for name in dir(module)
            if name.startswith("test_") and callable(getattr(module, name))
        )
        for test_name in test_names:
            test = getattr(module, test_name)
            code = test.__code__
            arg_names = code.co_varnames[: code.co_argcount]
            cache = {}
            captured = None
            try:
                kwargs = {
                    arg: collector.build_fixture(arg, tmp_root, cache)
                    for arg in arg_names
                }
                captured = cache.get("capsys")
                if captured is not None:
                    stack = contextlib.redirect_stdout(
                        captured._out
                    ), contextlib.redirect_stderr(captured._err)
                    for context in stack:
                        context.__enter__()
                else:
                    stack = ()
                test(**kwargs)
            except Exception:  # noqa: BLE001 - test runner reports all
                failed.append(
                    (module.__name__, test_name, traceback.format_exc())
                )
            else:
                passed += 1
            finally:
                for context in reversed(stack):
                    context.__exit__(None, None, None)

    for module_name, test_name, tb in failed:
        print("FAIL %s::%s" % (module_name, test_name), file=sys.stderr)
        print(tb, file=sys.stderr)

    total = passed + len(failed)
    print("=" * 60)
    print("%d passed, %d failed, %d total" % (passed, len(failed), total))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
