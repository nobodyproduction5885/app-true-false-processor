from __future__ import annotations

import argparse
import json
from pathlib import Path

from true_false_processor.workspace_defaults import default_workspace
from true_false_processor.workspace_packs import build_builtin_pack_documents

_FILENAMES = {
    "core_meaning_workspace": "core-meaning-workspace-v1.json",
    "personal_operating_profile": "personal-operating-profile-v1.json",
    "portfolio_fit": "portfolio-fit-v1.json",
    "project_health": "project-health-v1.json",
}


def generate_builtin_pack_resources(destination: str | Path) -> tuple[Path, ...]:
    output = Path(destination)
    output.mkdir(parents=True, exist_ok=True)
    expected = set(_FILENAMES.values())
    for existing in output.glob("*.json"):
        if existing.name not in expected:
            raise ValueError(f"unexpected built-in pack resource already exists: {existing}")

    created: list[Path] = []
    # Generation owns the bridge from the canonical v0.5 seed to resources.
    # Runtime loading intentionally reads only the committed package files.
    for pack in build_builtin_pack_documents(default_workspace()):
        pack_id = str(pack["pack_id"])
        filename = _FILENAMES.get(pack_id)
        if filename is None:
            raise ValueError(f"no canonical filename is configured for built-in pack {pack_id}")
        path = output / filename
        rendered = json.dumps(pack, indent=2, sort_keys=True) + "\n"
        path.write_text(rendered, encoding="utf-8", newline="\n")
        created.append(path)
    return tuple(sorted(created))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate canonical built-in assessment-pack JSON resources.",
    )
    parser.add_argument(
        "--output-dir",
        default="src/true_false_processor/packs",
        help="Repository-relative or absolute destination directory.",
    )
    args = parser.parse_args(argv)
    created = generate_builtin_pack_resources(args.output_dir)
    print(
        json.dumps(
            {
                "generated": [str(path) for path in created],
                "count": len(created),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
