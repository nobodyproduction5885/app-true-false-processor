"""Inspect local wheel and source archive contents without installing or extracting them."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import tarfile
import tomllib
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

REQUIRED_WHEEL_PATHS = (
    "true_false_processor/__init__.py",
    "true_false_processor/cli.py",
    "true_false_processor/packs/__init__.py",
    "true_false_processor/packs/core-meaning-workspace-v1.json",
    "true_false_processor/packs/personal-operating-profile-v1.json",
    "true_false_processor/packs/portfolio-fit-v1.json",
    "true_false_processor/packs/project-health-v1.json",
    "true_false_processor/py.typed",
    "true_false_processor/schemas/__init__.py",
    "true_false_processor/schemas/evaluation-run-v1.schema.json",
    "true_false_processor/schemas/questionnaire-v1.schema.json",
    "true_false_processor/schemas/truth-ledger-v1.schema.json",
    "true_false_processor/schemas/truth-projection-v1.schema.json",
    "true_false_processor/schemas/workspace-backup-manifest-v1.schema.json",
    "true_false_processor/schemas/workspace-follow-through-v1.schema.json",
    "true_false_processor/schemas/workspace-pack-v1.schema.json",
    "true_false_processor/schemas/workspace-responses-v1.schema.json",
    "true_false_processor/schemas/workspace-scorecard-v1.schema.json",
    "true_false_processor/schemas/workspace-snapshot-v1.schema.json",
    "true_false_processor/schemas/workspace-template-v1.schema.json",
    "true_false_processor/schemas/workspace-v1.schema.json",
    "true_false_processor/truth_acceptance.py",
    "true_false_processor/truth_agent.py",
    "true_false_processor/truth_authorization.py",
    "true_false_processor/truth_backup.py",
    "true_false_processor/truth_bindings.py",
    "true_false_processor/truth_cli.py",
    "true_false_processor/truth_http.py",
    "true_false_processor/truth_models.py",
    "true_false_processor/truth_operations.py",
    "true_false_processor/truth_plans.py",
    "true_false_processor/truth_projection.py",
    "true_false_processor/truth_resolution.py",
    "true_false_processor/truth_service.py",
    "true_false_processor/truth_store.py",
    "true_false_processor/truth_sync.py",
    "true_false_processor/truth_validation.py",
    "true_false_processor/web/__init__.py",
    "true_false_processor/web/app.js",
    "true_false_processor/web/errors.js",
    "true_false_processor/web/follow-through.css",
    "true_false_processor/web/follow-through.js",
    "true_false_processor/web/index.html",
    "true_false_processor/web/lifecycle.css",
    "true_false_processor/web/lifecycle.js",
    "true_false_processor/web/packs.css",
    "true_false_processor/web/packs.js",
    "true_false_processor/web/studio.css",
    "true_false_processor/web/studio.js",
    "true_false_processor/web/styles.css",
    "true_false_processor/web/truth.css",
    "true_false_processor/web/truth.js",
    "true_false_processor/workspace_acceptance.py",
    "true_false_processor/workspace_backup.py",
    "true_false_processor/workspace_defaults.py",
    "true_false_processor/workspace_diagnostics.py",
    "true_false_processor/workspace_export.py",
    "true_false_processor/workspace_follow_through.py",
    "true_false_processor/workspace_follow_through_cli.py",
    "true_false_processor/workspace_follow_through_http.py",
    "true_false_processor/workspace_follow_through_store.py",
    "true_false_processor/workspace_lifecycle.py",
    "true_false_processor/workspace_lifecycle_cli.py",
    "true_false_processor/workspace_lifecycle_http.py",
    "true_false_processor/workspace_lifecycle_service.py",
    "true_false_processor/workspace_longitudinal.py",
    "true_false_processor/workspace_models.py",
    "true_false_processor/workspace_pack_http.py",
    "true_false_processor/workspace_pack_io.py",
    "true_false_processor/workspace_pack_service.py",
    "true_false_processor/workspace_packs.py",
    "true_false_processor/workspace_review.py",
    "true_false_processor/workspace_scoring.py",
    "true_false_processor/workspace_server.py",
    "true_false_processor/workspace_service.py",
    "true_false_processor/workspace_snapshots.py",
    "true_false_processor/workspace_store.py",
    "true_false_processor/workspace_studio.py",
    "true_false_processor/workspace_studio_http.py",
    "true_false_processor/workspace_studio_ids.py",
    "true_false_processor/workspace_studio_service.py",
    "true_false_processor/workspace_templates.py",
    "true_false_processor/workspace_validation.py",
)
REQUIRED_SDIST_SUFFIXES = (
    "/docs/ASSESSMENT_PACKS.md",
    "/PROJECT_RULESET.md", "/TASKLIST.md", "/docs/PACKAGE_REVIEW.md",
    "/docs/V0.9-PUBLICATION-DECISION.md", "/docs/FOLLOW_THROUGH_AND_LONGITUDINAL.md",
    "/.gitignore", "/pyproject.toml", "/LICENSE", "/README.md", "/docs/STATUS.md",
    "/docs/MEANING_ARCHITECTURE.md", "/docs/ORGANIZATION_ALIGNMENT.md",
    "/docs/REVIEW_CYCLES.md", "/docs/RENDERED_ACCEPTANCE.md", "/docs/RELEASE_PROCESS.md",
    "/tests/fixtures/workspace-v020.json", "/tests/fixtures/responses-v030.json",
    "/tests/fixtures/snapshot-v030.json", "/scripts/verify_release_candidate.py",
    *("/src/" + name for name in REQUIRED_WHEEL_PATHS),
)
PERSONAL_FILES = {
    "responses.json", "response-history.json", "review-sessions.json", "follow-through.json",
    "follow-through-export.json", "observations.json", "workspace.json", "scorecard.json",
}


class ReleaseVerificationError(ValueError):
    """A package failed a local layout or identity check."""


def _check_name(name: str, seen: set[str]) -> None:
    key = name.casefold()
    parts = key.split("/")
    if (key in seen or "\\" in key or ":" in key or
            any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in parts)):
        raise ReleaseVerificationError("prohibited or duplicate archive path")
    seen.add(key)
    if ".github" in parts:
        raise ReleaseVerificationError("GitHub automation configuration in package")
    if "validation-workspace" in parts:
        raise ReleaseVerificationError("test workspace")
    if (set(parts) & {"snapshots", "downloads", ".git", "node_modules", "__pycache__",
                      "follow-through.html"} or
            any(p.startswith((".env", ".venv", ".release-venv")) for p in parts)):
        raise ReleaseVerificationError("prohibited archive member")
    if parts[-1] in PERSONAL_FILES:
        raise ReleaseVerificationError("prohibited personal data")


def _receipt(path: Path) -> dict[str, object]:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest().upper()
    return {"filename": path.name, "size_bytes": path.stat().st_size, "sha256": digest}


def verify_release_candidate(root: Path, dist_dir: Path, version: str) -> dict[str, object]:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or project["version"] != version:
        raise ReleaseVerificationError("unexpected project version")
    stem = "true_false_processor-" + version
    wheel = dist_dir / (stem + "-py3-none-any.whl")
    sdist = dist_dir / (stem + ".tar.gz")
    for path in (wheel, sdist):
        if path.is_symlink() or not path.is_file():
            raise ReleaseVerificationError("expected regular local package files")
    meta = stem + ".dist-info/"
    seen: set[str] = set()
    with ZipFile(wheel) as archive:
        for entry in archive.infolist():
            _check_name(entry.filename.rstrip("/"), seen)
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise ReleaseVerificationError("prohibited wheel link")
        files = {entry.filename for entry in archive.infolist() if not entry.is_dir()}
        if not {meta + n for n in ("METADATA", "RECORD", "WHEEL", "entry_points.txt",
                                  "licenses/LICENSE")} <= files:
            raise ReleaseVerificationError("missing canonical metadata")
        if archive.getinfo(meta + "METADATA").file_size > 2_000_000:
            raise ReleaseVerificationError("oversized metadata")
        doc = BytesParser().parsebytes(archive.read(meta + "METADATA"))
        if doc["Name"] != project["name"] or doc["Version"] != version:
            raise ReleaseVerificationError("wheel identity mismatch")
        for requirement in doc.get_all("Requires-Dist", []):
            if re.match(r"(?i)^selenium\b", requirement.strip()):
                marker = requirement.partition(";")[2].strip().replace("'", '"')
                if not re.fullmatch(r'extra\s*==\s*"(acceptance|dev)"', marker):
                    raise ReleaseVerificationError("expected optional Selenium")
    seen.clear()
    source: set[str] = set()
    with tarfile.open(sdist, "r:gz") as archive:
        for item in archive:
            name = item.name.rstrip("/")
            if name != stem and not name.startswith(stem + "/"):
                raise ReleaseVerificationError("expected canonical root")
            _check_name(name, seen)
            if item.isfile():
                source.add(name[len(stem):])
            elif not item.isdir():
                raise ReleaseVerificationError("prohibited source link or device")
    missing = (set(REQUIRED_WHEEL_PATHS) - files) | (set(REQUIRED_SDIST_SUFFIXES) - source)
    if missing:
        raise ReleaseVerificationError("missing required package files: " + ", ".join(sorted(missing)))
    return {
        "status": "archive-layout-checked",
        "selected_package_version": version,
        "package_version_decision_required": False,
        "publication_decision_required": True,
        "selected_publication_disposition": "pending",
        "publication_authorized": False,
        "wheel": {**_receipt(wheel), "metadata_name": project["name"], "metadata_version": version},
        "sdist": _receipt(sdist),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--dist-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    try:
        result = verify_release_candidate(
            Path(__file__).resolve().parents[1], args.dist_dir, args.expected_version
        )
    except ReleaseVerificationError as exc:
        parser.exit(1, str(exc) + "\n")
    print(json.dumps(result, indent=2))
