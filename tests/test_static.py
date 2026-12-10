"""No-Qt tests: syntax, undefined names (catches the missing-import bug class),
squircle geometry and the encryption vault.   Run:  python -m unittest discover tests"""
import ast
import builtins
import glob
import os
import shutil
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "rama")
FILES = sorted(glob.glob(os.path.join(PKG, "*.py")))


def undefined_names(path):
    t = ast.parse(open(path, encoding="utf-8").read())
    defined = set(dir(builtins)) | {"__file__"}
    for n in ast.walk(t):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                defined.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            defined.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            defined.add(n.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            defined.add(n.name)
        elif isinstance(n, ast.arg):
            defined.add(n.arg)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            defined.update(n.names)
    return {n.id for n in ast.walk(t)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in defined}


class StaticChecks(unittest.TestCase):
    def test_every_module_compiles(self):
        for f in FILES:
            compile(open(f, encoding="utf-8").read(), f, "exec")

    def test_no_undefined_names(self):
        for f in FILES:
            self.assertEqual(undefined_names(f), set(), os.path.basename(f))

    def test_clipboard_panel_imports_qframe(self):       # the reported regression
        src = open(os.path.join(PKG, "clipboard_panel.py"), encoding="utf-8").read()
        self.assertIn("QFrame", src.split("class ClipboardPanel")[0])


class Vault(unittest.TestCase):
    def setUp(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography not installed")
        self.tmp = tempfile.mkdtemp()
        self._missing = object()
        self._previous_modules = {
            name: sys.modules.get(name, self._missing)
            for name in ("rama", "rama.config", "rama.vault")
        }
        pkg = types.ModuleType("rama")
        pkg.__path__ = [PKG]
        sys.modules["rama"] = pkg
        cfg = types.ModuleType("rama.config")
        cfg.DATA_DIR = self.tmp
        sys.modules["rama.config"] = cfg
        sys.modules.pop("rama.vault", None)
        import importlib
        self.vault = importlib.import_module("rama.vault")
        self.vault._tried = True                     # skip OS keychain in tests
        from cryptography.fernet import Fernet
        self.vault._fernet = Fernet(Fernet.generate_key())

    def tearDown(self):
        for name, module in self._previous_modules.items():
            if module is self._missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        shutil.rmtree(self.tmp)

    def test_roundtrip_and_legacy(self):
        v = self.vault
        enc = v.encrypt_text('[{"text": "secret"}]')
        self.assertTrue(v.is_encrypted(enc))
        self.assertNotIn("secret", enc)
        self.assertEqual(v.decrypt_text(enc), '[{"text": "secret"}]')
        self.assertEqual(v.decrypt_text('[1, 2]'), '[1, 2]')   # legacy plain file

    def test_wrong_key_fails(self):
        from cryptography.fernet import Fernet
        enc = self.vault.encrypt_text("x")
        self.vault._fernet = Fernet(Fernet.generate_key())
        with self.assertRaisesRegex(
                self.vault.DataAuthenticationError,
                "key does not match.*damaged"):
            self.vault.decrypt_text(enc)


if __name__ == "__main__":
    unittest.main()
