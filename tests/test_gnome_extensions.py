"""Test GNOME extension maintenance guards against GNOME 51 load failures.

Two vendored extensions failed to load on GNOME 51 in a booted image:

- GSConnect subclassed GjsPrivate.DBusImplementation, a final GType since
  GNOME 48, in both its Shell clipboard and its daemon's Wayland clipboard.
  The daemon threw "Cannot inherit from a final type" on every login.
- Dash to Dock v106 imported resource:///org/gnome/shell/ui/pointerWatcher.js,
  which GNOME 51 removed, so the dock never loaded.

These tests read the pinned submodule sources, so a pin moved back to an
affected revision fails here instead of in a booted VM.

Extension schemas must also be global: left in an extension's schemas/, the
image-wide glib-compile-schemas dropped common's dash-to-dock override and
GNOME opened the Activities overview at login.
"""

import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = ROOT / "system_files/shared/usr/share/gnome-shell/extensions"
GSCONNECT = EXTENSIONS / "gsconnect@andyholmes.github.io"
DASH_TO_DOCK = EXTENSIONS / "dash-to-dock@micxgx.gmail.com"
FINAL_SUBCLASS = "extends GjsPrivate.DBusImplementation"

_JS_COMMENT_OR_STRING = re.compile(
    r"'(?:\\.|[^'\\\n])*'"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|`(?:\\.|[^`\\])*`"
    r"|//[^\n]*"
    r"|/\*[\s\S]*?\*/",
)
_POINTER_WATCHER_SPEC = r"""['"`][^'"`\n]*ui/pointerWatcher\.js['"`]"""
_POINTER_WATCHER_REF = re.compile(
    rf"{_POINTER_WATCHER_SPEC}|\bimports\.ui\.pointerWatcher\b"
)
_WAYLAND_CALL = r"Meta\.is_wayland_compositor(?:\?\.)?\(\)(?:\s*\?\?\s*true)?"
_NO_EXPR_CONTINUATION = r"(?=[;\n]|$)(?!\s*(?:&&|\|\||\?\?|\?|[=!<>]))"
_WAYLAND_VAR_DECL = re.compile(
    rf"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*\(?\s*{_WAYLAND_CALL}\s*\)?\s*{_NO_EXPR_CONTINUATION}"
)
_X11_VAR_DECL = re.compile(
    rf"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*!\s*\(?\s*{_WAYLAND_CALL}\s*\)?\s*{_NO_EXPR_CONTINUATION}"
)


def _strip_js_comments(source: str) -> str:
    """Strip JS comments while preserving string/template literals and line numbers."""

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith("//"):
            return ""
        if token.startswith("/*"):
            newlines = token.count("\n")
            return "\n" * newlines if newlines else " "
        return token

    return _JS_COMMENT_OR_STRING.sub(_replace, source)


def _unguarded_pointer_watcher_imports(source: str) -> list[str]:
    """Return offending lines for pointerWatcher.js references without a Wayland guard.

    Static imports/exports, legacy imports, and unguarded dynamic `import(...)`
    calls all fail to load on GNOME 51 (which is Wayland-only and removed
    `ui/pointerWatcher.js`). Only a dynamic `import(...)` explicitly skipped
    when `Meta.is_wayland_compositor` indicates Wayland is accepted.
    """
    code = _strip_js_comments(source)
    refs = list(_POINTER_WATCHER_REF.finditer(code))
    if not refs:
        return []

    wayland_decls = _WAYLAND_VAR_DECL.findall(code)
    x11_decls = _X11_VAR_DECL.findall(code)
    all_decls = re.findall(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\b", code)
    wayland_vars = {
        name for name in wayland_decls if all_decls.count(name) == wayland_decls.count(name)
    }
    x11_vars = {
        name for name in x11_decls if all_decls.count(name) == x11_decls.count(name)
    }

    wayland_atoms = [_WAYLAND_CALL]
    if wayland_vars:
        wayland_atoms.append(
            r"\b(?:" + "|".join(re.escape(v) for v in sorted(wayland_vars)) + r")\b"
        )
    wayland_expr = r"(?:\(\s*)?(?:" + "|".join(wayland_atoms) + r")(?:\s*\))?"

    x11_atoms = [rf"!\s*{wayland_expr}"]
    if x11_vars:
        x11_atoms.append(
            r"\b(?:" + "|".join(re.escape(v) for v in sorted(x11_vars)) + r")\b"
        )
    x11_expr = r"(?:\(\s*)?(?:" + "|".join(x11_atoms) + r")(?:\s*\))?"

    dyn_import = rf"(?:await\s+)?import\s*\(\s*(?P<spec>{_POINTER_WATCHER_SPEC})\s*\)"
    expr_prefix = r"(?:^|(?<![=!<>])=|=>|[({,;]|\breturn\b)\s*"
    simple_stmt_prefix = r"(?:return\s+|[A-Za-z_$][\w$.]*\s*=\s*)?"

    guarded_patterns = (
        # isWayland ? null : await import(...)
        re.compile(rf"{expr_prefix}{wayland_expr}\s*\?\s*[^;:?{{}}]+?\s*:\s*{dyn_import}"),
        # !isWayland ? await import(...) : null
        re.compile(rf"{expr_prefix}{x11_expr}\s*\?\s*{dyn_import}\s*:"),
        # !isWayland && await import(...)
        re.compile(rf"{expr_prefix}{x11_expr}\s*&&\s*{dyn_import}"),
        # if (!isWayland) { ... await import(...) ... }
        re.compile(rf"\bif\s*\(\s*{x11_expr}\s*\)\s*\{{[^{{}}]*?{dyn_import}"),
        # if (!isWayland) PointerWatcher = await import(...)
        re.compile(rf"\bif\s*\(\s*{x11_expr}\s*\)\s*{simple_stmt_prefix}{dyn_import}"),
        # if (isWayland) { ... } else { ... await import(...) ... }
        re.compile(
            rf"\bif\s*\(\s*{wayland_expr}\s*\)\s*(?:\{{[^{{}}]*\}}|[^{{;]+;)"
            rf"\s*else\s*(?:\{{[^{{}}]*?|{simple_stmt_prefix}){dyn_import}"
        ),
    )

    allowed_spans = {
        match.span("spec")
        for pattern in guarded_patterns
        for match in pattern.finditer(code)
    }

    source_lines = source.splitlines()
    violations = []
    for ref in refs:
        if ref.span() not in allowed_spans:
            line_no = code.count("\n", 0, ref.start()) + 1
            violations.append(f"line {line_no}: {source_lines[line_no - 1].strip()}")
    return violations


class GnomeExtensionPatchTests(unittest.TestCase):
    def test_extension_state_helpers_follow_last_state_and_accept_active_states(self):
        helper = ROOT / "iso/scripts/extension-state.sh"
        cases = (
            ("State: ACTIVE\n", "ACTIVE", True),
            ("State: ENABLED\n", "ENABLED", True),
            ("State: ERROR\n", "ERROR", False),
            ("State: ACTIVE\nState: ERROR\n", "ERROR", False),
            ("no state\n", "", False),
        )
        command = (
            'source "$1"; '
            'state="$(extension_state_from_info)"; '
            'printf "%s\\n" "$state"; '
            'extension_state_is_active "$state"'
        )
        for info, expected_state, expected_active in cases:
            with self.subTest(info=info):
                result = subprocess.run(
                    ["bash", "-c", command, "extension-state-test", str(helper)],
                    input=info,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.stdout.rstrip("\n"), expected_state)
                self.assertEqual(result.returncode, 0 if expected_active else 1)

    def test_build_script_guards_the_gsconnect_final_type(self):
        script = (ROOT / "scripts/build-gnome-extensions.sh").read_text()
        self.assertIn(f'grep -rn "{FINAL_SUBCLASS}" "${{gsconnect_dir}}/src"', script)

    def test_gsconnect_does_not_subclass_the_final_type(self):
        # The Shell clipboard, the daemon's Wayland clipboard and the D-Bus
        # utilities all subclassed it before v73; check the whole tree.
        sources = sorted((GSCONNECT / "src").rglob("*.js"))
        if not sources:
            self.skipTest("gsconnect submodule not initialized")
        for path in sources:
            with self.subTest(path=str(path.relative_to(GSCONNECT))):
                self.assertNotIn(FINAL_SUBCLASS, path.read_text(encoding="utf-8"))

    def test_dash_to_dock_does_not_import_the_removed_pointer_watcher(self):
        sources = sorted(DASH_TO_DOCK.rglob("*.js"))
        if not sources:
            self.skipTest("dash-to-dock submodule not initialized")
        # Both static imports/exports and unguarded dynamic imports of
        # ui/pointerWatcher.js fail to load on GNOME 51. Only a dynamic import
        # guarded by a Wayland check (skipped on Wayland-only GNOME 51) is safe.
        for path in sources:
            with self.subTest(path=str(path.relative_to(DASH_TO_DOCK))):
                self.assertEqual(
                    _unguarded_pointer_watcher_imports(path.read_text(encoding="utf-8")),
                    [],
                )

    def test_pointer_watcher_guard_rejects_static_and_unguarded_dynamic_imports(self):
        spec = "'resource:///org/gnome/shell/ui/pointerWatcher.js'"
        rejected = (
            ("static import", f"import * as PointerWatcher from {spec};"),
            ("static export", f"export * as PointerWatcher from {spec};"),
            ("side-effect import", f"import {spec};"),
            (
                "multiline static import",
                f"import {{\n    getPointerWatcher,\n}} from {spec};",
            ),
            (
                "top-level unguarded dynamic import",
                f"const X = await import({spec});",
            ),
            (
                "bare dynamic import double quotes",
                'import("resource:///org/gnome/shell/ui/pointerWatcher.js");',
            ),
            (
                "indirect dynamic import via path variable",
                f"const mod = {spec};\nconst X = await import(mod);",
            ),
            ("legacy gjs import", "const PointerWatcher = imports.ui.pointerWatcher;"),
            (
                "inverted ternary loads on wayland",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const PointerWatcher = isWayland ? await import({spec}) : null;",
            ),
            (
                "negated wayland ternary loads on wayland",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const PointerWatcher = !isWayland ? null : await import({spec});",
            ),
            (
                "unsafe fallback defaults to x11",
                "const isWayland = Meta.is_wayland_compositor?.() ?? false;\n"
                f"const PointerWatcher = isWayland ? null : await import({spec});",
            ),
            (
                "unbacked guard variable",
                "const isWayland = false;\n"
                f"const PointerWatcher = isWayland ? null : await import({spec});",
            ),
            (
                "weakened guard with logical and",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const PointerWatcher = flag && isWayland ? null : await import({spec});",
            ),
            (
                "weakened guard across newline",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const PointerWatcher = flag &&\n    isWayland ? null : await import({spec});",
            ),
            (
                "commented-out guard",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                "// isWayland ? null :\n"
                f"const PointerWatcher = await import({spec});",
            ),
            (
                "import after if block",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                "if (!isWayland) {\n    doSomething();\n}\n"
                f"const PointerWatcher = await import({spec});",
            ),
            (
                "guarded import plus second unguarded import",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const A = isWayland ? null : await import({spec});\n"
                f"const B = await import({spec});",
            ),
        )
        for label, source in rejected:
            with self.subTest(case=label):
                self.assertTrue(_unguarded_pointer_watcher_imports(source))

    def test_pointer_watcher_guard_allows_wayland_guarded_dynamic_imports(self):
        spec = "'resource:///org/gnome/shell/ui/pointerWatcher.js'"
        allowed = (
            (
                "upstream dash-to-dock ternary",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                "const PointerWatcher = isWayland\n"
                "    ? null\n"
                f"    : await import({spec});",
            ),
            (
                "inline Meta.is_wayland_compositor ternary",
                f"const PointerWatcher = (Meta.is_wayland_compositor?.() ?? true) ? null : await import({spec});",
            ),
            (
                "negated ternary",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const PointerWatcher = !isWayland ? await import({spec}) : null;",
            ),
            (
                "short-circuit logical and",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                f"const PointerWatcher = !isWayland && await import({spec});",
            ),
            (
                "braced if guard",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                "let PointerWatcher = null;\n"
                "if (!isWayland) {\n"
                f"    PointerWatcher = await import({spec});\n"
                "}",
            ),
            (
                "single-statement if guard",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                "let PointerWatcher = null;\n"
                "if (!isWayland)\n"
                f"    PointerWatcher = await import({spec});",
            ),
            (
                "if-else guard",
                "const isWayland = Meta.is_wayland_compositor?.() ?? true;\n"
                "let PointerWatcher = null;\n"
                "if (isWayland) {\n"
                "    PointerWatcher = null;\n"
                "} else {\n"
                f"    PointerWatcher = await import({spec});\n"
                "}",
            ),
            (
                "x11 const binding",
                "const isX11 = !(Meta.is_wayland_compositor?.() ?? true);\n"
                f"const PointerWatcher = isX11 ? await import({spec}) : null;",
            ),
            (
                "comment mentioning removed module",
                f"// GNOME 51 removed {spec} on Wayland.",
            ),
        )
        for label, source in allowed:
            with self.subTest(case=label):
                self.assertEqual(_unguarded_pointer_watcher_imports(source), [])


class ExtensionSchemaTests(unittest.TestCase):
    """The build installs every extension schema globally and the installed
    verifier rejects any extension-local schemas/ left behind."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.extensions = self.tmp / "extensions"
        self.system = self.tmp / "schemas"
        self.system.mkdir()
        self.log = self.tmp / "compile.log"

    def extension(self, uuid, *files):
        folder = self.extensions / uuid
        folder.mkdir(parents=True)
        (folder / "metadata.json").write_text("{}")
        for name in files:
            path = folder / "schemas" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(name)
        return folder

    def install_schemas(self, compile_status=0):
        script = (ROOT / "scripts/build-gnome-extensions.sh").read_text()
        start = script.index("system_schemas=")
        block = script[start:script.index("\ndone\n", start) + len("\ndone\n")]
        block = block.replace("/usr/share/gnome-shell/extensions", str(self.extensions))
        block = block.replace("/usr/share/glib-2.0/schemas", str(self.system))
        stub = f'glib-compile-schemas() {{ printf "%s\\n" "$*" >> "{self.log}"; return {compile_status}; }}\n'
        return subprocess.run(["bash", "-euo", "pipefail", "-c", stub + block], capture_output=True, text=True)

    def test_schemas_are_validated_installed_globally_and_removed_locally(self):
        dock = self.extension("dock@example.org", "org.example.dock.gschema.xml", "gschemas.compiled", "meson.build")
        plain = self.extension("plain@example.org")
        result = self.install_schemas()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), f"--strict --dry-run {dock}/schemas/\n")
        installed = self.system / "org.example.dock.gschema.xml"
        self.assertEqual(installed.read_text(), "org.example.dock.gschema.xml")
        self.assertEqual(installed.stat().st_mode & 0o777, 0o644)
        self.assertEqual(sorted(path.name for path in self.system.iterdir()), ["org.example.dock.gschema.xml"])
        self.assertFalse((dock / "schemas").exists())
        self.assertTrue((plain / "metadata.json").is_file())

    def test_an_existing_global_schema_is_never_overwritten(self):
        self.extension("dock@example.org", "org.example.dock.gschema.xml")
        (self.system / "org.example.dock.gschema.xml").write_text("system")
        result = self.install_schemas()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("org.example.dock.gschema.xml is already installed", result.stderr)
        self.assertEqual((self.system / "org.example.dock.gschema.xml").read_text(), "system")

    def test_a_compiled_only_schema_directory_fails(self):
        self.extension("dock@example.org", "gschemas.compiled")
        result = self.install_schemas()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("has no .gschema.xml to install globally", result.stderr)

    def test_an_invalid_schema_fails_before_anything_is_installed(self):
        dock = self.extension("dock@example.org", "org.example.dock.gschema.xml")
        result = self.install_schemas(compile_status=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.system.iterdir()), [])
        self.assertTrue((dock / "schemas").is_dir())

    def test_installed_verifier_rejects_extension_local_schemas(self):
        root = self.tmp / "image"
        script = root / "libexec/verify.py"
        script.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "scripts/verify-gnome-extensions.py", script)
        spec = importlib.util.spec_from_file_location("installed_verifier", script)
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)
        extensions = root / "usr/share/gnome-shell/extensions"
        for uuid in verifier.SOURCE_EXTENSIONS:
            (extensions / uuid).mkdir(parents=True)
            (extensions / uuid / "metadata.json").write_text('{"shell-version": ["51"]}')
        records = [{"uuid": uuid} for uuid in verifier.SOURCE_EXTENSIONS]
        env = dict(os.environ, GNOME_EXTENSION_PROVENANCE=json.dumps(records))
        command = ["python3", str(script), "--root", str(root)]
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        schemas = extensions / "dash-to-dock@micxgx.gmail.com/schemas"
        schemas.mkdir()
        (schemas / "gschemas.compiled").write_text("")
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{schemas}: extension-local schemas mask the global ones", result.stderr)


if __name__ == "__main__":
    unittest.main()
