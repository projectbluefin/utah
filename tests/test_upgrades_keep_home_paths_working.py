"""An update must not move where a user's home really is.

Dakota parity (#1234) replaced Hummingbird's `/home -> var/home` symlink with
an empty directory and a `home.mount` that bind-mounts `/var/home` over it.
On a machine installed with `bootc install` that works. On a machine
installed by Anaconda -- every Bluefin user who rebased to Utah -- it does
not. Anaconda puts the homes on their own btrfs subvolume and writes

    UUID=... /home btrfs subvol=home,compress=zstd:1,... 0 0

to /etc/fstab. Behind the symlink, systemd-fstab-generator canonicalises
that to `var-home.mount` and the subvolume lands on /var/home. Over a real
directory it generates `home.mount` in /run/systemd/generator, which
overrides the image's /usr/lib unit of the same name: the subvolume lands on
/home and /var/home is the empty directory from the stateroot.

$HOME, Flatpak and Homebrew keep working, but every absolute /var/home/...
path a user's files had recorded before the update dangles. Measured on
Karnataka on 2026-12-02, upgrading testing-20261120-81bfb04 to
testing-20261202-70c671d (the reporter's exact pair) with an Anaconda-style
fstab line, both before and after:

    old image:  /var/home  /dev/vda3[/home]   var-home.mount
                bookmark OK file:///var/home/bob/Projects
    new image:  /home      /dev/vda3[/home]   home.mount (fstab generator)
                bookmark BROKEN file:///var/home/bob/Projects
                desktop-exec: /var/home/bob/.local/bin/hello: No such file
                abs-link: cat: /home/bob/abs-link/file.txt: No such file

which is the user report verbatim: Nautilus bookmarks broken, the
extra-wallpapers wallpaper gone (picture-uri under /var/home), locally
installed apps unreachable, profiles intact.

The rules below keep /home a symlink. The first is the one that matters:
nothing may ship a mount unit for /home, because an fstab entry for the same
path silently wins over it on exactly the machines CI never installs.
"""

from __future__ import annotations

import configparser
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSTEM_FILES = ROOT / "system_files"
CONTAINERFILE = ROOT / "Containerfile"


def unit_where(path: Path) -> str | None:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        parser.read_string(path.read_text(encoding="utf-8"))
    except (configparser.Error, UnicodeDecodeError):
        return None
    return parser.get("Mount", "Where", fallback=None)


def home_step() -> str:
    """The Containerfile shell that decides what /home is in the image."""
    text = CONTAINERFILE.read_text(encoding="utf-8")
    start = text.index("mkdir -p /var/home /efi && \\")
    end = text.index("bootc container lint", start)
    body = text[start:end]
    # Drop the line-continuation `&& \` so the fragment runs as one script.
    return re.sub(r"&& \\\n\s*", "&&\n", body).rstrip().removesuffix("&&")


def run_home_step(root: Path) -> subprocess.CompletedProcess:
    script = home_step().replace("/var/home", f"{root}/var/home")
    script = script.replace("/efi", f"{root}/efi")
    script = re.sub(r"(?<![\w/])/home\b", f"{root}/home", script)
    return subprocess.run(["sh", "-ec", script], capture_output=True, text=True)


class UpgradesKeepHomePathsWorking(unittest.TestCase):
    def test_no_unit_mounts_anything_over_home(self) -> None:
        offenders = []
        for path in SYSTEM_FILES.rglob("*.mount"):
            if path.name == "home.mount" or path.name.startswith("home-"):
                offenders.append(path)
            elif path.is_file() and not path.is_symlink() and unit_where(path) in {"/home", "/home/"}:
                offenders.append(path)
        self.assertEqual(
            offenders, [],
            "an fstab /home line (every Anaconda install) overrides an image "
            "home.mount and strands /var/home; keep /home the var/home symlink",
        )

    def test_the_image_build_keeps_home_a_symlink_to_var_home(self) -> None:
        step = home_step()
        self.assertIn("ln -s var/home /home", step)
        self.assertIn('"$(readlink /home)" != var/home', step)
        self.assertNotRegex(step, r"rm /home\b", "the build must not delete the symlink")

    def test_the_build_step_accepts_the_base_images_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "home").symlink_to("var/home")
            result = run_home_step(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(os.readlink(root / "home"), "var/home")
            self.assertTrue((root / "var/home").is_dir())

    def test_the_build_step_turns_an_empty_home_directory_back_into_the_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "home").mkdir()
            result = run_home_step(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(os.readlink(root / "home"), "var/home")

    def test_the_build_step_fails_on_anything_else(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "home/someone").mkdir(parents=True)
            self.assertNotEqual(run_home_step(root).returncode, 0,
                                "a populated /home must fail the build, not vanish")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "home").symlink_to("/elsewhere")
            result = run_home_step(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must be the symlink var/home", result.stderr)

    def test_the_contract_does_not_require_a_home_mount(self) -> None:
        contract = (ROOT / "contracts/bluefin-desktop.toml").read_text(encoding="utf-8")
        self.assertNotIn('"/usr/lib/systemd/system/home.mount"', contract)
        self.assertNotIn("local-fs.target.wants/home.mount", contract)


if __name__ == "__main__":
    unittest.main()
