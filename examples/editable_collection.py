"""Create a collection in Python or verify the example's TypeScript edits."""

import argparse
from pathlib import Path

from vector_db_native import DocumentCollection


def create(path: Path) -> None:
    with DocumentCollection.create(path) as help_center:
        help_center.upsert(101, "Restore the database from a scheduled backup.", tag=7)
        help_center.upsert(102, "Reset your password using the account recovery email.", tag=8)
        hit, = help_center.search("How do I restore a database backup?", k=1, tag=7)
        print(f"Created {path}\n[{hit.id}] {hit.passage}")


def verify(path: Path) -> None:
    with DocumentCollection(path) as help_center:
        hit, = help_center.search("Restore the snapshot to a staging database first.", k=1, tag=7)
        if hit.id != 101 or hit.squared_distance != 0 or help_center.search("password recovery", tag=8):
            raise RuntimeError("The TypeScript update and delete did not persist")
        print(f"Reopened {path}\n[{hit.id}] {hit.passage}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "verify"))
    parser.add_argument("path", type=Path)
    options = parser.parse_args()
    {"create": create, "verify": verify}[options.action](options.path)
