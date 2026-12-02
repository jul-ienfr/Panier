"""Ajout panier Leclerc : sélection de carte robuste et reprise sur challenge.

DataDome (Leclerc) est intermittent : le même parcours passe ou se fait
bloquer selon le moment. Deux garde-fous sont vérifiés ici côté client :

- une carte produit est reconnue même si la classe `.liWCRS310_Product` a
  changé (repli prix + bouton d'ajout), et une page sans carte produit le dit ;
- un challenge anti-bot déclenche **une** nouvelle navigation sur la même URL
  (le cookie de challenge se pose souvent au premier hit), sans boucle.
"""

from __future__ import annotations

import panier.cli as cli
from panier.cart import CART_ADD_EVAL_JS, CartLine
from panier.managed_browser import BrowserCommandResult


def _line() -> CartLine:
    return CartLine(
        store="leclerc",
        item="riz",
        product="Riz long grain",
        quantity=1,
        url="https://fd2-courses.leclercdrive.fr/detail.aspx?No=1",
    )


def _fake_browser(results: list[dict], calls: list[tuple[str, str]]) -> type:
    """Navigateur factice : rejoue les résultats d'eval dans l'ordre, journalise les appels."""

    class FakeBrowser:
        def __init__(self, **kwargs: object) -> None:
            pass

        def checkpoint(self, name: str) -> None:
            calls.append(("checkpoint", name))

        def navigate(self, url: str) -> BrowserCommandResult:
            calls.append(("navigate", url))
            return BrowserCommandResult(action="navigate", data={"url": url})

        def console_eval(self, expression: str, tab_id: str | None = None):
            calls.append(("console", expression))
            data = results.pop(0) if results else {"catalog_found": False}
            return BrowserCommandResult(action="console", data={"result": {"value": data}})

    return FakeBrowser


def test_leclerc_js_falls_back_beyond_the_known_card_class() -> None:
    assert ".liWCRS310_Product" in CART_ADD_EVAL_JS
    assert "collectCards" in CART_ADD_EVAL_JS
    assert "aucune carte produit reconnue" in CART_ADD_EVAL_JS


def test_challenge_triggers_exactly_one_same_url_retry(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []
    results = [
        {"blocked_by": "anti_bot_challenge", "error": "challenge"},
        {"catalog_found": True, "addable": True, "inserted": True, "button_label": "Ajouter"},
    ]
    monkeypatch.setattr(cli, "ManagedBrowserClient", _fake_browser(results, calls))
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)

    result = cli.run_cart_flow_for_store(
        "leclerc", [_line()], profile="courses", browser_command=None, dry_run=False
    )

    navigations = [url for kind, url in calls if kind == "navigate"]
    evals = [call for call in calls if call[0] == "console"]
    assert len(evals) == 2  # premier essai bloqué + une reprise
    assert set(navigations) == {_line().url}  # reprise sur la même URL, pas de dérive
    assert len(result.data["inserted"]) == 1
    assert "retried_after_challenge" not in result.data["line_results"][0]


def test_persistent_challenge_is_reported_not_looped(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []
    results = [
        {"blocked_by": "anti_bot_challenge", "error": "challenge"},
        {"blocked_by": "anti_bot_challenge", "error": "challenge"},
    ]
    monkeypatch.setattr(cli, "ManagedBrowserClient", _fake_browser(results, calls))
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)

    result = cli.run_cart_flow_for_store(
        "leclerc", [_line()], profile="courses", browser_command=None, dry_run=False
    )

    assert len([call for call in calls if call[0] == "console"]) == 2  # deux essais, pas plus
    line_result = result.data["line_results"][0]
    assert line_result["blocked_by"] == "anti_bot_challenge"
    assert line_result["retried_after_challenge"] is True
