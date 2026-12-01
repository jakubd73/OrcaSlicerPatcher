from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import winreg
from pathlib import Path


DLL_NAME = "OrcaSlicer.dll"

# X is the number of bytes between the end of the CALL for value 5
# and the start of mov edx, 300. Scanning starts at X = 0.
MAX_TIMEOUT_GAP = 64


def ensure_administrator() -> bool:
    """Relaunch the program through UAC when it is not running as administrator."""
    if os.name != "nt":
        return True
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            return True
    except OSError:
        return False

    script = str(Path(__file__).resolve())
    parameters = subprocess.list2cmdline([script, *sys.argv[1:], "--elevated-child"])
    result = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        sys.executable,
        parameters,
        str(Path.cwd()),
        1,
    )
    if result <= 32:
        print(
            "ERROR: Administrator privileges could not be obtained "
            "or the UAC request was cancelled.",
            file=sys.stderr,
        )
        return False
    return False


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def registry_install_locations() -> list[Path]:
    locations: list[Path] = []
    registry_paths = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for registry_path in registry_paths:
            try:
                with winreg.OpenKey(hive, registry_path) as uninstall_key:
                    for index in range(winreg.QueryInfoKey(uninstall_key)[0]):
                        try:
                            subkey_name = winreg.EnumKey(uninstall_key, index)
                            with winreg.OpenKey(uninstall_key, subkey_name) as app_key:
                                name = winreg.QueryValueEx(app_key, "DisplayName")[0]
                                if "orcaslicer" not in str(name).lower():
                                    continue
                                location = winreg.QueryValueEx(app_key, "InstallLocation")[0]
                                if location:
                                    locations.append(Path(location))
                        except (FileNotFoundError, OSError):
                            continue
            except (FileNotFoundError, PermissionError, OSError):
                continue
    return locations


def find_dlls() -> list[Path]:
    candidates = [location / DLL_NAME for location in registry_install_locations()]
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if base := os.environ.get(variable):
            candidates.append(Path(base) / "OrcaSlicer" / DLL_NAME)

    unique: dict[str, Path] = {}
    for candidate in candidates:
        unique.setdefault(str(candidate.resolve(strict=False)).casefold(), candidate)
    return [path.resolve() for path in unique.values() if path.is_file()]


def find_timeout_300_offsets(
    path: Path,
) -> tuple[list[tuple[int, int, int]], int | None]:
    """Return the first matches and the exact X byte count."""
    data = path.read_bytes()
    for gap in range(MAX_TIMEOUT_GAP + 1):
        signature = re.compile(
            rb"(?P<timeout5>\xBA\x05\x00\x00\x00)"
            rb"\xE8...."
            + rb".{" + str(gap).encode("ascii") + rb"}"
            + rb"(?P<timeout300>\xBA\x2C\x01\x00\x00)"
            rb"\xE8....",
            re.DOTALL,
        )
        matches = [
            (
                match.start("timeout5"),
                match.start("timeout300"),
                match.start("timeout300") + 1,
            )
            for match in signature.finditer(data)
        ]
        if matches:
            return matches, gap
    return [], None


def patch_timeout(dll: Path, argument_offset: int, original_hash: str) -> tuple[Path, str]:
    """Create a .bak file and atomically replace timeout 300 with 900."""
    backup = dll.with_name(dll.name + ".bak")
    staged = dll.with_name(dll.name + ".900s.tmp")
    if backup.exists():
        raise FileExistsError(f"Backup already exists: {backup}")
    if staged.exists():
        raise FileExistsError(f"Temporary file already exists: {staged}")

    data = bytearray(dll.read_bytes())
    if sha256(dll) != original_hash:
        raise RuntimeError("The DLL changed after it was scanned.")
    if argument_offset < 1 or argument_offset + 4 > len(data):
        raise RuntimeError("The argument offset is outside the file.")
    if data[argument_offset - 1 : argument_offset + 4] != bytes.fromhex("BA 2C 01 00 00"):
        raise RuntimeError("The bytes at the detected offset do not represent value 300.")

    data[argument_offset : argument_offset + 4] = (900).to_bytes(4, "little")
    shutil.copy2(dll, backup)
    try:
        with staged.open("xb") as file:
            file.write(data)
        os.replace(staged, dll)
    except Exception:
        if staged.exists():
            staged.unlink()
        raise

    if sha256(backup) != original_hash:
        raise RuntimeError("The backup SHA-256 does not match the original file.")
    return backup, sha256(dll)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Find timeout_max(300) located after timeout_connect(5), then offer "
            "to patch it to 900 seconds."
        )
    )
    parser.add_argument(
        "--dll",
        type=Path,
        help="Path to OrcaSlicer.dll (skips automatic detection).",
    )
    parser.add_argument("--elevated-child", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    if not ensure_administrator():
        return 0

    args = parse_arguments()
    if args.dll:
        dlls = [args.dll.expanduser().resolve()]
        if not dlls[0].is_file():
            print(f"ERROR: File not found: {dlls[0]}", file=sys.stderr)
            return 2
    else:
        dlls = find_dlls()
        if not dlls:
            print(
                "ERROR: OrcaSlicer.dll could not be detected automatically. "
                'Use: python main.py --dll "C:\\path\\OrcaSlicer.dll"',
                file=sys.stderr,
            )
            return 2

    exit_code = 0
    for dll in dlls:
        print(f"File: {dll}")
        print(f"Size: {dll.stat().st_size:,} bytes")
        original_hash = sha256(dll)
        print(f"SHA-256: {original_hash}")

        matches, gap = find_timeout_300_offsets(dll)
        if len(matches) == 1:
            timeout5_offset, opcode_offset, argument_offset = matches[0]
            print("Found a unique timeout_connect(5) -> timeout_max(300) pattern:")
            print(f"  mov edx,5 instruction:   0x{timeout5_offset:08X}")
            print(f"  mov edx,300 instruction: 0x{opcode_offset:08X}")
            print(f"  300 argument:            0x{argument_offset:08X}")
            print(f"  detected X:              {gap} bytes (limit: {MAX_TIMEOUT_GAP})")
            print(f"  instruction distance:    {opcode_offset - timeout5_offset} bytes")
            answer = input("\nChange the timeout from 300 to 900 seconds? [y/N]: ").strip().casefold()
            if answer in {"y", "yes"}:
                try:
                    backup, patched_hash = patch_timeout(dll, argument_offset, original_hash)
                except PermissionError:
                    print(
                        "ERROR: Write access denied. Close OrcaSlicer and run "
                        "this program as administrator.",
                        file=sys.stderr,
                    )
                    exit_code = 1
                except (FileExistsError, OSError, RuntimeError) as error:
                    print(f"ERROR: The patch was not applied: {error}", file=sys.stderr)
                    exit_code = 1
                else:
                    print("\nPatch applied successfully.")
                    print(f"  active DLL:   {dll}")
                    print(f"  DLL SHA-256:  {patched_hash}")
                    print(f"  .bak backup:  {backup}")
                    print(f"  SHA-256 .bak: {original_hash}")
            else:
                print("Patch cancelled; the DLL was not changed.")
        elif not matches:
            print("ERROR: The timeout_connect(5) -> timeout_max(300) pattern was not found.")
            exit_code = 1
        else:
            print(
                f"ERROR: The pattern occurs {len(matches)} times; "
                "the result is ambiguous."
            )
            print(f"  detected X: {gap} bytes")
            for timeout5_offset, opcode_offset, argument_offset in matches:
                print(
                    f"  5 instruction: 0x{timeout5_offset:08X}; "
                    f"300 instruction: 0x{opcode_offset:08X}; "
                    f"argument: 0x{argument_offset:08X}"
                )
            exit_code = 1
        print()
    if args.elevated_child:
        try:
            input("Press Enter to close this window...")
        except EOFError:
            pass
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

