"""Comptes drive par foyer : résolution du profil Managed Browser par enseigne.

Un foyer porte une identité drive (cookies + identifiants `pass`). Deux foyers
ne doivent jamais partager un profil navigateur : sinon changer de profil ne
change pas de session, et deux collectes parallèles se marchent dessus.
"""

from __future__ import annotations

import yaml
from typer.testing import CliRunner

from panier.cli import app
from panier.household import (
    HouseholdProfile,
    legacy_drive_profile,
    resolve_drive_profile,
)


def test_drive_accounts_are_normalized_per_store() -> None:
    household = HouseholdProfile(
        name="cricri",
        drive_accounts={"Leclerc": "courses-leclerc-cricri", "Super U": "courses-superu-cricri"},
    )

    assert household.drive_profile_for("leclerc") == "courses-leclerc-cricri"
    assert household.drive_profile_for("superu") == "courses-superu-cricri"
    assert household.drive_profile_for("auchan") is None


def test_drive_accounts_drop_empty_entries() -> None:
    household = HouseholdProfile(name="x", drive_accounts={"leclerc": "  ", "auchan": "mb-a"})

    assert household.drive_accounts == {"auchan": "mb-a"}


def test_resolve_prefers_declared_account_over_legacy_default() -> None:
    household = HouseholdProfile(name="x", drive_accounts={"leclerc": "courses-leclerc-x"})

    # `courses` est le défaut du CLI, pas un choix : le compte du foyer prime.
    assert resolve_drive_profile(household, "leclerc", "courses") == "courses-leclerc-x"
    assert resolve_drive_profile(household, "leclerc", None) == "courses-leclerc-x"


def test_resolve_keeps_explicit_profile_and_falls_back_to_legacy() -> None:
    household = HouseholdProfile(name="x", drive_accounts={"leclerc": "courses-leclerc-x"})

    assert resolve_drive_profile(household, "leclerc", "mon-profil") == "mon-profil"
    assert resolve_drive_profile(household, "auchan", None) == legacy_drive_profile("auchan")
    assert resolve_drive_profile(None, "leclerc") == "courses"


def test_geo_radius_is_bounded() -> None:
    assert HouseholdProfile(name="x", geo_radius_km=12).geo_radius_km == 12.0
    for bad in (0, -3, 101):
        try:
            HouseholdProfile(name="x", geo_radius_km=bad)
        except ValueError:
            continue
        raise AssertionError(f"rayon {bad} aurait dû être refusé")


def test_profile_accounts_lists_declared_account_and_missing_credentials(tmp_path) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "cricri.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "cricri",
                "geo_zone": "83440",
                "geo_radius_km": 15,
                "stores": {"leclerc": True},
                "drive_accounts": {"leclerc": "courses-leclerc-cricri"},
            }
        ),
        encoding="utf-8",
    )
    (profiles / "active.txt").write_text("cricri", encoding="utf-8")

    result = CliRunner().invoke(app, ["profile", "accounts", "--data-dir", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "courses-leclerc-cricri" in result.output
    assert "identifiants absents" in result.output
    assert "profil MB" in result.output
