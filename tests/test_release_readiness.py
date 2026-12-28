from __future__ import annotations

import hashlib
import io
import runpy
import tarfile
import tomllib
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).parents[1]
VERSION = "0.9.0"


def test_project_metadata_declares_release_candidate_identity() -> None:
    document = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = document["project"]

    assert project["name"] == "true-false-processor"
    assert project["version"] == VERSION
    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE"]
    assert project["authors"] == [{"name": "Nobodyworld"}]
    assert project["maintainers"] == [{"name": "Nobodyworld"}]
    assert project["urls"]["Repository"] == (
        "https://github.com/nobodyproduction5885/app-true-false-processor"
    )
    assert "Development Status :: 3 - Alpha" in project["classifiers"]
    assert "Intended Audience :: End Users/Desktop" in project["classifiers"]
    assert "Typing :: Typed" in project["classifiers"]
    assert "Operating System :: OS Independent" not in project["classifiers"]
    assert {
        "Operating System :: Microsoft :: Windows",
        "Operating System :: POSIX :: Linux",
        "Operating System :: MacOS",
    } <= set(project["classifiers"])

    optional = project["optional-dependencies"]
    assert optional["acceptance"] == ["selenium>=4.46,<5"]
    assert "selenium>=4.46,<5" in optional["dev"]

    package_data = document["tool"]["setuptools"]["package-data"]
    assert package_data["true_false_processor"] == ["py.typed"]
    assert package_data["true_false_processor.schemas"] == ["*.json"]
    assert package_data["true_false_processor.web"] == ["*.html", "*.js", "*.css"]


def test_license_and_security_policy_have_no_placeholders() -> None:
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8-sig")
    security_text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")

    assert "Permission is hereby granted" in license_text
    assert 'THE SOFTWARE IS PROVIDED "AS IS"' in license_text
    assert "Copyright (c) 2025-2026 Nobodyworld" in license_text
    for placeholder in ("organization.com", "TBD", "TODO", "within 48 hours"):
        assert placeholder not in security_text
    assert "No public package release is currently supported" in security_text
    assert "--allow-network" in security_text
    assert "does not add authentication" in security_text


def test_active_candidate_docs_cover_scoped_meaning_and_local_history() -> None:
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    workspace = (ROOT / "docs/WORKSPACE.md").read_text(encoding="utf-8")
    privacy = (ROOT / "docs/PRIVACY_AND_GOVERNANCE.md").read_text(encoding="utf-8")
    lifecycle = (ROOT / "docs/LIFECYCLE_AND_PORTABILITY.md").read_text(encoding="utf-8")

    assert "--expected-version 0.9.0" in contributing
    assert "--expected-version 0.7.0" not in contributing
    assert "concept families" in contributing
    assert "concise rationale" in contributing
    assert "public `0.9.0` alpha" in security
    assert "previous `0.7.0` baseline" in security
    assert "snapshots/*.json" in security
    assert "10 hierarchy nodes" in workspace
    assert "16 scoped" in workspace
    assert "36 balanced non-sensitive questions" in workspace
    assert "project-health measures only" in workspace
    assert "combined numeric score" in workspace
    assert "snapshots/" in workspace
    assert "follow-through.json" in workspace
    assert "human-authored" in workspace.casefold()
    assert "immutable snapshots" in privacy
    assert "exported scorecards" in privacy
    assert "events" in privacy.casefold()
    assert "sessions" in privacy.casefold()
    assert "Atomic no-replace publication" in lifecycle
    assert "Windows, Linux, and macOS" in lifecycle
    assert "restore fails closed" in lifecycle
    assert "unverified" in lifecycle


def test_release_policy_requires_separate_owner_authorization() -> None:
    release_process = (ROOT / "docs/RELEASE_PROCESS.md").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    acceptance = (ROOT / "docs/RENDERED_ACCEPTANCE.md").read_text(encoding="utf-8")
    meaning = (ROOT / "docs/MEANING_ARCHITECTURE.md").read_text(encoding="utf-8")

    assert "does **not** authorize publication" in release_process
    assert "READY FOR OWNER RELEASE DECISION" in release_process
    assert VERSION in release_process
    assert "0.2.0" in changelog
    assert "superseded" in changelog.lower()
    assert "public 0.9.0 alpha" in readme
    assert VERSION in readme
    assert "concept family" in spec.casefold()
    assert "workspace accept" in acceptance
    assert "Microsoft Edge" in acceptance
    assert "project state" in meaning.casefold()
    assert "immutable snapshots" in meaning.casefold()


def test_only_reviewed_source_checks_run_on_github() -> None:
    workflows = ROOT / ".github" / "workflows"
    approved = workflows / "public-source.yml"
    assert not workflows.is_symlink()
    assert list(workflows.iterdir()) == [approved]
    assert approved.is_file() and not approved.is_symlink()
    data = approved.read_bytes().replace(b"\r\n", b"\n")
    expected = "075d35ad8fcac699b90dbf09345d53c381289e3be4ece310411dec8cbcefa7eb"
    assert hashlib.sha256(data).hexdigest() == expected
    assert b"contents: read" in data and b"persist-credentials: false" in data
    assert b"pull_request_target" not in data and b"secrets." not in data


def test_release_checks_remain_local() -> None:
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    verifier = (ROOT / "scripts" / "verify_release_candidate.py").read_text(encoding="utf-8")
    process = (ROOT / "docs" / "RELEASE_PROCESS.md").read_text(encoding="utf-8")
    for filename in (".github/workflows/ci.yml", ".github/workflows/release.yml"):
        assert filename not in manifest
        assert f"/{filename}" not in verifier
    for command in (
        "python -m pytest",
        "python -m build",
        "python scripts/verify_release_candidate.py",
        "workspace accept",
    ):
        assert command in process
    assert "publication_authorized" in verifier
    assert "GitHub Actions runs read-only source and contract checks" in process
    assert "Release checks run locally" in process


def test_release_validation_outputs_are_ignored_but_schema_resources_are_visible() -> None:
    ignore_rules = set((ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())

    assert {
        "/.venv-*/",
        "/.release-venv/",
        "/.tmp-v040-*/",
        "/artifacts/v040-*",
        "/.tmp-v070-*/",
        "/artifacts/v070-*",
    } <= ignore_rules
    assert "!/src/true_false_processor/schemas/*.json" in ignore_rules


def test_manifest_and_package_data_cover_workspace_resources() -> None:
    manifest = set((ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines())
    required = {
        "include LICENSE",
        "include .gitignore",
        "include CHANGELOG.md",
        "include SECURITY.md",
        "include CONTRIBUTING.md",
        "include TASKLIST.md",
        "include docs/AUTHORING.md",
        "include docs/PACKAGE_REVIEW.md",
        "include docs/DIAGNOSTICS.md",
        "include docs/MEANING_ARCHITECTURE.md",
        "include docs/ORGANIZATION_ALIGNMENT.md",
        "include docs/FOLLOW_THROUGH_AND_LONGITUDINAL.md",
        "include docs/WORKSPACE.md",
        "include docs/RENDERED_ACCEPTANCE.md",
        "include docs/RELEASE_PROCESS.md",
        "include docs/PRIVACY_AND_GOVERNANCE.md",
        "include docs/SCHEMA_AND_PERSISTENCE.md",
        "include scripts/verify_release_candidate.py",
        "recursive-include tests/fixtures *.json",
        "recursive-include src/true_false_processor/schemas *.json",
        "recursive-include src/true_false_processor/web *.html *.js *.css",
    }
    assert required <= manifest

    for path in (
        "src/true_false_processor/workspace_acceptance.py",
        "src/true_false_processor/workspace_models.py",
        "src/true_false_processor/workspace_server.py",
        "src/true_false_processor/workspace_snapshots.py",
        "src/true_false_processor/workspace_follow_through.py",
        "src/true_false_processor/workspace_follow_through_cli.py",
        "src/true_false_processor/workspace_follow_through_http.py",
        "src/true_false_processor/workspace_follow_through_store.py",
        "src/true_false_processor/workspace_longitudinal.py",
        "src/true_false_processor/schemas/workspace-snapshot-v1.schema.json",
        "src/true_false_processor/schemas/workspace-follow-through-v1.schema.json",
        "src/true_false_processor/web/index.html",
        "src/true_false_processor/web/app.js",
        "src/true_false_processor/web/errors.js",
        "src/true_false_processor/web/follow-through.js",
        "src/true_false_processor/web/follow-through.css",
        "src/true_false_processor/web/styles.css",
        "src/true_false_processor/py.typed",
    ):
        assert (ROOT / path).is_file()


def _write_fake_wheel(
    path: Path,
    required_paths: tuple[str, ...],
    *,
    additional_requirements: tuple[str, ...] = (),
    extra_entries: dict[str, str] | None = None,
    omitted: set[str] | None = None,
) -> None:
    extra_requirement_lines = "".join(
        f"Requires-Dist: {requirement}\n" for requirement in additional_requirements
    )
    metadata = f"""Metadata-Version: 2.4
Name: true-false-processor
Version: {VERSION}
Requires-Python: >=3.11
License-Expression: MIT
License-File: LICENSE
Project-URL: Repository, https://github.com/nobodyproduction5885/app-true-false-processor
Classifier: Development Status :: 3 - Alpha
Classifier: Typing :: Typed
Requires-Dist: jsonschema<5,>=4.23
Requires-Dist: PyYAML<7,>=6.0.2
Requires-Dist: rfc3339-validator<1,>=0.1.4
Requires-Dist: selenium<5,>=4.46; extra == "acceptance"
{extra_requirement_lines}

"""
    dist_info = f"true_false_processor-{VERSION}.dist-info"
    entries = {
        name: "" if name == "true_false_processor/py.typed" else "fixture\n"
        for name in required_paths
    }
    entries["true_false_processor/__init__.py"] = (
        ROOT / "src/true_false_processor/__init__.py"
    ).read_text(encoding="utf-8")
    entries.update(
        {
            f"{dist_info}/METADATA": metadata,
            f"{dist_info}/WHEEL": (
                "Wheel-Version: 1.0\n"
                "Generator: release-readiness-test\n"
                "Root-Is-Purelib: true\n"
                "Tag: py3-none-any\n"
            ),
            f"{dist_info}/entry_points.txt": (
                "[console_scripts]\ntrue-false-processor = true_false_processor.cli:main\n"
            ),
            f"{dist_info}/licenses/LICENSE": "MIT License\n",
            f"{dist_info}/RECORD": "release-readiness fixture record\n",
        }
    )
    entries.update(extra_entries or {})
    for name in omitted or set():
        entries.pop(name, None)
    with ZipFile(path, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


def _write_fake_sdist(
    path: Path,
    suffixes: tuple[str, ...],
    *,
    root: str | None = None,
    extra_entries: dict[str, bytes] | None = None,
) -> None:
    prefix = root or f"true_false_processor-{VERSION}"
    entries = {prefix + suffix: b"release candidate fixture\n" for suffix in suffixes}
    entries[f"{prefix}/PKG-INFO"] = f"""Metadata-Version: 2.4
Name: true-false-processor
Version: {VERSION}
Requires-Python: >=3.11

""".encode()
    entries.update(extra_entries or {})
    with tarfile.open(path, "w:gz") as archive:
        for name, content in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))


def test_release_candidate_verifier_reports_no_publication_authority(tmp_path: Path) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()

    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(wheel, namespace["REQUIRED_WHEEL_PATHS"])
    _write_fake_sdist(sdist, namespace["REQUIRED_SDIST_SUFFIXES"])

    report = namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)

    assert report["status"] == "archive-layout-checked"
    assert report["package_version_decision_required"] is False
    assert report["selected_package_version"] == VERSION
    assert report["publication_decision_required"] is True
    assert report["selected_publication_disposition"] == "pending"
    assert report["publication_authorized"] is False
    assert report["wheel"] == {
        "filename": wheel.name,
        "metadata_name": "true-false-processor",
        "metadata_version": VERSION,
        "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest().upper(),
        "size_bytes": wheel.stat().st_size,
    }
    assert report["sdist"] == {
        "filename": sdist.name,
        "sha256": hashlib.sha256(sdist.read_bytes()).hexdigest().upper(),
        "size_bytes": sdist.stat().st_size,
    }


def test_release_verifier_contract_names_are_independent_literals() -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))

    assert {
        "true_false_processor/__init__.py",
        "true_false_processor/cli.py",
        "true_false_processor/workspace_acceptance.py",
        "true_false_processor/workspace_review.py",
        "true_false_processor/workspace_snapshots.py",
        "true_false_processor/workspace_follow_through.py",
        "true_false_processor/workspace_follow_through_cli.py",
        "true_false_processor/workspace_follow_through_http.py",
        "true_false_processor/workspace_follow_through_store.py",
        "true_false_processor/workspace_longitudinal.py",
        "true_false_processor/schemas/workspace-snapshot-v1.schema.json",
        "true_false_processor/schemas/workspace-follow-through-v1.schema.json",
        "true_false_processor/web/follow-through.js",
        "true_false_processor/web/follow-through.css",
    } <= set(namespace["REQUIRED_WHEEL_PATHS"])
    assert {
        "/.gitignore",
        "/pyproject.toml",
        "/docs/MEANING_ARCHITECTURE.md",
        "/docs/ORGANIZATION_ALIGNMENT.md",
        "/docs/V0.9-PUBLICATION-DECISION.md",
        "/docs/REVIEW_CYCLES.md",
        "/docs/RENDERED_ACCEPTANCE.md",
        "/src/true_false_processor/workspace_review.py",
        "/src/true_false_processor/workspace_snapshots.py",
        "/src/true_false_processor/workspace_follow_through.py",
        "/src/true_false_processor/workspace_follow_through_cli.py",
        "/src/true_false_processor/workspace_follow_through_http.py",
        "/src/true_false_processor/workspace_follow_through_store.py",
        "/src/true_false_processor/workspace_longitudinal.py",
        "/src/true_false_processor/schemas/workspace-snapshot-v1.schema.json",
        "/src/true_false_processor/schemas/workspace-follow-through-v1.schema.json",
        "/TASKLIST.md",
        "/docs/PACKAGE_REVIEW.md",
        "/tests/fixtures/workspace-v020.json",
        "/tests/fixtures/responses-v030.json",
        "/tests/fixtures/snapshot-v030.json",
        "/src/true_false_processor/web/follow-through.js",
        "/src/true_false_processor/web/follow-through.css",
    } <= set(namespace["REQUIRED_SDIST_SUFFIXES"])


def test_publication_decision_contract_is_current_and_non_authorizing() -> None:
    publication = (ROOT / "docs/V0.9-PUBLICATION-DECISION.md").read_text(encoding="utf-8")
    ruleset = (ROOT / "PROJECT_RULESET.md").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    expected = {
        "selected_package_version": VERSION,
        "publication_decision_required": "true",
        "selected_publication_disposition": "pending",
        "publication_authorized": "false",
    }

    for document in (publication, ruleset):
        for key, value in expected.items():
            recorded = [
                line.partition(": ")[2]
                for line in document.splitlines()
                if line.startswith(f"{key}: ")
            ]
            assert recorded and set(recorded) == {value}
    assert "Unreleased · 0.9.0 alpha" in changelog
    assert "An explicit release decision is still required" in publication
    assert "Decision scope" in publication
    for forbidden_claim in (
        "tag created",
        "GitHub release created",
        "package uploaded",
        "deployment completed",
        "Actions enabled",
        "repository made public",
        "publication completed",
    ):
        assert forbidden_claim not in publication


def test_release_verifier_rejects_incomplete_wheel_metadata(tmp_path: Path) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    missing = f"true_false_processor-{VERSION}.dist-info/RECORD"
    _write_fake_wheel(wheel, namespace["REQUIRED_WHEEL_PATHS"], omitted={missing})
    _write_fake_sdist(sdist, namespace["REQUIRED_SDIST_SUFFIXES"])

    with pytest.raises(namespace["ReleaseVerificationError"], match="missing canonical metadata"):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


def test_release_verifier_rejects_unconditional_selenium(tmp_path: Path) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(
        wheel,
        namespace["REQUIRED_WHEEL_PATHS"],
        additional_requirements=("selenium<5,>=4.46",),
    )
    _write_fake_sdist(sdist, namespace["REQUIRED_SDIST_SUFFIXES"])

    with pytest.raises(namespace["ReleaseVerificationError"], match="optional Selenium"):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


@pytest.mark.parametrize(
    "member",
    (
        "snapshots/2026-08-01.json",
        "follow-through.html",
        "downloads/scorecard.json",
        ".release-venv/pyvenv.cfg",
        ".env.production",
    ),
)
def test_release_verifier_rejects_prohibited_wheel_members(
    tmp_path: Path,
    member: str,
) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(
        wheel,
        namespace["REQUIRED_WHEEL_PATHS"],
        extra_entries={member: "must not be packaged\n"},
    )
    _write_fake_sdist(sdist, namespace["REQUIRED_SDIST_SUFFIXES"])

    with pytest.raises(namespace["ReleaseVerificationError"], match="prohibited"):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


@pytest.mark.parametrize(
    "member",
    (
        ".github/workflows/public-source.yml",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        ".github/dependabot.yml",
        ".github/dependabot.yaml",
    ),
)
def test_release_verifier_rejects_git_automation_in_sdist(
    tmp_path: Path,
    member: str,
) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(wheel, namespace["REQUIRED_WHEEL_PATHS"])
    archived_entry = f"true_false_processor-{VERSION}/{member}"
    _write_fake_sdist(
        sdist,
        namespace["REQUIRED_SDIST_SUFFIXES"],
        extra_entries={archived_entry: b"retired automation\n"},
    )

    with pytest.raises(
        namespace["ReleaseVerificationError"],
        match="GitHub automation configuration in package",
    ):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


def test_release_verifier_rejects_generated_workspace_in_sdist(tmp_path: Path) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    root = f"true_false_processor-{VERSION}"
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(wheel, namespace["REQUIRED_WHEEL_PATHS"])
    _write_fake_sdist(
        sdist,
        namespace["REQUIRED_SDIST_SUFFIXES"],
        extra_entries={
            f"{root}/validation-workspace/workspace.json": b"{}\n",
            f"{root}/validation-workspace/responses.json": b"{}\n",
        },
    )

    with pytest.raises(namespace["ReleaseVerificationError"], match="test workspace"):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


@pytest.mark.parametrize(
    "filename",
    (
        "responses.json",
        "response-history.json",
        "review-sessions.json",
        "follow-through.json",
        "follow-through-export.json",
        "observations.json",
    ),
)
def test_release_verifier_rejects_standalone_personal_history_in_sdist(
    tmp_path: Path,
    filename: str,
) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    root = f"true_false_processor-{VERSION}"
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(wheel, namespace["REQUIRED_WHEEL_PATHS"])
    _write_fake_sdist(
        sdist,
        namespace["REQUIRED_SDIST_SUFFIXES"],
        extra_entries={f"{root}/local-report/{filename}": b"{}\n"},
    )

    with pytest.raises(namespace["ReleaseVerificationError"], match="personal data"):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


def test_release_verifier_rejects_noncanonical_sdist_root(tmp_path: Path) -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/verify_release_candidate.py"))
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    wheel = dist_dir / f"true_false_processor-{VERSION}-py3-none-any.whl"
    sdist = dist_dir / f"true_false_processor-{VERSION}.tar.gz"
    _write_fake_wheel(wheel, namespace["REQUIRED_WHEEL_PATHS"])
    _write_fake_sdist(
        sdist,
        namespace["REQUIRED_SDIST_SUFFIXES"],
        root=f"wrong-root-{VERSION}",
    )

    with pytest.raises(namespace["ReleaseVerificationError"], match="canonical root"):
        namespace["verify_release_candidate"](ROOT, dist_dir, VERSION)


def test_release_process_counts_workspace_and_truth_schema_kinds() -> None:
    release_process = (ROOT / "docs" / "RELEASE_PROCESS.md").read_text(encoding="utf-8")

    assert "all thirteen supported schema kinds" in release_process
    assert "all eight workspace kinds plus `truth-ledger` and `truth-projection`" in release_process
    assert "all eleven supported schema kinds" not in release_process
