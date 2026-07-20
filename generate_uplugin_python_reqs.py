#!/usr/bin/env python3
"""
Generate UE5 .uplugin PythonRequirements JSON from a requirements.txt file.

For each requirement this script:
  1. resolves/normalizes the package name for PyPI,
  2. resolves the pinned version,
  3. fetches release file digests from PyPI,
  4. emits a JSON-serializable list matching the .uplugin schema.

Usage:
    python generate_uplugin_python_reqs.py requirements.txt [--platform All] [--out plugin.json] [--update /path/to/plugin.uplugin]

Notes:
    - Uses the PyPI JSON API: https://pypi.org/pypi/<package>/json
    - If a requirements line already pins with ==, that version is used; otherwise the latest
      stable release is selected.
    - All hashes returned are SHA-256 digests, suitable for Pip Strict Hash Checking.
    - Only stdlib is used — no `pip`, `requests`, or `setuptools` needed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


PYPI_JSON_URL = "https://pypi.org/pypi/{package}/json"
USER_AGENT = "ue-python-req-gen/1.0"


def normalize_package_name(name: str) -> str:
    """PEP 503 normalization."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirement_line(line: str) -> Optional[Tuple[str, Optional[str]]]:
    """
    Return (normalized_package_name, version_spec_or_None) from one line of requirements.txt.

    Skips blanks, comments, and -r / -i / --index-url flags.
    """
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if line.startswith("-"):
        return None

    # Strip environment markers: numpy >=1.0 ; python_version >= "3.8"
    pkg_part = line.split(";")[0].strip()

    # Strip version specifiers
    m = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*([=<>!~]+.*)?$", pkg_part)
    if not m:
        return None

    name = normalize_package_name(m.group(1))
    spec = m.group(2).strip() if m.group(2) else None
    return name, spec


def fetch_pypi_json(package: str, *, index_url: Optional[str] = None) -> Dict[str, Any]:
    """Fetch PyPI JSON metadata for a package."""
    if index_url:
        url = f"{index_url.rstrip('/')}/{package}/json"
    else:
        url = PYPI_JSON_URL.format(package=package)

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"Failed to fetch PyPI data for '{package}' from {url}: {exc.code} {exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error fetching '{package}': {exc.reason}") from exc


def _ver_key(v: str) -> Tuple:
    parts = re.split(r"[.-]", v)
    key = []
    for p in parts:
        if p.isdigit():
            key.append((0, int(p)))
        else:
            key.append((1, p))
    return tuple(key)


def version_satisfies(version: str, version_spec: str) -> bool:
    """Return True when a version satisfies a simple PEP 440-style specifier string."""
    for token in version_spec.split(","):
        token = token.strip()
        if not token:
            continue

        m = re.match(r"^(==|!=|>=|<=|>|<|~=)\s*([A-Za-z0-9][A-Za-z0-9_.-]*)$", token)
        if not m:
            raise ValueError(f"Unsupported version specifier: {token}")

        op, bound = m.groups()
        version_key = _ver_key(version)
        bound_key = _ver_key(bound)

        if op == "==":
            if version_key != bound_key:
                return False
        elif op == "!=":
            if version_key == bound_key:
                return False
        elif op == ">=":
            if version_key < bound_key:
                return False
        elif op == ">":
            if version_key <= bound_key:
                return False
        elif op == "<=":
            if version_key > bound_key:
                return False
        elif op == "<":
            if version_key >= bound_key:
                return False
        elif op == "~=":
            if version_key < bound_key:
                return False
            # Keep this conservative: allow the same release or any later release
            # until the next major version when the bound has at least one dot.
            bound_parts = [p for p in re.split(r"[.-]", bound) if p]
            if len(bound_parts) >= 2:
                upper_parts = bound_parts[:-1]
                upper_parts[-1] = str(int(upper_parts[-1]) + 1)
                upper = ".".join(upper_parts)
                if version_key >= _ver_key(upper):
                    return False

    return True


def resolve_version(info: Dict[str, Any], version_spec: Optional[str]) -> str:
    """
    Resolve the version string to pin.

    - If version_spec starts with '==', use that version verbatim.
    - If version_spec contains a range operator like '>=', pick the exact release
      that satisfies the constraint.
    - Otherwise pick the newest stable, non-yanked release.
    """
    if version_spec and version_spec.startswith("=="):
        return version_spec[2:].strip()

    releases: Dict[str, List[Dict[str, Any]]] = info.get("releases", {})
    non_yanked = [
        ver
        for ver, files in releases.items()
        if not any(f.get("yanked", False) for f in files)
    ]

    if version_spec:
        candidates = [
            ver for ver in non_yanked if version_satisfies(ver, version_spec)
        ]
        if candidates:
            candidates.sort(key=_ver_key)
            return candidates[0]

    stable_candidates: List[str] = []
    for ver, files in releases.items():
        if any(f.get("yanked", False) for f in files):
            continue
        if re.search(r"[a-zA-Z]", ver):
            # Skip pre-releases / developmental releases for stable default
            continue
        stable_candidates.append(ver)

    if not stable_candidates:
        # Fall back: allow pre-releases if no stable version exists
        stable_candidates = [
            ver
            for ver, files in releases.items()
            if not any(f.get("yanked", False) for f in files)
        ]

    if not stable_candidates:
        raise ValueError(
            f"No installable release found for '{info['info']['name']}'"
        )

    stable_candidates.sort(key=_ver_key, reverse=True)
    return stable_candidates[0]


def get_hashes(info: Dict[str, Any], version: str) -> List[str]:
    """Collect SHA-256 hashes for every file of the requested release."""
    release_files = info.get("releases", {}).get(version, [])
    hashes: List[str] = []
    for f in release_files:
        digests = f.get("digests") or {}
        sha = digests.get("sha256")
        if sha:
            hashes.append(sha)
    if not hashes:
        raise ValueError(
            f"No SHA-256 digests found for '{info['info']['name']} {version}'"
        )
    return hashes


def build_requirement_line(
    pypi_name: str, version: str, hashes: List[str]
) -> str:
    line = f"{pypi_name}=={version}"
    for h in hashes:
        line += f" --hash=sha256:{h}"
    return line


def generate_requirements(
    requirements_txt: str,
    *,
    platform: str = "All",
    index_url: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Parse requirements.txt and return a list in the .uplugin PythonRequirements format.
    """
    with open(requirements_txt, "r", encoding="utf-8") as f:
        lines = f.readlines()

    parsed: List[Tuple[str, Optional[str]]] = []
    for line in lines:
        result = parse_requirement_line(line)
        if result:
            parsed.append(result)

    if not parsed:
        return []

    block: Dict[str, Any] = {
        "Platform": platform,
        "Requirements": [],
    }
    if index_url:
        block["ExtraIndexUrls"] = [index_url]

    for pkg_name, spec in parsed:
        info = fetch_pypi_json(pkg_name, index_url=index_url)
        pypi_name = info["info"]["name"]
        version = resolve_version(info, spec)
        hashes = get_hashes(info, version)
        req_line = build_requirement_line(pypi_name, version, hashes)
        block["Requirements"].append(req_line)

    return [block]


def maybe_update_uplugin(uplugin_path: str, requirements: List[Dict[str, Any]]) -> None:
    """Best-effort: update the PythonRequirements field in-place in a .uplugin file."""
    with open(uplugin_path, "r", encoding="utf-8") as f:
        text = f.read()

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Could not parse .uplugin JSON in '{uplugin_path}': {exc}"
        ) from exc

    if not isinstance(data, dict):
        raise RuntimeError(
            f"Expected the top-level object in '{uplugin_path}' to be a JSON object."
        )

    data["PythonRequirements"] = requirements

    with open(uplugin_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
        f.write("\n")
    print(f"Updated PythonRequirements in {uplugin_path}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate UE5 .uplugin PythonRequirements JSON from requirements.txt"
    )
    parser.add_argument("requirements_txt", help="Path to requirements.txt")
    parser.add_argument(
        "--platform",
        default="All",
        choices=["All", "Linux", "Mac", "Win64"],
        help="Platform target for the requirements block (default: All)",
    )
    parser.add_argument(
        "--index-url",
        default=None,
        help="Optional extra/override package index URL",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Write PythonRequirements JSON to this file instead of stdout",
    )
    parser.add_argument(
        "--update",
        default=None,
        metavar="PLUGIN.UPLUGIN",
        help="Update the PythonRequirements field inside the given .uplugin file",
    )
    args = parser.parse_args()

    try:
        reqs = generate_requirements(
            args.requirements_txt,
            platform=args.platform,
            index_url=args.index_url,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    output = json.dumps(reqs, indent=4)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(output + "\n")
        print(f"Wrote PythonRequirements JSON to {args.out}", file=sys.stderr)
    else:
        print(output)

    if args.update:
        try:
            maybe_update_uplugin(args.update, reqs)
        except Exception as exc:
            print(f"Error updating .uplugin: {exc}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
