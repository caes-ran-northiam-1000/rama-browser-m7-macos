"""Reproducible, explicit checks for Rama's supported macOS release target."""
import os
import platform
import re
import sys
from pathlib import Path

from .version import VERSION


LOCK_PATH = Path(__file__).resolve().parent.parent / "requirements-release-macos-arm64.txt"


def _normalize_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def read_release_lock(path=LOCK_PATH):
    locked = {}
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            requirement = line.split("#", 1)[0].strip()
            if not requirement:
                continue
            package, separator, version = requirement.partition("==")
            if not separator or not package.strip() or not version.strip():
                raise ValueError(f"Release lock entry is not exactly pinned: {line.rstrip()}")
            name, _, marker = package.partition(";")
            if marker.strip():
                raise ValueError(
                    f"Release lock entry has a conditional marker: {line.rstrip()}")
            key = _normalize_name(name.strip())
            if key in locked:
                raise ValueError(f"Duplicate package in release lock: {name.strip()}")
            locked[key] = version.strip()
    if not locked:
        raise ValueError("Release dependency lock is empty.")
    return locked


def validate_release_target(
        *, system, machine, python_version, installed_versions, event_name,
        ref_name, app_version=VERSION, lock=None):
    locked = read_release_lock() if lock is None else lock
    errors = []
    if system != "Darwin":
        errors.append(f"Release requires macOS; found {system}.")
    if machine != "arm64":
        errors.append(f"Release requires Apple silicon arm64; found {machine}.")
    if tuple(python_version[:2]) != (3, 11):
        errors.append(f"Release requires Python 3.11.x; found {python_version}.")
    normalized_installed = {
        _normalize_name(name): version
        for name, version in installed_versions.items()
    }
    for package, expected in sorted(locked.items()):
        found = normalized_installed.get(package)
        if found is None:
            errors.append(f"Required release package {package}=={expected} is missing.")
        elif found != expected:
            errors.append(
                f"Release package {package} must be {expected}; found {found}.")
    if event_name == "push":
        tag_version = ref_name[1:] if ref_name.startswith("v") else ref_name
        if tag_version != app_version:
            errors.append(
                f"Release tag {tag_version!r} does not match app version "
                f"{app_version!r}.")
    return errors


def current_release_errors():
    from importlib.metadata import PackageNotFoundError, version

    try:
        locked = read_release_lock()
    except (OSError, ValueError) as exc:
        return [f"Release lock is invalid: {exc}"]
    installed = {}
    for package in locked:
        try:
            installed[package] = version(package)
        except PackageNotFoundError:
            pass
    return validate_release_target(
        system=platform.system(),
        machine=platform.machine(),
        python_version=sys.version_info,
        installed_versions=installed,
        event_name=os.environ.get("GITHUB_EVENT_NAME", ""),
        ref_name=os.environ.get("GITHUB_REF_NAME", ""),
        lock=locked,
    )


def main():
    errors = current_release_errors()
    if errors:
        print("Release validation failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"Release validation passed for Rama {VERSION} (macOS arm64).")
    return 0
