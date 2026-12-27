"""Guards for the public CLI and documentation boundary."""

from __future__ import annotations

from pathlib import Path
from struct import unpack

from click.testing import CliRunner

from unjiggle.cli import json as json_group
from unjiggle.cli import main


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_public_cli_excludes_private_challenge_mechanic():
    assert "challenge" not in main.commands
    assert "challenge-status" not in json_group.commands
    assert "challenge-take" not in json_group.commands
    assert "challenge-giveup" not in json_group.commands


def test_public_json_api_exposes_batch_preset_previews():
    assert "presets" in json_group.commands


def test_public_inventory_is_documented_as_read_only_and_provisional():
    assert "inventory" in json_group.commands
    readme = (REPO_ROOT / "README.md").read_text()
    architecture = (REPO_ROOT / "ARCHITECTURE.md").read_text()
    assert "`unjiggle json inventory`" in readme
    assert "candidate for App Library" in readme
    assert "read-only installed-app identity lookup" in architecture


def test_public_icon_is_documented_as_read_only_without_placement_guarantee():
    assert "icon" in json_group.commands
    readme = (REPO_ROOT / "README.md").read_text()
    architecture = (REPO_ROOT / "ARCHITECTURE.md").read_text()
    assert "`unjiggle json icon --bundle-id" in readme
    assert "does not prove" in readme
    assert "`json icon`" in architecture


def test_library_insertion_projection_is_documented_as_non_writable():
    assert "check-library-insertion" in json_group.commands
    readme = (REPO_ROOT / "README.md").read_text()
    architecture = (REPO_ROOT / "ARCHITECTURE.md").read_text()
    assert "`unjiggle json check-library-insertion`" in readme
    assert "writable: false" in readme
    assert "`json check-library-insertion`" in architecture


def test_mixed_operations_projection_is_documented_as_read_only():
    assert "check-mixed-operations" in json_group.commands
    readme = (REPO_ROOT / "README.md").read_text()
    architecture = (REPO_ROOT / "ARCHITECTURE.md").read_text()
    assert "`unjiggle json check-mixed-operations`" in readme
    assert "`json check-mixed-operations`" in architecture
    assert "writable: false" in readme


def test_first_run_help_uses_public_boundary_language():
    result = CliRunner().invoke(main, [])

    assert result.exit_code == 0
    assert "Shareable diagnostics:" in result.output
    assert "viral features" not in result.output.lower()
    assert "challenge" not in result.output.lower()


def test_write_test_is_explicit_and_never_promised_harmless():
    result = CliRunner().invoke(main, ["safety-test", "--help"])

    assert result.exit_code == 0
    assert "--write-roundtrip" in result.output
    assert "Requires confirmation" in result.output
    assert "without writing to the phone by default" in result.output
    assert "changes nothing" not in CliRunner().invoke(main, []).output


def test_readme_does_not_advertise_private_mechanics():
    readme = (REPO_ROOT / "README.md").read_text()

    assert "One-Page Challenge" not in readme
    assert "unjiggle challenge take" not in readme
    assert "unjiggle challenge status" not in readme
    assert "unjiggle challenge giveup" not in readme


def test_private_challenge_module_is_not_in_public_repo():
    assert not (REPO_ROOT / "src" / "unjiggle" / "challenge.py").exists()


def test_quickstart_keeps_demo_before_phone_and_json_reference():
    readme = (REPO_ROOT / "README.md").read_text()

    assert readme.index("unjiggle demo") < readme.index("unjiggle scan")
    assert readme.index("unjiggle scan") < readme.index("## Commands and API")
    assert "`unjiggle.cli.JSON_CONTRACT`" in readme
    assert "https://unjiggle.com/?source=github-readme" in readme
    assert "docs/AI-ASSISTANTS.md" in readme


def test_readme_links_quiz_and_mac_app_before_cli_install():
    readme = (REPO_ROOT / "README.md").read_text()
    quiz = "https://unjiggle.com/quiz?source=github-readme"

    assert quiz in readme
    assert "does not scan your phone" in readme
    assert readme.index(quiz) < readme.index("pip install unjiggle")
    assert readme.index("https://unjiggle.com/?source=github-readme") < readme.index("pip install unjiggle")


def test_assistant_guide_distinguishes_scan_and_write_consent():
    guide = (REPO_ROOT / "docs" / "AI-ASSISTANTS.md").read_text()

    assert guide.index("unjiggle demo") < guide.index("unjiggle scan")
    assert "https://unjiggle.com/?source=github-agent-guide" in guide
    for requirement in (
        "Claude, Codex, or Cursor",
        "hosted assistant",
        "`unjiggle go`",
        "`unjiggle safety-test`",
        "`snapshot_id`",
        "backup",
        "**stop**",
        "Do not auto-retry",
    ):
        assert requirement in guide


def test_social_preview_has_source_and_correct_png_dimensions():
    asset = REPO_ROOT / "assets" / "social-preview"
    assert 'width="1280" height="640"' in asset.with_suffix(".svg").read_text()
    png_header = asset.with_suffix(".png").read_bytes()[:24]
    assert png_header[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    assert unpack(">II", png_header[16:24]) == (1280, 640)
    assert (REPO_ROOT / "assets" / "render-social-preview.py").is_file()
