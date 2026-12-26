"""Prepare a runnable project tree from an extracted course delivery package."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil


def prepare(package: Path, destination: Path) -> None:
    package = package.resolve(strict=True)
    destination = destination.resolve()
    implementation = package / "完整实现"
    evidence = package / "数据与证据"
    if not implementation.is_dir() or not (evidence / "data" / "fixtures").is_dir():
        raise FileNotFoundError("Package implementation or fixed fixtures are missing")
    if destination.exists():
        raise FileExistsError(f"Destination already exists: {destination}")
    if destination == package or package in destination.parents:
        raise ValueError("Destination must be outside the source package")

    shutil.copytree(implementation, destination)
    shutil.copytree(evidence / "data" / "fixtures", destination / "data" / "fixtures")
    shutil.copytree(evidence / "evaluation", destination / "evaluation")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.package, args.destination)
    print(f"Prepared runnable tree: {args.destination.resolve()}")


if __name__ == "__main__":
    main()
