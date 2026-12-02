"""Créneaux drive (pilote Carrefour) : lecture par défaut, réservation sur --confirm.

Le module parle au daemon Managed Browser. Ces tests remplacent le client par un
faux pour verrouiller le contrat (URL, profil, JS évalué, payload renvoyé) sans
réseau ni navigateur : une régression de sélecteur ne peut pas être attrapée ici,
mais une régression de câblage, si.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import panier.slots as slots
from panier.cli import app
from panier.household import HouseholdProfile, save_household, set_active_household
from panier.slots import SLOT_STORES, slot_store_info, slot_store_names

RUNNER = CliRunner()

DEFAULT_SLOTS = ["09:30 - 10:00", "10:00 - 10:30"]


class FakeClient:
    """Client Managed Browser minimal : enregistre les appels, rend un résultat fixé."""

    instances: list[FakeClient] = []
    next_result: object = {"ok": True, "days": [], "slots": DEFAULT_SLOTS}

    def __init__(self, base_url: str, **kwargs: object) -> None:
        self.base_url = base_url
        self.kwargs = kwargs
        self.opened: list[dict[str, object]] = []
        self.evals: list[tuple[str, str, str]] = []
        FakeClient.instances.append(self)

    def open(self, **kwargs: object) -> dict[str, object]:
        self.opened.append(dict(kwargs))
        return {"ok": True}

    def console_eval(self, profile: str, site: str, js: str) -> dict[str, object]:
        self.evals.append((profile, site, js))
        return {"result": type(self).next_result}


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> type[FakeClient]:
    FakeClient.instances.clear()
    FakeClient.next_result = {"ok": True, "days": [], "slots": DEFAULT_SLOTS}
    monkeypatch.setattr(slots, "ManagedBrowserClient", FakeClient)
    return FakeClient


def _js(client: FakeClient) -> str:
    return client.evals[-1][2]


def test_dry_run_reads_slots_without_booking(browser: type[FakeClient]) -> None:
    result = slots.list_or_book_slots(
        url="https://www.carrefour.fr/magasin/x/drive", profile="courses-carrefour"
    )

    client = browser.instances[-1]
    assert client.base_url == "http://127.0.0.1:9377"
    assert client.kwargs["timeout_seconds"] == 180
    assert client.opened == [
        {
            "profile": "courses-carrefour",
            "site": "carrefour",
            "url": "https://www.carrefour.fr/magasin/x/drive",
        }
    ]
    profile, site, js = client.evals[-1]
    assert (profile, site) == ("courses-carrefour", "carrefour")
    assert "async () =>" in js
    assert "const dryRun = true;" in js
    assert "const date = null;" in js
    assert "const time = null;" in js
    assert result == {"ok": True, "days": [], "slots": DEFAULT_SLOTS}


def test_booking_inlines_confirmed_date_and_time(browser: type[FakeClient]) -> None:
    booked = {"ok": True, "booked": True, "date": "Mar 1 Déc", "time": "09:30 - 10:00"}
    browser.next_result = booked

    result = slots.list_or_book_slots(
        url="https://www.carrefour.fr/drive",
        profile="courses-carrefour",
        date="Mar 1 Déc",
        time="09:30 - 10:00",
        dry_run=False,
    )

    js = _js(browser.instances[-1])
    assert "const dryRun = false;" in js
    assert f"const date = {json.dumps('Mar 1 Déc')};" in js
    assert f"const time = {json.dumps('09:30 - 10:00')};" in js
    assert result["booked"] is True


def test_unexpected_console_payload_is_reported(browser: type[FakeClient]) -> None:
    browser.next_result = "pas un dict"

    result = slots.list_or_book_slots(url="https://www.carrefour.fr/drive", profile="p")

    assert result == {"ok": False, "error": "réponse inattendue"}


@pytest.fixture
def slot_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    seen: list[dict[str, object]] = []

    def fake(**kwargs: object) -> dict[str, object]:
        seen.append(kwargs)
        return {"ok": True, "days": [], "slots": DEFAULT_SLOTS}

    monkeypatch.setattr(slots, "list_or_book_slots", fake)
    return seen


def _run(args: list[str]) -> object:
    return RUNNER.invoke(app, ["drive", "slots", *args])


def test_cli_defaults_to_read_only_listing(tmp_path: Path, slot_calls: list[dict]) -> None:
    result = _run(["--data-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert slot_calls[0]["dry_run"] is True
    assert slot_calls[0]["date"] is None
    assert slot_calls[0]["time"] is None
    assert slot_calls[0]["url"] == "https://www.carrefour.fr/magasin/market-callian/drive"
    assert slot_calls[0]["profile"] == "courses-carrefour"
    assert "Créneaux carrefour — 2 disponible(s)" in result.output
    assert "09:30 - 10:00" in result.output
    assert "Lecture seule" in result.output


def test_cli_uses_household_store_url_and_drive_account(
    tmp_path: Path, slot_calls: list[dict]
) -> None:
    save_household(
        tmp_path,
        HouseholdProfile(
            name="cricri",
            store_urls={"carrefour": "https://www.carrefour.fr/magasin/autre/drive"},
            drive_accounts={"carrefour": "courses-carrefour-cricri"},
        ),
    )
    set_active_household(tmp_path, "cricri")

    result = _run(["--data-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert slot_calls[0]["url"] == "https://www.carrefour.fr/magasin/autre/drive"
    assert slot_calls[0]["profile"] == "courses-carrefour-cricri"


def test_cli_confirm_needs_date_and_time(tmp_path: Path, slot_calls: list[dict]) -> None:
    result = _run(["--data-dir", str(tmp_path), "--confirm"])

    assert result.exit_code == 0
    assert slot_calls[0]["dry_run"] is True


def test_cli_confirm_with_date_and_time_books(
    tmp_path: Path, slot_calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    def booking(**kwargs: object) -> dict[str, object]:
        slot_calls.append(kwargs)
        return {"ok": True, "booked": True}

    monkeypatch.setattr(slots, "list_or_book_slots", booking)

    result = _run(
        [
            "--data-dir",
            str(tmp_path),
            "--date",
            "Mar 1 Déc",
            "--time",
            "09:30 - 10:00",
            "--confirm",
        ]
    )

    assert result.exit_code == 0
    assert slot_calls[0]["dry_run"] is False
    assert slot_calls[0]["date"] == "Mar 1 Déc"
    assert slot_calls[0]["time"] == "09:30 - 10:00"
    assert "Créneau réservé: Mar 1 Déc 09:30 - 10:00" in result.output


def test_cli_reports_unconfirmed_booking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        slots, "list_or_book_slots", lambda **kwargs: {"ok": True, "booked": False}
    )

    result = _run(
        ["--data-dir", str(tmp_path), "--date", "Mar 1 Déc", "--time", "09:30", "--confirm"]
    )

    assert result.exit_code == 0
    assert "Réservation non confirmée" in result.output


def test_cli_rejects_unknown_store(tmp_path: Path) -> None:
    result = _run(["--store", "lidl", "--data-dir", str(tmp_path)])

    assert result.exit_code != 0
    assert "enseigne sans lecture de créneaux" in result.output
    assert "carrefour" in result.output


def test_cli_lists_leclerc_with_generic_reader(
    tmp_path: Path, slot_calls: list[dict]
) -> None:
    save_household(
        tmp_path,
        HouseholdProfile(
            name="montauroux",
            store_urls={"leclerc": "https://fd2-courses.leclercdrive.fr/magasin-1-x"},
            drive_accounts={"leclerc": "courses"},
        ),
    )
    set_active_household(tmp_path, "montauroux")

    result = _run(["--store", "leclerc", "--data-dir", str(tmp_path)])

    assert result.exit_code == 0
    # Leclerc partage le profil historique « courses » (pas courses-leclerc).
    assert slot_calls[0]["profile"] == "courses"
    assert slot_calls[0]["url"] == "https://fd2-courses.leclercdrive.fr/magasin-1-x"
    assert "Lecteur générique (non validé en live)" in result.output


def test_generic_reader_is_used_for_non_carrefour_stores(browser: type[FakeClient]) -> None:
    slots.list_or_book_slots(
        store="superu", url="https://www.coursesu.com/drive-superu-x", profile="courses-superu"
    )

    client = browser.instances[-1]
    assert client.opened[0]["site"] == "superu"
    profile, site, js = client.evals[-1]
    assert (profile, site) == ("courses-superu", "superu")
    assert "panier-generic-slots" in js


def test_generic_reader_distinguishes_failure_causes() -> None:
    js = slots.GENERIC_SLOTS_JS
    # Une URL magasin invalide, une session non connectée et une page sans
    # sélecteur ne doivent pas produire le même constat.
    assert "page magasin introuvable" in js
    assert "session non connectée" in js
    assert "login_required" in js
    assert "n'a pas pu [eê]tre trouv" in js


def test_cli_surfaces_note_when_reader_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        slots,
        "list_or_book_slots",
        lambda **kwargs: {
            "ok": False,
            "note": "page magasin introuvable : l'URL du drive est invalide",
        },
    )

    result = _run(["--store", "leclerc", "--data-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "page magasin introuvable" in result.output


def test_generic_reader_rejects_nav_labels_and_flags_challenges() -> None:
    js = slots.GENERIC_SLOTS_JS
    # « Jeu Courses U » ne doit plus passer pour un jour : mot de jour suivi
    # d'une date (ou seul), sinon rejet.
    assert "dayWordRe" in js
    assert "isDay" in js
    # Une page d'interstitiel est signalée, pas rendue comme « 0 créneau ».
    assert "anti_bot_challenge" in js
    assert "just a moment" in js


def test_slot_store_registry_covers_the_five_drives() -> None:
    assert slot_store_names() == ["auchan", "carrefour", "intermarche", "leclerc", "superu"]
    assert slot_store_info("carrefour").validated_live is True
    assert all(
        not config.validated_live for name, config in SLOT_STORES.items() if name != "carrefour"
    )
    assert slot_store_info("super u").site == "superu"
    with pytest.raises(ValueError):
        slot_store_info("lidl")


def test_cli_failure_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        slots,
        "list_or_book_slots",
        lambda **kwargs: {"ok": False, "error": "bouton introuvable"},
    )

    result = _run(["--data-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "Échec: bouton introuvable" in result.output


def test_cli_json_output_is_machine_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"ok": True, "days": ["Mar 1 Déc"], "slots": DEFAULT_SLOTS}
    monkeypatch.setattr(slots, "list_or_book_slots", lambda **kwargs: payload)

    result = _run(["--data-dir", str(tmp_path), "--format", "json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == payload
