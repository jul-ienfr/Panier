"""Le diagnostic drive ne doit pas confondre page publique et session connectée.

Mesure live du 2026-12-15 : sans session, `detail-panier.aspx` (Leclerc) répond
avec « Me connecter », Carrefour affiche « Connectez-vous… Me connecter » et
Courses U « Se connecter ». Le statut renvoyait pourtant `ok: true`, donc
l'adaptateur du service Panier concluait « connecté ».
"""

from __future__ import annotations

from types import SimpleNamespace

from typer.testing import CliRunner

import panier.cli as cli
from panier.cart import CART_STATUS_EVAL_JS, CartLine
from panier.cli import app

RUNNER = CliRunner()


class _EvalResult:
    def __init__(self, data: dict) -> None:
        self.data = data


def _line(store: str) -> list[CartLine]:
    return [CartLine(store=store, item="riz", product="riz", quantity=1)]


def test_generic_status_js_detects_logged_out_page() -> None:
    for fragment in (
        "loginCta",
        "loggedInHint",
        "login_required",
        "me connecter",
        "se connecter",
        "bonjour",
        "connect",
    ):
        assert fragment in CART_STATUS_EVAL_JS, fragment
    assert "ok: !blockedBy" in CART_STATUS_EVAL_JS
    # Le libellé du compte peut vivre sur un contrôle sans être dans innerText.
    assert "controlsText" in CART_STATUS_EVAL_JS


def test_carrefour_open_js_refuses_logged_out_page() -> None:
    assert "login_required" in cli.CARREFOUR_OPEN_CART_JS
    assert "deconnect" in cli.CARREFOUR_OPEN_CART_JS
    assert "creer (mon|un) compte" in cli.CARREFOUR_OPEN_CART_JS


def test_superu_labels_js_reports_login_state() -> None:
    assert "login_required" in cli.SUPERU_CART_LABELS_JS
    assert "deconnect" in cli.SUPERU_CART_LABELS_JS
    assert "Retirer une quantité de" in cli.SUPERU_CART_LABELS_JS
    assert "controlsText" in cli.SUPERU_CART_LABELS_JS
    # Hydratation JS : on attend le header avant de conclure.
    assert "await sleep" in cli.SUPERU_CART_LABELS_JS


def test_intermarche_open_js_refuses_logged_out_page() -> None:
    assert "login_required" in cli.INTERMARCHE_OPEN_CART_JS
    assert "inscrire" in cli.INTERMARCHE_OPEN_CART_JS
    assert "deconnect" in cli.INTERMARCHE_OPEN_CART_JS
    assert "findBtn" in cli.INTERMARCHE_OPEN_CART_JS


def test_intermarche_status_reports_login_required_not_empty_cart() -> None:
    class FakeBrowser:
        def navigate(self, url: str) -> _EvalResult:
            return _EvalResult({"url": "https://www.intermarche.com/accueil"})

        def console_eval(self, expression: str, tab_id: str | None = None) -> _EvalResult:
            assert expression == cli.INTERMARCHE_OPEN_CART_JS
            return _EvalResult(
                {
                    "result": {
                        "value": {
                            "open": False,
                            "login_required": True,
                            "error": (
                                "session non connectée : le panier réel n'est pas lisible "
                                "(Intermarché)"
                            ),
                        }
                    }
                }
            )

    status = cli._intermarche_cart_status(FakeBrowser(), "intermarche", _line("intermarche"))  # type: ignore[arg-type]

    assert status["ok"] is False
    assert status["blocked_by"] == "login_required"
    assert status["counts"] == {}
    assert status["actual_lines"] == []


def test_carrefour_status_reports_login_required_not_empty_cart(monkeypatch) -> None:
    class FakeBrowser:
        def __init__(self, **kwargs: object) -> None:
            self.profile = kwargs.get("profile")
            self.site = kwargs.get("site")

        def navigate(self, url: str) -> _EvalResult:
            return _EvalResult({"url": "https://www.carrefour.fr/magasin/market-callian/drive"})

        def console_eval(self, expression: str, tab_id: str | None = None) -> _EvalResult:
            assert expression == cli.CARREFOUR_OPEN_CART_JS
            return _EvalResult(
                {
                    "result": {
                        "open": False,
                        "login_required": True,
                        "error": (
                            "session non connectée : le panier réel n'est pas lisible (Carrefour)"
                        ),
                    }
                }
            )

    monkeypatch.setattr(cli, "ManagedBrowserClient", FakeBrowser)

    status = cli.run_cart_status_for_store(
        "carrefour", _line("carrefour"), profile="courses", browser_command=None
    )

    assert status["ok"] is False
    assert status["blocked_by"] == "login_required"
    assert status["counts"] == {}
    assert status["actual_lines"] == []


def test_superu_status_reports_login_required_not_empty_cart(monkeypatch) -> None:
    class FakeBrowser:
        def __init__(self, **kwargs: object) -> None:
            self.profile = kwargs.get("profile")
            self.site = kwargs.get("site")

        def navigate(self, url: str) -> _EvalResult:
            return _EvalResult({"url": "https://www.coursesu.com/panier"})

        def console_eval(self, expression: str, tab_id: str | None = None) -> _EvalResult:
            assert expression == cli.SUPERU_CART_LABELS_JS
            return _EvalResult(
                {
                    "result": {
                        "url": "https://www.coursesu.com/panier",
                        "login_required": True,
                        "labels": [],
                    }
                }
            )

    monkeypatch.setattr(cli, "ManagedBrowserClient", FakeBrowser)

    status = cli.run_cart_status_for_store(
        "superu", _line("superu"), profile="courses", browser_command=None
    )

    assert status["ok"] is False
    assert status["blocked_by"] == "login_required"
    assert status["counts"] == {}


def test_superu_status_still_reads_labels_when_logged_in(monkeypatch) -> None:
    class FakeBrowser:
        def __init__(self, **kwargs: object) -> None:
            pass

        def navigate(self, url: str) -> _EvalResult:
            return _EvalResult({"url": "https://www.coursesu.com/panier"})

        def console_eval(self, expression: str, tab_id: str | None = None) -> _EvalResult:
            return _EvalResult(
                {
                    "result": {
                        "url": "https://www.coursesu.com/panier",
                        "login_required": False,
                        "labels": ["U Riz long grain 1 kg"],
                    }
                }
            )

    monkeypatch.setattr(cli, "ManagedBrowserClient", FakeBrowser)

    status = cli.run_cart_status_for_store(
        "superu", _line("superu"), profile="courses", browser_command=None
    )

    assert status["ok"] is True
    assert status["blocked_by"] is None
    assert status["counts"]["actual_candidates"] == 1
    assert status["counts"]["matched"] == 1


def test_doctor_leclerc_logged_out_does_not_blame_anti_bot(monkeypatch) -> None:
    class DummyBrowser:
        def __init__(self, **kwargs: object) -> None:
            pass

        def navigate(self, url: str) -> SimpleNamespace:
            return SimpleNamespace(data={"url": url})

    monkeypatch.setattr(cli, "ManagedBrowserClient", DummyBrowser)
    monkeypatch.setattr(
        cli,
        "run_cart_status_for_store",
        lambda *a, **k: {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": "leclerc",
            "url": "https://fd7-courses.leclercdrive.fr/magasin-228301-228301-roquebrune-sur-argens/detail-panier.aspx",
            "blocked_by": "login_required",
            "message": "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        },
    )

    result = RUNNER.invoke(app, ["doctor", "drive", "leclerc"])

    assert result.exit_code == 0, result.output
    assert "Panier réel illisible" in result.output
    assert "login_required" in result.output
    assert "anti-bot" not in result.output


def test_doctor_leclerc_anti_bot_still_reported(monkeypatch) -> None:
    class DummyBrowser:
        def __init__(self, **kwargs: object) -> None:
            pass

        def navigate(self, url: str) -> SimpleNamespace:
            return SimpleNamespace(data={"url": url})

    monkeypatch.setattr(cli, "ManagedBrowserClient", DummyBrowser)
    monkeypatch.setattr(
        cli,
        "run_cart_status_for_store",
        lambda *a, **k: {
            "ok": False,
            "blocked_by": "anti_bot_challenge",
            "message": "challenge anti-bot",
            "counts": {},
        },
    )

    result = RUNNER.invoke(app, ["doctor", "drive", "leclerc"])

    assert result.exit_code == 0, result.output
    assert "anti-bot" in result.output
