"""Extension dconf defaults must match shipped GSettings schema paths.

Extension dconf keyfiles set defaults for shell extensions that declare their
own GSettings schemas. GNOME resolves a key by the schema's declared `path`,
not the extension's UUID folder name, so a dconf section header only takes
effect when it equals the `path=` of a schema an extension actually ships. A
header that points at a path no schema declares is silently ignored: the key
falls back to the extension's compiled default.

`/etc/dconf/db/distro.d/08-dakota-extension-defaults` moved out of
`system_files/` into the factory's `dakota-config-custom-command-menu-dconf`
RPM (#1297). Because that file only exists in the composed image, the in-image
verifier (`scripts/verify-desktop-contract.py`, via `[gsettings].dconf_files`
in `contracts/bluefin-desktop.toml`) enforces every section header in both
`08-dakota-extension-defaults` and `04-bluefin-custom-command-menu` against
`/usr/share/glib-2.0/schemas/*.gschema.xml`.

This host-side suite enforces the source-repo half and fails closed on missing
or empty keyfiles (never using `configparser.read`, which silently ignores a
missing file):
- `08-dakota-extension-defaults` stays owned by the subpackage (no stale repo
  copy) and remains wired into `[configuration].files` and
  `[gsettings].dconf_files`.
- Every checked-in keyfile under `system_files/shared/etc/dconf/db/distro.d/`
  parses with at least one section, and every `org/gnome/shell/extensions/`
  section across them matches a `path=` declared by a shipped extension
  `.gschema.xml` (core GNOME sections are checked in-image against all
  installed schemas).
"""
import configparser
from pathlib import Path
import tempfile
import tomllib
import unittest
import xml.etree.ElementTree as ElementTree

ROOT = Path(__file__).resolve().parents[1]
DISTRO_D = ROOT / "system_files/shared/etc/dconf/db/distro.d"
STALE_DAKOTA_DCONF = DISTRO_D / "08-dakota-extension-defaults"
EXTENSIONS = ROOT / "system_files/shared/usr/share/gnome-shell/extensions"
CONTRACT = ROOT / "contracts/bluefin-desktop.toml"
UTAH_MANIFEST = ROOT / "packages/utah.toml"


def _normalize(path: str) -> str:
    # A schema path is "/org/gnome/shell/extensions/tilingshell/"; a dconf
    # section header is "org/gnome/shell/extensions/tilingshell". Drop the
    # surrounding slashes on both sides so they compare equal.
    return path.strip("/")


def _read_dconf_sections(path: Path) -> list[str]:
    """Read and normalize every [section] in a dconf keyfile, failing closed."""
    if not path.is_file():
        raise FileNotFoundError(f"dconf keyfile is missing: {path}")
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(path.read_text(encoding="utf-8"), source=str(path))
    sections = [_normalize(section) for section in config.sections()]
    if not sections:
        raise ValueError(f"dconf keyfile has no sections: {path}")
    return sections


def _declared_schema_paths(extensions_dir: Path) -> dict[str, str]:
    declared: dict[str, str] = {}
    for schema in sorted(extensions_dir.rglob("*.gschema.xml")):
        schemalist = ElementTree.parse(schema).getroot()
        for elem in schemalist.iter("schema"):
            schema_path = elem.get("path")
            if schema_path:
                key = _normalize(schema_path)
                # blur-my-shell declares several sub-paths in one file; keep the
                # folder name that owns each path for a helpful failure message.
                declared.setdefault(key, schema.relative_to(extensions_dir).parent.name)
    return declared


class DakotaExtensionDefaultsTests(unittest.TestCase):
    def test_dakota_extension_defaults_is_owned_by_subpackage_and_guarded_in_contract(self):
        # #1297 moved 08-dakota-extension-defaults into the factory's
        # dakota-config-custom-command-menu-dconf RPM. Keep no repo copy that
        # would drift from or be overwritten by the package, and keep the
        # installed file wired into the in-image schema-path guard.
        self.assertFalse(
            STALE_DAKOTA_DCONF.exists(),
            f"{STALE_DAKOTA_DCONF} must not be committed; dakota-config-custom-command-menu-dconf owns it",
        )
        parity = tomllib.loads(UTAH_MANIFEST.read_text(encoding="utf-8"))["parity"]["packages"]
        self.assertIn("dakota-config-custom-command-menu-dconf", parity)

        contract = tomllib.loads(CONTRACT.read_text(encoding="utf-8"))
        config_files = contract["configuration"]["files"]
        dconf_files = contract["gsettings"]["dconf_files"]
        for expected in (
            "/etc/dconf/db/distro.d/04-bluefin-custom-command-menu",
            "/etc/dconf/db/distro.d/08-dakota-extension-defaults",
        ):
            with self.subTest(dconf=expected):
                self.assertIn(expected, config_files)
                self.assertIn(expected, dconf_files)

    def test_every_checked_in_extension_dconf_section_matches_a_shipped_schema_path(self):
        if not EXTENSIONS.is_dir():
            self.skipTest("extensions directory not checked out")

        schemas = sorted(EXTENSIONS.rglob("*.gschema.xml"))
        if not schemas:
            self.skipTest("extension submodules not initialized")

        declared = _declared_schema_paths(EXTENSIONS)
        self.assertTrue(declared, "expected at least one declared schema path from extensions")

        keyfiles = sorted(path for path in DISTRO_D.iterdir() if path.is_file())
        self.assertTrue(keyfiles, f"expected checked-in dconf keyfiles under {DISTRO_D}")

        checked = 0
        for keyfile in keyfiles:
            sections = _read_dconf_sections(keyfile)
            for section in sections:
                if not section.startswith("org/gnome/shell/extensions/"):
                    continue
                checked += 1
                with self.subTest(file=keyfile.name, section=section):
                    self.assertIn(
                        section,
                        declared,
                        (
                            f"{keyfile.name}: section '{section}' matches no schema path the shipped "
                            f"extensions declare; the keys under it are ignored and the "
                            f"extension uses its own compiled default"
                        ),
                    )
        self.assertGreater(
            checked,
            0,
            f"expected at least one checked-in extension dconf section under {DISTRO_D}",
        )

    def test_every_checked_in_distro_d_keyfile_is_listed_in_the_image_contract(self):
        # The in-image verifier only parses keyfiles named in
        # [gsettings].dconf_files, and the host-side test above only checks
        # extension sections. A new keyfile left off the list would have its
        # other sections checked by neither guard.
        contract = tomllib.loads(CONTRACT.read_text(encoding="utf-8"))
        dconf_files = contract["gsettings"]["dconf_files"]
        keyfiles = sorted(path for path in DISTRO_D.iterdir() if path.is_file())
        self.assertTrue(keyfiles, f"expected checked-in dconf keyfiles under {DISTRO_D}")
        for keyfile in keyfiles:
            installed = "/" + keyfile.relative_to(ROOT / "system_files/shared").as_posix()
            with self.subTest(keyfile=keyfile.name):
                self.assertIn(
                    installed,
                    dconf_files,
                    (
                        f"{installed} is checked in but missing from [gsettings].dconf_files in "
                        f"contracts/bluefin-desktop.toml; add it so the in-image schema check covers it"
                    ),
                )

    def test_missing_or_empty_dconf_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "08-dakota-extension-defaults"
            with self.assertRaises(FileNotFoundError):
                _read_dconf_sections(missing)

            empty = Path(tmp) / "empty-defaults"
            empty.write_text("# comment only\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                _read_dconf_sections(empty)


if __name__ == "__main__":
    unittest.main()
