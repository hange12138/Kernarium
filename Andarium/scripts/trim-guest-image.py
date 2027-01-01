#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Trim useless system apps/fonts/media from the staged guest system disk.

CI-only post-stage step (headless film form): the staged directory
(.build/andarium-system) holds guest/system.img, a raw GPT disk whose five
read-only partitions are Zstandard EROFS (system, system_ext, product,
vendor, odm) plus init_boot/recovery boot containers. EROFS cannot delete
in place, so each trimmed partition is extracted with fsck.erofs, pruned,
rebuilt with mkfs.erofs using the product's own parameters
(zstd,15 / 16384 cluster, overlay/lineage_andarium.mk), and the disk is
reassembled with android/lineage-24/tools/ubd-disk.py assemble, which
regenerates partition-layout.json (the sole layout file the host reads; no
boot-time hashing). The staged release-manifest.json inventory sizes are
updated to match. The AOT artifact binds the old manifest/system digests,
so a trimmed build must not ship it (the launch silently skips a mismatched
artifact); first boot then compiles on device.

Metadata risk, stated plainly: extraction/rebuild must preserve uid/gid,
mode, SELinux labels and capabilities or the guest will not boot. Run as
root (sudo in CI) so fsck.erofs can restore ownership, and pass the
partition's own file_contexts to mkfs.erofs when present. This script
refuses to run when the tools lack Zstandard support. Verify on device
before trusting a trimmed build; --dry-run only lists what would go.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DISK_TOOL = ROOT / "android/lineage-24/tools/ubd-disk.py"
POLICY = ROOT / "android/lineage-24/support/image/disk-policy.json"
COMPRESS_HINTS = ROOT / "android/lineage-24/overlay/config/erofs_compress_hints.txt"

# Tier 1: no film-app dependency. Directory names under app/ and priv-app/
# in system, system_ext and product. Upstream already excludes the AOSP
# Calendar/Contacts/Dialer/Gallery2/Music/Jelly/Camera2/DeskClock at source
# (KERNARIUM_REMOVED_PACKAGES); the Lineage counterparts remain and go here.
REMOVE_APPS = {
    "Etar", "Aperture", "Eleven", "Recorder", "ExactCalculator",
    "Calculator", "Jelly", "Gallery", "Gallery2", "DeskClock", "Calendar",
    "Contacts", "Dialer", "Messaging", "Music", "Camera2", "Browser2",
    "ThemePicker", "PhotoTable", "BasicDreams", "LiveWallpapersPicker",
    "WallpaperPicker", "WallpaperPickerGoogleRelease", "Profiles",
    "Canvas", "Updater", "QuickSearchBox", "BookmarkProvider",
}
# Tier 2 (--aggressive): HOME/setup surfaces. Runtime already disables and
# force-stops these; deleting the APKs saves more but an unresolved HOME
# intent is a boot risk, so it is opt-in until device-verified.
REMOVE_APPS_AGGRESSIVE = {
    "Trebuchet", "TrebuchetQuickStep", "Launcher3", "Launcher3QuickStep",
    "SetupWizard", "LineageSetupWizard", "Provision",
}
# Never remove: SystemUI, Settings, LatinIME (keyboard), WebView,
# PackageInstaller, PermissionController, DocumentsUI, MediaProvider,
# ExternalStorageProvider, DownloadProvider, TelephonyProvider (SMS relay),
# Shell, framework-res and every APEX.
KEEP_FONTS_PREFIXES = ("Roboto", "NotoSansCJK", "NotoSerifCJK", "NotoColorEmoji")
TRIM_PARTITIONS = ("product", "system_ext", "system")


def fail(message: str) -> None:
    raise SystemExit(f"trim-guest-image.py: {message}")


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, check=True, **kwargs)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 22), b""):
            digest.update(block)
    return digest.hexdigest()


def remove_tree(path: Path) -> None:
    """Delete an extracted path; fsck.erofs ran under sudo, so the tree may
    be root-owned and a plain rmtree/unlink would be refused."""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except PermissionError:
        run(["sudo", "rm", "-rf", str(path)])


def prune_tree(tree: Path, aggressive: bool, dry_run: bool) -> int:
    """Delete denylisted apps/fonts/media below an extracted partition."""
    removed = 0
    names = REMOVE_APPS | (REMOVE_APPS_AGGRESSIVE if aggressive else set())
    for base in ("app", "priv-app"):
        directory = tree / base
        if not directory.is_dir():
            continue
        for child in sorted(directory.iterdir()):
            if child.name in names:
                size = sum(p.stat().st_size for p in child.rglob("*") if p.is_file())
                print(f"  remove {base}/{child.name} ({size / 1e6:.1f} MB)")
                removed += size
                if not dry_run:
                    remove_tree(child)
    fonts = tree / "fonts"
    if fonts.is_dir():
        for child in sorted(fonts.iterdir()):
            if child.is_file() and not child.name.startswith(KEEP_FONTS_PREFIXES):
                print(f"  remove fonts/{child.name} ({child.stat().st_size / 1e6:.1f} MB)")
                removed += child.stat().st_size
                if not dry_run:
                    remove_tree(child)
    for relative in ("media/audio/ringtones", "media/audio/notifications",
                     "media/audio/alarms", "media/wallpapers"):
        directory = tree / relative
        if directory.is_dir():
            size = sum(p.stat().st_size for p in directory.rglob("*") if p.is_file())
            print(f"  remove {relative} ({size / 1e6:.1f} MB)")
            removed += size
            if not dry_run:
                remove_tree(directory)
    return removed


def extract_partition(disk: Path, partition: dict, work: Path) -> Path:
    image = work / f"{partition['name']}.img"
    with disk.open("rb") as source, image.open("wb") as destination:
        source.seek(partition["start_bytes"])
        remaining = partition["image_bytes"]
        while remaining:
            block = source.read(min(1 << 22, remaining))
            if not block:
                fail(f"short read extracting {partition['name']}")
            destination.write(block)
            remaining -= len(block)
    return image


def rebuild_partition(image: Path, name: str, work: Path,
                      aggressive: bool, dry_run: bool) -> Path:
    tree = work / f"{name}-tree"
    sudo = ["sudo"] if os.geteuid() != 0 and shutil.which("sudo") else []
    run([*sudo, "fsck.erofs", f"--extract={tree}", str(image)])
    removed = prune_tree(tree, aggressive, dry_run)
    print(f"{name}: pruned {removed / 1e6:.1f} MB (uncompressed)")
    if dry_run:
        return image
    rebuilt = work / f"{name}-trimmed.img"
    command = [*sudo, "mkfs.erofs", "-b4096", "-zzstd,15", "-C16384",
               "-E", "ztailpacking,fragments,dedupe",
               f"--compress-hints={COMPRESS_HINTS}"]
    for contexts in (tree / "etc/selinux/plat_file_contexts",
                     tree / "etc/selinux/product_file_contexts",
                     tree / "etc/selinux/system_ext_file_contexts"):
        if contexts.is_file():
            command.append(f"--file-contexts={contexts}")
            break
    command += [str(rebuilt), str(tree)]
    run(command)
    print(f"{name}: {image.stat().st_size / 1e6:.1f} -> "
          f"{rebuilt.stat().st_size / 1e6:.1f} MB")
    return rebuilt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--staged", type=Path,
                        default=ROOT / ".build/andarium-system")
    parser.add_argument("--aggressive", action="store_true",
                        help="also delete launcher/setup-wizard APKs")
    parser.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args()

    for tool in ("fsck.erofs", "mkfs.erofs"):
        if shutil.which(tool) is None:
            fail(f"{tool} not found; install erofs-utils (with zstd) first")
    version = subprocess.run(["mkfs.erofs", "--version"],
                             capture_output=True, text=True)
    print("mkfs.erofs:", (version.stdout + version.stderr).strip())
    probe = subprocess.run(["mkfs.erofs", "--help"], capture_output=True, text=True)
    if "zstd" not in (probe.stdout + probe.stderr):
        fail("mkfs.erofs lacks zstd support; this image is zstd EROFS. "
             "Neither Homebrew nor Ubuntu apt erofs-utils ships zstd; "
             "build erofs-utils from source with zstd + SELinux "
             "(see the trim-guest job in build-andarium-macos26.yml)")

    staged = arguments.staged.resolve()
    disk = staged / "guest/system.img"
    layout_path = staged / "guest/partition-layout.json"
    print(f"trim staged={staged} disk={disk} layout={layout_path}", flush=True)
    if not disk.is_file() or not layout_path.is_file():
        fail(f"staged system image not found under {staged}; "
             "trim must run after stage-system-image.py "
             f"(expected {disk}), not on the built .app bundle")
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    partitions = {p["name"]: p for p in layout["system_disk"]["partitions"]}

    with tempfile.TemporaryDirectory(prefix="trim-guest-") as scratch:
        work = Path(scratch)
        images: dict[str, Path] = {}
        for name, partition in partitions.items():
            images[name] = extract_partition(disk, partition, work)
        for name in TRIM_PARTITIONS:
            if name in images:
                images[name] = rebuild_partition(
                    images[name], name, work, arguments.aggressive,
                    arguments.dry_run)
        if arguments.dry_run:
            print("dry run: disk unchanged")
            return 0
        output = work / "assembled"
        command = [sys.executable, "-B", str(DISK_TOOL), "assemble",
                   "--policy", str(POLICY), "--images-dir", str(work),
                   "--output-dir", str(output)]
        for name, image in images.items():
            command += ["--image", f"{name}={image}"]
        run(command)
        before = disk.stat().st_size
        disk.parent.mkdir(parents=True, exist_ok=True)
        for source, target in ((output / "system.img", disk),
                               (output / "partition-layout.json", layout_path)):
            temporary = target.with_name(f".{target.name}.trim-tmp")
            shutil.copyfile(source, temporary)
            os.replace(temporary, target)
        print(f"system.img: {before / 1e6:.1f} -> {disk.stat().st_size / 1e6:.1f} MB")

    manifest_path = staged / "release-manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("inventory", []):
            target = staged / entry.get("path", "")
            if target.is_file():
                entry["size"] = target.stat().st_size
                if "sha256" in entry:
                    entry["sha256"] = sha256_of(target)
        manifest["trimmed"] = {"aggressive": arguments.aggressive,
                               "removed_apps": sorted(REMOVE_APPS)}
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n",
                                 encoding="utf-8")
    print("trimmed staged image ready; do not ship the AOT artifact with it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
