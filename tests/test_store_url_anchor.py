"""Ancre magasin par profil : `store_urls` + pont vers l'environnement.

Sans ancre magasin, la collecte ne échoue pas : elle rend zéro prix (Auchan sans
magasin choisi = 30 cartes « outOfStock », 0 bouton « Ajouter »). Le magasin est
donc une donnée de profil, résolue avant toute recherche, avec la précédence
env réel > profil > défaut `drive.py`.
"""

from __future__ import annotations

import pytest

from panier.drive import drive_search_url, drive_store_url_for_profile
from panier.household import (
    STORE_URL_ENV_VARS,
    HouseholdProfile,
    apply_store_urls_to_environ,
)


def test_store_urls_are_normalized_and_validated() -> None:
    household = HouseholdProfile(
        name="montauroux",
        store_urls={
            "Leclerc": "https://fd7-courses.leclercdrive.fr/magasin-1-roquebrune/",
            "Super U": "https://www.coursesu.com/drive-superu-fayence",
        },
    )

    assert household.store_url_for("leclerc") == (
        "https://fd7-courses.leclercdrive.fr/magasin-1-roquebrune"
    )
    assert household.store_url_for("superu") == "https://www.coursesu.com/drive-superu-fayence"
    assert household.store_url_for("auchan") is None


def test_store_urls_reject_non_http_values() -> None:
    with pytest.raises(ValueError):
        HouseholdProfile(name="x", store_urls={"leclerc": "fd7-courses.leclercdrive.fr"})


def test_apply_store_urls_sets_env_and_reports_stores() -> None:
    household = HouseholdProfile(
        name="x", store_urls={"leclerc": "https://fd7-courses.leclercdrive.fr/magasin-1-a"}
    )
    environ: dict[str, str] = {}

    applied = apply_store_urls_to_environ(household, environ)

    assert applied == ["leclerc"]
    assert (
        environ[STORE_URL_ENV_VARS["leclerc"]] == "https://fd7-courses.leclercdrive.fr/magasin-1-a"
    )


def test_environment_wins_over_profile() -> None:
    """L'override posé par l'addon Argos garde la main sur le profil."""
    household = HouseholdProfile(
        name="x", store_urls={"leclerc": "https://profil.invalid/magasin-profil"}
    )
    environ = {STORE_URL_ENV_VARS["leclerc"]: "https://env.invalid/magasin-env"}

    applied = apply_store_urls_to_environ(household, environ)

    assert applied == []
    assert environ[STORE_URL_ENV_VARS["leclerc"]] == "https://env.invalid/magasin-env"


def test_apply_without_household_is_noop() -> None:
    environ: dict[str, str] = {}

    assert apply_store_urls_to_environ(None, environ) == []
    assert environ == {}


def test_leclerc_search_url_follows_anchored_store(monkeypatch) -> None:
    monkeypatch.setenv(
        STORE_URL_ENV_VARS["leclerc"],
        "https://fd7-courses.leclercdrive.fr/magasin-228301-228301-roquebrune-sur-argens",
    )

    url = drive_search_url("leclerc", "riz")

    assert "magasin-228301-228301-roquebrune-sur-argens" in url
    assert "recherche.aspx" in url


def test_store_context_is_resolved_for_every_anchored_store(monkeypatch) -> None:
    monkeypatch.setenv(
        STORE_URL_ENV_VARS["superu"], "https://www.coursesu.com/drive-superu-fayence"
    )
    monkeypatch.delenv(STORE_URL_ENV_VARS["auchan"], raising=False)

    assert drive_store_url_for_profile("courses-superu", "superu") == (
        "https://www.coursesu.com/drive-superu-fayence"
    )
    # Aucune ancre inventée pour une enseigne qui n'en déclare pas.
    assert drive_store_url_for_profile("courses-auchan", "auchan") is None
