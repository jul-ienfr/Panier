from __future__ import annotations

from types import SimpleNamespace

import typer
from typer.testing import CliRunner

import panier.cli as cli
import panier.drive as drive_module
from panier.cli import app

RUNNER = CliRunner()


class _DummyBrowser:
    def __init__(self, **kwargs: object) -> None:
        self.profile = kwargs.get("profile", "courses")
        self.site = kwargs.get("site", "leclerc")

    def navigate(self, url: str) -> SimpleNamespace:
        return SimpleNamespace(data={"url": url})


def test_doctor_drive_probes_collection_when_cart_unsupported(monkeypatch) -> None:
    """Intermarché n'a pas de page panier lisible : le doctor doit tester la collecte."""

    def unsupported(*args: object, **kwargs: object) -> dict:
        raise typer.BadParameter("Drive non supporté pour lecture panier : intermarche")

    monkeypatch.setattr(cli, "ManagedBrowserClient", _DummyBrowser)
    monkeypatch.setattr(cli, "run_cart_status_for_store", unsupported)
    monkeypatch.setattr(
        drive_module,
        "_extract_items_with_retry",
        lambda *a, **k: [{"title": "Riz long"}, {"title": "Riz basmati"}, {"title": "Riz long"}],
    )

    result = RUNNER.invoke(app, ["doctor", "drive", "intermarche"])

    assert result.exit_code == 0, result.output
    assert "Collecte intermarche: 3 produit(s) extraits" in result.output
    # Échantillon dédupliqué : « Riz long » n'apparaît qu'une fois.
    assert result.output.count("Riz long") == 1


def test_doctor_drive_reports_empty_collection(monkeypatch) -> None:
    def unsupported(*args: object, **kwargs: object) -> dict:
        raise typer.BadParameter("Drive non supporté pour lecture panier : intermarche")

    monkeypatch.setattr(cli, "ManagedBrowserClient", _DummyBrowser)
    monkeypatch.setattr(cli, "run_cart_status_for_store", unsupported)
    monkeypatch.setattr(drive_module, "_extract_items_with_retry", lambda *a, **k: [])

    result = RUNNER.invoke(app, ["doctor", "drive", "intermarche"])

    assert result.exit_code == 0, result.output
    assert "aucun produit extrait" in result.output
