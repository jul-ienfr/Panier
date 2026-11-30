"""Ajout panier Super U (Courses U) + statut panier honnête.

Deux faits mesurés le 2026-11-25 sur `courses-superu` :

- la grille `/recherche?q=` n'expose **aucun** bouton d'ajout (144 tuiles, 0
  contrôle) ; seul le PDP `/p/<slug>` porte `button.pdp-ideal-addtocart-button`
  (« Tout ajouter au panier »). Un flow `add-cart-superu` n'existe pas et le
  réclamer renvoyait « Drive non supporté pour ajout panier » ;
- `/panier` redirige vers `moncompte.magasins-u.com/wamlogininter` quand la
  session n'est pas connectée : afficher « Attendus 0 / Matchés 0 » était un
  statut faux, pas une absence de données.
"""

from __future__ import annotations

import pytest
import typer
from typer.testing import CliRunner

import panier.cli as cli
from panier.cart import CartLine, store_search_url
from panier.managed_browser import BrowserCommandResult


def test_superu_add_expression_targets_the_pdp_button() -> None:
    line = CartLine(store="superu", item="riz", product="U Riz long Basmati 1kg", quantity=1)

    expr = cli._superu_cart_add_expression(line, dry_run=True)

    assert "pdp-ideal-addtocart-button" in expr
    assert '"dryRun": true' in expr
    assert "U Riz long Basmati 1kg" in expr


def test_superu_is_handled_by_js_eval_not_by_a_recorded_flow() -> None:
    assert "superu" in cli._JS_EVAL_CART_STORES
    with pytest.raises(typer.BadParameter):
        cli.cart_flow_name_for_drive("superu")


def test_run_cart_flow_skips_flow_run_for_superu_in_dry_run(monkeypatch) -> None:
    """Le dry-run Super U passe par l'eval JS (dryRun=true), pas par un flow."""
    evals: list[str] = []

    class FakeBrowser:
        def __init__(self, **kwargs: object) -> None:
            pass

        def flow_run(self, *args: object, **kwargs: object) -> BrowserCommandResult:
            raise AssertionError("flow_run ne doit pas être appelé pour superu")

        def checkpoint(self, name: str) -> None:
            raise AssertionError("aucun checkpoint en dry-run")

        def navigate(self, url: str) -> BrowserCommandResult:
            return BrowserCommandResult(action="navigate", data={"url": url})

        def console_eval(self, expression: str, tab_id: str | None = None):
            evals.append(expression)
            return BrowserCommandResult(
                action="console",
                data={
                    "result": {"value": {"catalog_found": True, "addable": True, "inserted": False}}
                },
            )

    monkeypatch.setattr(cli, "ManagedBrowserClient", FakeBrowser)
    line = CartLine(
        store="superu",
        item="riz",
        product="U Riz",
        quantity=1,
        url="https://www.coursesu.com/p/riz/1.html",
        search_url=store_search_url("superu", "riz"),
    )

    result = cli.run_cart_flow_for_store(
        "superu", [line], profile="courses-superu", browser_command=None, dry_run=True
    )

    assert evals, "aucune évaluation navigateur"
    assert 'dryRun": true' in evals[0]
    assert result.data["dryRun"] is True
    assert result.data["inserted"] == []
    assert "Dry-run" in result.data["message"]


def test_cart_status_reports_login_required_instead_of_zero_counts(monkeypatch) -> None:
    class FakeBrowser:
        def __init__(self, **kwargs: object) -> None:
            pass

        def navigate(self, url: str) -> BrowserCommandResult:
            return BrowserCommandResult(
                action="navigate",
                data={
                    "url": "https://moncompte.magasins-u.com/wamlogininter/?goto=https%3A%2F%2Fwww.coursesu.com"
                },
            )

        def console_eval(self, expression: str, tab_id: str | None = None):
            raise AssertionError("aucune lecture DOM ne doit avoir lieu sur une page de login")

    monkeypatch.setattr(cli, "ManagedBrowserClient", FakeBrowser)

    status = cli.run_cart_status_for_store(
        "superu",
        [CartLine(store="superu", item="riz", product="U Riz", quantity=1)],
        profile="courses-superu",
        browser_command=None,
    )

    assert status["blocked_by"] == "login_required"
    assert status["counts"] == {}


def test_cart_status_text_does_not_print_fake_counts(capsys: pytest.CaptureFixture[str]) -> None:
    cli._echo_cart_status(
        "superu",
        {
            "url": "https://moncompte.magasins-u.com/wamlogininter/",
            "blocked_by": "login_required",
            "message": "session non connectée",
            "counts": {},
        },
    )
    out = capsys.readouterr()
    combined = out.out + out.err
    assert "Panier réel illisible" in combined
    assert "Matchés" not in combined


def test_cli_status_on_superu_run_never_invents_counts(tmp_path, monkeypatch) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "latest.txt").write_text("cart-x\n", encoding="utf-8")
    (runs / "cart-x.yaml").write_text(
        "id: cart-x\naction: add\ndry_run: true\ncreated_at: now\n"
        "grouped_lines:\n  superu:\n  - store: superu\n    item: riz\n    product: U Riz\n"
        "    quantity: 1\n    status: offer_collected\nresults: {}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli,
        "run_cart_status_for_store",
        lambda *a, **k: {
            "url": "https://moncompte.magasins-u.com/wamlogininter/",
            "blocked_by": "login_required",
            "message": "session non connectée",
            "counts": {},
        },
    )

    result = CliRunner().invoke(
        cli.app, ["cart", "status", "--browser", "--data-dir", str(tmp_path)]
    )

    assert result.exit_code == 0, result.output
    assert "Panier réel illisible" in result.output
