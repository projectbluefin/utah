#!/usr/bin/env python3
"""Install image A, live on it, update to B, roll back to A -- on a real disk.

Every other Utah E2E installs the image under test fresh. Nothing installed
the previous image, put a user's life on it, and then updated, so two
update-only regressions reached users on 2026-12-02 (see
docs/skills/local-testing.md, "Update from the previous image"):

* the /home bind mount (#1234) stranded every /var/home/... path on
  Anaconda-installed machines, whose fstab mounts the home subvolume at
  /home; and
* an empty image /boot let systemd-gpt-auto put the ESP automount over
  ostree's /boot, so ostree-finalize-staged failed at shutdown and every
  staged update or switch was silently dropped (bootc-dev/bootc#2622, fixed
  by ostreedev/ostree#3690 in ostree 2026.7).

The lifecycle, modelled on tunaOS's installed-lifecycle pilot:

  prepare_disk  bootc install A to a disposable raw disk (sshd on, root key)
  boot_a        cold boot A, record its digest
  seed          iso/scripts/lived-in-home.sh seed [--anaconda]; when A keeps
                its SELinux policy store under writable /etc/selinux, make
                four persistent SELinux changes (verify-selinux-store.sh apply)
  stage_b       idle past the ESP automount timeout, bootc switch B,
                record the staged digest
  boot_b        reboot; the booted digest MUST be the staged one
  verify_b      lived-in-home.sh verify, plus failed units; B's SELinux store
                must be writable, B must run its own image's policy, A's
                changes must survive (or work for the first time), a bad
                module must be refused, then the changes are removed (#551)
  rollback      bootc rollback
  boot_a2       reboot; the booted digest MUST be A's
  verify_a2     lived-in-home.sh verify again; A keeps its own SELinux store
                layout and runs its own image's policy
  cleanup       always runs

A stage that fails stops the run: later stages are reported as skipped, never
as passed, and cleanup still runs. The evidence file records every stage, so a
red run says which stage and why.

B is a registry reference pinned by digest or `oci-archive:PATH` for a local
build (`podman save --format oci-archive`). Needs root (bootc install, loop
devices), KVM, QEMU, OVMF and podman.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

ROOT = Path(__file__).resolve().parents[1]
GUEST_SCRIPT = ROOT / "iso/scripts/lived-in-home.sh"
GUEST_SCRIPT_PATH = "/var/tmp/lived-in-home.sh"
# Persistent SELinux changes (#551). OSTree only: the checker refuses any
# other backend before touching policy.
SELINUX_SCRIPT = ROOT / "iso/scripts/verify-selinux-store.sh"
SELINUX_SCRIPT_PATH = "/var/tmp/verify-selinux-store.sh"
SELINUX_LAYOUTS = ("persistent", "immutable")
REGISTRY_REF = re.compile(r"^[a-z0-9.\-/:]+@sha256:[0-9a-f]{64}$")
OVMF_CODE = ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_CODE_4M.fd",
             "/usr/share/OVMF/OVMF_CODE.fd")
OVMF_VARS = ("/usr/share/edk2/ovmf/OVMF_VARS.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd",
             "/usr/share/OVMF/OVMF_VARS.fd")
STAGES = ("prepare_disk", "boot_a", "seed", "stage_b", "boot_b", "verify_b",
          "rollback", "boot_a2", "verify_a2", "cleanup")


class LifecycleFailure(RuntimeError):
    """A classified failure: infra, seed, staged-deployment-lost, home-paths, selinux."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category


def validate_image(ref: str, role: str) -> str:
    if ref.startswith("oci-archive:"):
        if not Path(ref.removeprefix("oci-archive:")).is_file():
            raise LifecycleFailure("usage", f"{role}: {ref} is not a file")
        return ref
    if not REGISTRY_REF.match(ref):
        raise LifecycleFailure("usage", f"{role} must be pinned by digest (…@sha256:…) or oci-archive:PATH, got {ref!r}")
    return ref


@dataclass
class Config:
    image_a: str
    image_b: str
    workdir: Path
    layout: str = "anaconda"
    evidence: Path | None = None
    ssh_port: int = 2299
    memory_mib: int = 6144
    cpus: int = 4
    boot_timeout: int = 600
    keep_disk: bool = False
    prepared: bool = False
    prepare_only: bool = False
    # A real machine has been up for hours before it updates. The ESP
    # automount (TimeoutIdleSec=120) has expired by then, which is the state
    # bootc-dev/bootc#2622 needs; updating straight after boot hides it.
    idle_before_update: int = 150


class Backend(Protocol):
    def prepare_disk(self, image: str) -> None: ...
    def check_prepared(self) -> None: ...
    def boot(self) -> None: ...
    def wait_ready(self, timeout: int) -> None: ...
    def run(self, command: str, timeout: int = 900) -> tuple[int, str]: ...
    def upload(self, local: Path, remote: str) -> None: ...
    def reboot(self, timeout: int) -> None: ...
    def cleanup(self, keep_disk: bool) -> None: ...


@dataclass
class Stage:
    id: str
    status: str = "skipped"
    seconds: float = 0.0
    detail: str = ""
    category: str = ""


@dataclass
class Lifecycle:
    backend: Backend
    config: Config
    clock: Callable[[], float] = time.monotonic
    stages: dict[str, Stage] = field(default_factory=lambda: {s: Stage(s) for s in STAGES})
    digests: dict[str, str] = field(default_factory=dict)
    # A's SELinux store layout, and whether seed made local changes on it.
    selinux_a: str = ""
    selinux_changes: bool = False

    # -- guest helpers ----------------------------------------------------
    def guest(self, command: str, category: str, timeout: int = 900) -> str:
        rc, out = self.backend.run(command, timeout=timeout)
        if rc != 0:
            raise LifecycleFailure(category, f"`{command}` exited {rc}:\n{tail(out)}")
        return out

    def bootc_status(self) -> dict:
        return json.loads(self.guest("bootc status --json", "infra"))

    def booted_digest(self) -> str:
        return self.bootc_status()["status"]["booted"]["image"]["imageDigest"]

    def staged_digest(self) -> str:
        staged = self.bootc_status()["status"].get("staged")
        if not staged:
            raise LifecycleFailure("infra", "bootc reports nothing staged after the switch")
        return staged["image"]["imageDigest"]

    def expect_booted(self, digest: str, what: str) -> str:
        booted = self.booted_digest()
        if booted != digest:
            journal = self.backend.run(
                "journalctl -b -1 -u ostree-finalize-staged --no-pager | tail -20")[1]
            raise LifecycleFailure(
                "staged-deployment-lost",
                f"rebooted into {booted}, expected {what} {digest}; the staged "
                f"deployment was dropped at shutdown:\n{tail(journal)}")
        return f"booted {booted}"

    def verify_home(self) -> str:
        rc, out = self.backend.run(f"bash {GUEST_SCRIPT_PATH} verify")
        failed = self.backend.run("systemctl --failed --no-legend --plain")[1].strip()
        report = out + (f"\nfailed units:\n{failed}" if failed else "")
        if rc != 0:
            raise LifecycleFailure("home-paths", f"a seeded home path no longer resolves:\n{tail(report)}")
        return tail(report)

    def selinux(self, mode: str, problem: str) -> str:
        """Run one verify-selinux-store.sh mode; its output is the evidence."""
        rc, out = self.backend.run(f"bash {SELINUX_SCRIPT_PATH} {mode}")
        if rc != 0:
            raise LifecycleFailure("selinux", f"{problem} (verify-selinux-store.sh {mode} exited {rc}):\n{tail(out)}")
        return out

    def selinux_layout(self, deployment: str) -> str:
        out = self.selinux("probe", f"could not probe {deployment}'s SELinux policy store")
        layout = tail(out, 1).strip()
        if layout not in SELINUX_LAYOUTS:
            raise LifecycleFailure("selinux", f"probing {deployment}'s SELinux store printed {layout!r}, "
                                              f"expected one of {SELINUX_LAYOUTS}:\n{tail(out)}")
        return layout

    # -- stages -----------------------------------------------------------
    def prepare_disk(self) -> str:
        if self.config.prepared:
            self.backend.check_prepared()
            return f"reusing the disk in {self.config.workdir}"
        self.backend.prepare_disk(self.config.image_a)
        return f"installed {self.config.image_a}"

    def boot_a(self) -> str:
        self.backend.boot()
        self.backend.wait_ready(self.config.boot_timeout)
        self.digests["a"] = self.booted_digest()
        return f"booted {self.digests['a']}"

    def seed(self) -> str:
        self.backend.upload(GUEST_SCRIPT, GUEST_SCRIPT_PATH)
        flag = " --anaconda" if self.config.layout == "anaconda" else ""
        out = self.guest(f"chmod 0755 {GUEST_SCRIPT_PATH} && bash {GUEST_SCRIPT_PATH} seed{flag}", "seed")
        # An A that already keeps its store under /etc gets four local SELinux
        # changes now, so verify_b proves they survive the update. An A from
        # before the store moved cannot persist anything; verify_b then proves
        # the update alone makes it possible, with no reinstall or migration.
        self.backend.upload(SELINUX_SCRIPT, SELINUX_SCRIPT_PATH)
        self.selinux_a = self.selinux_layout("A")
        if self.selinux_a == "persistent":
            self.selinux("apply", "persistent SELinux changes failed on A")
            self.selinux_changes = True
        # The seeded layout (fstab, moved homes) must hold on A before B is judged.
        self.backend.reboot(self.config.boot_timeout)
        self.verify_home()
        return tail(out)

    def stage_b(self) -> str:
        if self.config.idle_before_update:
            idle = self.config.idle_before_update
            self.guest(f"sleep {idle}", "infra", timeout=idle + 60)
        image = self.config.image_b
        if image.startswith("oci-archive:"):
            self.backend.upload(Path(image.removeprefix("oci-archive:")), "/var/tmp/b.oci.tar")
            command = "bootc switch --transport oci-archive /var/tmp/b.oci.tar"
        else:
            command = f"bootc switch {shlex.quote(image)}"
        self.guest(command, "infra", timeout=3600)
        self.digests["b"] = self.staged_digest()
        return f"staged {self.digests['b']}"

    def boot_b(self) -> str:
        self.backend.reboot(self.config.boot_timeout)
        return self.expect_booted(self.digests["b"], "B")

    def verify_b(self) -> str:
        home = self.verify_home()
        if self.selinux_layout("B") != "persistent":
            raise LifecycleFailure("selinux", "B keeps its SELinux policy store under read-only /usr; "
                                              "setsebool -P, semanage and semodule cannot work (#551)")
        # First, before apply, verify, reject or remove rebuild the policy:
        # B must have booted with its own image's policy, rule for rule, or a
        # later rebuild would hide an update that never took effect.
        self.selinux("image-policy", "B is not running its own image's SELinux policy")
        if self.selinux_changes:
            self.selinux("verify", "SELinux changes made on A are not in effect on B, or B's image policy is not")
        else:
            self.selinux("apply", "persistent SELinux changes failed on B")
        # A module the policy compiler refuses must leave the store, the running
        # policy, the local changes and the labels untouched.
        self.selinux("reject", "a refused SELinux module changed the policy state on B")
        self.selinux("remove", "removing the SELinux changes failed on B")
        return home + "\nselinux: B's store is writable, runs its own policy; local changes " + \
            ("survived the update" if self.selinux_changes else "work") + "; a bad module was refused"

    def rollback(self) -> str:
        return tail(self.guest("bootc rollback", "infra"))

    def boot_a2(self) -> str:
        self.backend.reboot(self.config.boot_timeout)
        return self.expect_booted(self.digests["a"], "A")

    def verify_a2(self) -> str:
        home = self.verify_home()
        layout = self.selinux_layout("A after rollback")
        if layout != self.selinux_a:
            raise LifecycleFailure("selinux", f"A reports a {layout} SELinux store after rollback; "
                                              f"before the update it had {self.selinux_a}")
        self.selinux("image-policy", "A is not running its own image's SELinux policy after rollback")
        return home + f"\nselinux: A's {layout} store and its own policy are back"

    def cleanup(self) -> str:
        self.backend.cleanup(self.config.keep_disk)
        return "kept disk" if self.config.keep_disk else "removed disk"

    # -- driver -----------------------------------------------------------
    def run(self) -> dict:
        failure: LifecycleFailure | None = None
        for stage_id in STAGES:
            stage = self.stages[stage_id]
            if failure is not None and stage_id != "cleanup":
                continue
            start = self.clock()
            try:
                stage.detail = getattr(self, stage_id)()
                stage.status = "passed"
            except LifecycleFailure as exc:
                stage.status, stage.category, stage.detail = "failed", exc.category, str(exc)
                failure = failure or exc
            except Exception as exc:  # noqa: BLE001 - classify, never crash past cleanup
                stage.status, stage.category, stage.detail = "failed", "infra", repr(exc)
                failure = failure or LifecycleFailure("infra", repr(exc))
            stage.seconds = round(self.clock() - start, 1)
            log(f"{stage_id}: {stage.status} ({stage.seconds}s)")
        evidence = {
            "schema": 1,
            "result": "failed" if failure else "passed",
            "category": failure.category if failure else "",
            "image_a": self.config.image_a,
            "image_b": self.config.image_b,
            "layout": self.config.layout,
            "digests": self.digests,
            "stages": [vars(self.stages[s]) for s in STAGES],
        }
        if self.config.evidence:
            self.config.evidence.parent.mkdir(parents=True, exist_ok=True)
            self.config.evidence.write_text(json.dumps(evidence, indent=2) + "\n")
        return evidence


def tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def log(message: str) -> None:
    print(f"[upgrade-lifecycle] {message}", file=sys.stderr, flush=True)


def first_existing(paths: tuple[str, ...]) -> str:
    for path in paths:
        if Path(path).is_file():
            return path
    raise LifecycleFailure("infra", f"none of {paths} exists; install OVMF")


class QemuBackend:
    """A raw disk under KVM with SSH forwarded to localhost; root only."""

    def __init__(self, config: Config):
        self.config = config
        self.disk = config.workdir / "disk.raw"
        self.vars = config.workdir / "vars.fd"
        self.key = config.workdir / "id_ed25519"
        self.qemu: subprocess.Popen | None = None

    def ssh_base(self) -> list[str]:
        return ["ssh", "-q", "-i", str(self.key), "-p", str(self.config.ssh_port),
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=10", "root@127.0.0.1"]

    def prepare_disk(self, image: str) -> None:
        work = self.config.workdir
        work.mkdir(parents=True, exist_ok=True)
        if not self.key.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        self.disk.unlink(missing_ok=True)
        subprocess.run(["fallocate", "-l", "30G", str(self.disk)], check=True)
        if image.startswith("oci-archive:"):
            loaded = subprocess.run(["podman", "load", "-q", "-i", image.removeprefix("oci-archive:")],
                                    check=True, capture_output=True, text=True).stdout
            image = loaded.strip().rsplit(" ", 1)[-1]
        else:
            subprocess.run(["podman", "pull", "-q", image], check=True)
        subprocess.run(
            ["podman", "run", "--rm", "--privileged", "--pid=host",
             "--security-opt", "label=type:unconfined_t", "-v", f"{work}:/data:Z", image,
             "bootc", "install", "to-disk", "--via-loopback", "/data/disk.raw",
             "--filesystem", "btrfs", "--wipe", "--generic-image",
             "--root-ssh-authorized-keys", f"/data/{self.key.name}.pub",
             # Diagnostic disk only: the published image keeps sshd off.
             "--karg", "systemd.wants=sshd.service"],
            check=True)
        # QEMU has no NVRAM boot entry: install the removable-media fallback,
        # as `just generate-bootable-image` does.
        loop = subprocess.run(["losetup", "--find", "--show", "--partscan", str(self.disk)],
                              check=True, capture_output=True, text=True).stdout.strip()
        esp = work / "esp"
        esp.mkdir(exist_ok=True)
        try:
            subprocess.run(["mount", f"{loop}p2", str(esp)], check=True)
            (esp / "EFI/BOOT").mkdir(parents=True, exist_ok=True)
            shutil.copy(esp / "EFI/fedora/shimx64.efi", esp / "EFI/BOOT/BOOTX64.EFI")
            shutil.copy(esp / "EFI/fedora/grubx64.efi", esp / "EFI/BOOT/grubx64.efi")
        finally:
            subprocess.run(["umount", str(esp)], check=False)
            subprocess.run(["losetup", "-d", loop], check=False)

    def check_prepared(self) -> None:
        for path in (self.disk, self.key):
            if not path.is_file():
                raise LifecycleFailure("usage", f"--prepared but {path} is missing; run --prepare-only first")

    def boot(self) -> None:
        c = self.config
        if not self.vars.exists():
            shutil.copy(first_existing(OVMF_VARS), self.vars)
        self.qemu = subprocess.Popen(
            ["qemu-system-x86_64", "-enable-kvm", "-machine", "q35", "-cpu", "host",
             "-smp", str(c.cpus), "-m", str(c.memory_mib),
             "-drive", f"if=pflash,format=raw,readonly=on,file={first_existing(OVMF_CODE)}",
             "-drive", f"if=pflash,format=raw,file={self.vars}",
             "-drive", f"file={self.disk},format=raw,if=virtio,cache=unsafe",
             "-netdev", f"user,id=n0,hostfwd=tcp:127.0.0.1:{c.ssh_port}-:22",
             "-device", "virtio-net-pci,netdev=n0", "-display", "none", "-vga", "virtio",
             "-serial", f"file:{c.workdir / 'serial.log'}"],
            stdin=subprocess.DEVNULL)

    def boot_id(self) -> str:
        rc, out = self.run("cat /proc/sys/kernel/random/boot_id", timeout=20)
        return out.strip() if rc == 0 else ""

    def wait_ready(self, timeout: int, not_boot_id: str = "") -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.qemu and self.qemu.poll() is not None:
                raise LifecycleFailure("infra", f"QEMU exited {self.qemu.returncode}")
            current = self.boot_id()
            if current and current != not_boot_id:
                # Degraded is still booted; failed units are reported by verify.
                self.run("systemctl is-system-running --wait", timeout=timeout)
                return
            time.sleep(5)
        raise LifecycleFailure("infra", f"no SSH after {timeout}s; see {self.config.workdir / 'serial.log'}")

    def run(self, command: str, timeout: int = 900) -> tuple[int, str]:
        try:
            proc = subprocess.run([*self.ssh_base(), command], capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            return 124, f"timed out after {timeout}s: {exc.stdout or ''}"
        return proc.returncode, proc.stdout + proc.stderr

    def upload(self, local: Path, remote: str) -> None:
        subprocess.run(["scp", "-q", "-i", str(self.key), "-P", str(self.config.ssh_port),
                        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                        str(local), f"root@127.0.0.1:{remote}"], check=True)

    def reboot(self, timeout: int) -> None:
        before = self.boot_id()
        self.run("systemctl reboot", timeout=20)
        self.wait_ready(timeout, not_boot_id=before)

    def cleanup(self, keep_disk: bool) -> None:
        if self.qemu and self.qemu.poll() is None:
            self.run("systemctl poweroff", timeout=20)
            try:
                self.qemu.wait(timeout=120)
            except subprocess.TimeoutExpired:
                self.qemu.kill()
        if not keep_disk:
            self.disk.unlink(missing_ok=True)


def parse_args(argv: list[str]) -> Config:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--image-a", required=True, help="the image users run today (pinned by digest)")
    p.add_argument("--image-b", required=True, help="the candidate: pinned ref or oci-archive:PATH")
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--layout", choices=("anaconda", "bootc"), default="anaconda",
                   help="anaconda: homes on an fstab-mounted /home subvolume (default)")
    p.add_argument("--evidence", type=Path, help="write the JSON evidence here")
    p.add_argument("--ssh-port", type=int, default=2299)
    p.add_argument("--memory-mib", type=int, default=6144)
    p.add_argument("--cpus", type=int, default=4)
    p.add_argument("--boot-timeout", type=int, default=600)
    p.add_argument("--keep-disk", action="store_true")
    p.add_argument("--idle-before-update", type=int, default=150,
                   help="seconds the guest idles before staging B, past the ESP automount's 120s timeout")
    split = p.add_mutually_exclusive_group()
    split.add_argument("--prepare-only", action="store_true",
                       help="install A to WORKDIR/disk.raw and stop (needs podman, not QEMU)")
    split.add_argument("--prepared", action="store_true",
                       help="reuse the disk a --prepare-only run left in WORKDIR (needs QEMU, not podman)")
    a = p.parse_args(argv)
    config = Config(validate_image(a.image_a, "--image-a"), validate_image(a.image_b, "--image-b"),
                    a.workdir.resolve(), a.layout, a.evidence, a.ssh_port, a.memory_mib, a.cpus,
                    a.boot_timeout, a.keep_disk or a.prepare_only, a.prepared)
    config.prepare_only = a.prepare_only
    config.idle_before_update = a.idle_before_update
    return config


def main(argv: list[str]) -> int:
    try:
        config = parse_args(argv)
    except LifecycleFailure as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("error: needs root (bootc install, loop devices); run with sudo", file=sys.stderr)
        return 2
    if config.prepare_only:
        QemuBackend(config).prepare_disk(config.image_a)
        log(f"disk ready in {config.workdir}; continue with --prepared")
        return 0
    evidence = Lifecycle(QemuBackend(config), config).run()
    for stage in evidence["stages"]:
        if stage["status"] == "failed":
            print(f"{stage['id']} failed [{stage['category']}]:\n{stage['detail']}", file=sys.stderr)
    return 0 if evidence["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
