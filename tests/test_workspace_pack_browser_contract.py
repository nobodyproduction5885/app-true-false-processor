from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from true_false_processor.workspace_acceptance import PACK_ACCEPTANCE_CHECKS

REQUIRED_PACK_ELEMENT_IDS = {
    "pack-library",
    "pack-catalog",
    "pack-selected-title",
    "pack-selected-purpose",
    "pack-selected-limitations",
    "pack-selected-counts",
    "pack-quality-summary",
    "pack-quality-findings",
    "pack-project-title",
    "pack-preview-install",
    "pack-apply-install",
    "pack-install-preview",
    "installed-pack-status",
    "pack-local-file",
    "pack-local-inspection",
    "pack-builder-nodes",
    "pack-builder-id",
    "pack-builder-version",
    "pack-builder-title",
    "pack-builder-purpose",
    "pack-builder-limitations",
    "pack-builder-audit",
    "pack-builder-export",
    "pack-feedback",
}

REQUIRED_PACK_CHECKS = {
    "pack-catalog",
    "pack-detail",
    "pack-quality-dashboard",
    "pack-structural-disclaimer",
    "pack-minimal-setup",
    "pack-standard-equivalence",
    "pack-install-preview",
    "pack-install-apply",
    "pack-install-provenance",
    "pack-install-no-history-copy",
    "pack-stale-preview",
    "pack-divergence-status",
    "pack-local-file-inspection",
    "pack-local-file-rejection",
    "pack-builder-selection",
    "pack-builder-audit",
    "pack-builder-export",
    "pack-refresh-persistence",
    "pack-restart-persistence",
    "pack-no-remote-catalog",
}


def test_pack_browser_assets_and_controls_are_packaged() -> None:
    web = files("true_false_processor.web")
    index = web.joinpath("index.html").read_text(encoding="utf-8")
    script = web.joinpath("packs.js").read_text(encoding="utf-8")
    styles = web.joinpath("packs.css").read_text(encoding="utf-8")

    assert 'src="/packs.js"' in index
    assert 'href="/packs.css"' in index
    for element_id in REQUIRED_PACK_ELEMENT_IDS:
        assert f'id="{element_id}"' in index
    assert "innerHTML" not in script
    assert "https://" not in script
    assert "http://" not in script
    assert "marketplace" not in script.casefold()
    assert "remote catalog" not in script.casefold()
    assert "psychometric validity" in (index + script).casefold()
    assert "display: grid" in styles or "display:grid" in styles


def test_pack_acceptance_matrix_is_executable() -> None:
    assert REQUIRED_PACK_CHECKS <= set(PACK_ACCEPTANCE_CHECKS)


def test_builtin_pack_resources_are_installed_files() -> None:
    pack_root = files("true_false_processor.packs")
    expected = {
        "core-meaning-workspace-v1.json",
        "personal-operating-profile-v1.json",
        "portfolio-fit-v1.json",
        "project-health-v1.json",
    }
    available = {item.name for item in pack_root.iterdir() if item.name.endswith(".json")}
    assert expected <= available


def test_release_verifier_requires_pack_assets_and_resources() -> None:
    root = Path(__file__).resolve().parents[1]
    verifier = (root / "scripts" / "verify_release_candidate.py").read_text(encoding="utf-8")
    for required in (
        "true_false_processor/workspace_packs.py",
        "true_false_processor/workspace_pack_io.py",
        "true_false_processor/workspace_pack_service.py",
        "true_false_processor/schemas/workspace-pack-v1.schema.json",
        "true_false_processor/web/packs.js",
        "true_false_processor/web/packs.css",
        "true_false_processor/packs/core-meaning-workspace-v1.json",
        "docs/ASSESSMENT_PACKS.md",
    ):
        assert required in verifier
