"""`profile show --format json` expose `household.preferences_configured`.

Le marqueur distingue deux etats que `household.preferences` confondait :
- `true`  : le foyer a un bloc `preferences` explicite (meme vide = tout decoche) ;
- `false` : jamais configure, le CLI a matérialisé le defaut `FoodProfile()`.
Foyer absent / aucun foyer actif : `household: null`, pas de marqueur a inventer.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from panier.cli import app

RUNNER = CliRunner()


def _show(data_dir: Path, *extra: str) -> dict:
    result = RUNNER.invoke(
        app, ["profile", "show", "--data-dir", str(data_dir), "--format", "json", *extra]
    )
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def _create(data_dir: Path, name: str = "foyer", *extra: str) -> None:
    result = RUNNER.invoke(
        app,
        ["profile", "create", name, "--data-dir", str(data_dir), "--format", "json", *extra],
    )
    assert result.exit_code == 0, result.output


def _empty_prefs(profile: dict) -> bool:
    return all(not value for value in profile.values())


def test_configure_empty_reports_true(tmp_path: Path) -> None:
    _create(tmp_path)
    RUNNER.invoke(app, ["profile", "use", "foyer", "--data-dir", str(tmp_path)])
    add = RUNNER.invoke(app, ["profile", "allergy", "add", "arachide", "--data-dir", str(tmp_path)])
    assert add.exit_code == 0, add.output
    remove = RUNNER.invoke(
        app, ["profile", "allergy", "remove", "arachide", "--data-dir", str(tmp_path)]
    )
    assert remove.exit_code == 0, remove.output

    payload = _show(tmp_path)
    assert _empty_prefs(payload["household"]["preferences"])
    assert payload["household"]["preferences_configured"] is True


def test_configure_non_empty_reports_true(tmp_path: Path) -> None:
    _create(tmp_path)
    RUNNER.invoke(app, ["profile", "use", "foyer", "--data-dir", str(tmp_path)])
    add = RUNNER.invoke(app, ["profile", "allergy", "add", "arachide", "--data-dir", str(tmp_path)])
    assert add.exit_code == 0, add.output

    payload = _show(tmp_path)
    assert "arachide" in payload["household"]["preferences"]["allergies"]
    assert payload["household"]["preferences_configured"] is True


def test_never_configured_reports_false(tmp_path: Path) -> None:
    _create(tmp_path)
    RUNNER.invoke(app, ["profile", "use", "foyer", "--data-dir", str(tmp_path)])

    payload = _show(tmp_path)
    assert payload["household"]["name"] == "foyer"
    assert _empty_prefs(payload["household"]["preferences"])
    assert payload["household"]["preferences_configured"] is False


def test_absent_household_is_null_without_marker(tmp_path: Path) -> None:
    payload = _show(tmp_path)
    assert payload["household"] is None
    assert "preferences_configured" not in payload
    named = RUNNER.invoke(
        app,
        [
            "profile",
            "show",
            "--household",
            "inconnu",
            "--data-dir",
            str(tmp_path),
            "--format",
            "json",
        ],
    )
    assert named.exit_code != 0


def test_legacy_file_without_marker_infers_from_preferences_block(tmp_path: Path) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "avec.yaml").write_text(
        yaml.safe_dump({"name": "avec", "preferences": {"likes": ["riz"]}}), encoding="utf-8"
    )
    (profiles / "sans.yaml").write_text(yaml.safe_dump({"name": "sans"}), encoding="utf-8")

    avec = _show(tmp_path, "--household", "avec")
    sans = _show(tmp_path, "--household", "sans")
    assert avec["household"]["preferences_configured"] is True
    assert sans["household"]["preferences_configured"] is False


def test_from_base_marks_configured(tmp_path: Path) -> None:
    (tmp_path / "profile.yaml").write_text(
        yaml.safe_dump({"allergies": ["lait"]}), encoding="utf-8"
    )
    _create(tmp_path, "foyer", "--from-base")
    RUNNER.invoke(app, ["profile", "use", "foyer", "--data-dir", str(tmp_path)])

    payload = _show(tmp_path)
    assert payload["household"]["preferences_configured"] is True
    assert "lait" in payload["household"]["preferences"]["allergies"]
