from __future__ import annotations

import panier.cli as cli
from panier.cart import CartLine


class _FakeResult:
    def __init__(self, data: dict) -> None:
        self.data = data


class _FakeBrowser:
    def __init__(self, *, drawer_open: bool = True, remove_ok: bool = True) -> None:
        self.drawer_open = drawer_open
        self.remove_ok = remove_ok
        self.calls: list[str] = []

    def navigate(self, url: str) -> _FakeResult:
        return _FakeResult({"url": url})

    def console_eval(self, expression: str) -> _FakeResult:
        self.calls.append(expression)
        if "findBtn" in expression:
            payload: dict = (
                {"open": True, "already": False}
                if self.drawer_open
                else {"open": False, "error": "drawer panier non ouvert"}
            )
            return _FakeResult({"result": {"value": payload}})
        if "cart_lines_before" in expression:
            return _FakeResult(
                {
                    "result": {
                        "value": {
                            "catalog_found": True,
                            "removable": True,
                            "removed": self.remove_ok,
                            "cart_lines_before": 1,
                            "cart_lines_after": 0 if self.remove_ok else 1,
                            "button_label": "Supprimer",
                        }
                    }
                }
            )
        return _FakeResult(
            {
                "result": {
                    "value": {
                        "ok": True,
                        "mode": "read_only_cart_status",
                        "store": "intermarche",
                        "url": "https://www.intermarche.com/accueil",
                        "blocked_by": None,
                        "counts": {
                            "expected": 1,
                            "actual_candidates": 1,
                            "matched": 1,
                            "unmatched_expected": 0,
                        },
                        "actual_lines": [{"text": "Riz long 1,38 € 1 Exemplaires dans le panier"}],
                        "expected_matches": [],
                    }
                }
            }
        )


def test_intermarche_uses_js_eval_cart_path() -> None:
    assert "intermarche" in cli._JS_EVAL_CART_STORES


def test_intermarche_add_expression_carries_dry_run() -> None:
    line = CartLine(store="intermarche", item="riz", product="riz long grain")
    dry = cli._intermarche_cart_add_expression(line, dry_run=True)
    live = cli._intermarche_cart_add_expression(line, dry_run=False)
    assert "Ajouter au panier" in dry
    assert '"dryRun": true' in dry
    assert '"dryRun": false' in live


def test_intermarche_cart_status_opens_drawer_then_reads() -> None:
    browser = _FakeBrowser(drawer_open=True)
    line = CartLine(store="intermarche", item="riz", product="riz long grain")

    status = cli._intermarche_cart_status(browser, "intermarche", [line])  # type: ignore[arg-type]

    assert status["ok"] is True
    assert status["counts"]["matched"] == 1
    # Le drawer doit être ouvert AVANT la lecture du statut.
    assert "findBtn" in browser.calls[0]
    assert "mini-cart-id" in browser.calls[1]


def test_intermarche_cart_status_reports_closed_drawer() -> None:
    browser = _FakeBrowser(drawer_open=False)
    status = cli._intermarche_cart_status(browser, "intermarche", [])  # type: ignore[arg-type]

    assert status["ok"] is False
    assert status["blocked_by"] == "cart_unavailable"
    assert status["counts"]["actual_candidates"] == 0


def test_intermarche_cart_remove_dry_run_does_not_click(monkeypatch) -> None:
    line = CartLine(store="intermarche", item="riz", product="riz long grain")
    fake = _FakeBrowser(remove_ok=False)
    monkeypatch.setattr(cli, "ManagedBrowserClient", lambda **kwargs: fake)

    result = cli.run_cart_remove_flow_for_store(
        "intermarche", [line], profile="courses", browser_command=None, dry_run=True
    )

    value = result.data
    assert value["dryRun"] is True
    assert len(value["removable"]) == 1
    assert value["removed"] == []


def test_intermarche_cart_remove_live_reports_removed(monkeypatch) -> None:
    line = CartLine(store="intermarche", item="riz", product="riz long grain")
    fake = _FakeBrowser(remove_ok=True)
    monkeypatch.setattr(cli, "ManagedBrowserClient", lambda **kwargs: fake)

    result = cli.run_cart_remove_flow_for_store(
        "intermarche", [line], profile="courses", browser_command=None, dry_run=False
    )

    value = result.data
    assert value["dryRun"] is False
    assert len(value["removed"]) == 1
