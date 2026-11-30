"""Régressions d'audit maturité drive (session morte + dépliage payload).

Deux défauts mesurés en live le 2026-11-24 :

- `_extract_items_with_retry` laissait remonter la première exception Managed
  Browser : sur Super U, la même commande alternait succès et échec
  (`/console/eval: HTTP 404: No session found`), et toute la collecte du drive
  avortait alors qu'une navigation fraîche rouvre la session.
- `run_cart_status_for_store` lisait `result.value` alors que le statut panier
  répond `{ok, success, result:{counts…}}` sans clé `value` : le CLI affichait
  « Attendus: 0 / Matchés: 0 » sur un panier non vide (statut faux, pas absence
  de données).
"""

from __future__ import annotations

from panier.cli import _unwrap_browser_payload
from panier.drive import _extract_items_with_retry
from panier.managed_browser import BrowserCommandResult, ManagedBrowserError


class _FakeResult:
    def __init__(self, data: dict) -> None:
        self.data = data


class _DeadSessionBrowser:
    """Premier `console_eval` en 404 « No session found », puis succès.

    Reproduit la forme réelle : le wrapper renvoie
    `{result: {value: {items: [...]}}}`.
    """

    def __init__(self, items: list[dict]) -> None:
        self._items = items
        self.navigations: list[str] = []
        self.evals = 0

    def navigate(self, url: str) -> _FakeResult:
        self.navigations.append(url)
        return _FakeResult({"url": url, "tab_id": "tab-1"})

    def console_eval(self, expression: str, tab_id: str | None = None) -> _FakeResult:
        self.evals += 1
        if self.evals == 1:
            raise ManagedBrowserError(
                "Managed Browser : /console/eval: HTTP 404: "
                "No session found for profile 'courses-superu'"
            )
        return _FakeResult({"result": {"value": {"items": self._items}}})


def _result(data: dict) -> BrowserCommandResult:
    return BrowserCommandResult(action="console", data=data)


def test_extract_items_recovers_from_dead_session() -> None:
    browser = _DeadSessionBrowser([{"title": "Riz", "price": 1.15}])

    items = _extract_items_with_retry(
        browser, "https://www.coursesu.com/recherche?q=riz", "stale-tab"
    )

    assert [item["title"] for item in items] == ["Riz"]
    # La reprise passe par une navigation fraîche (et donc périme l'ancien tab).
    assert browser.navigations, "aucune réouverture de session tentée"


def test_extract_items_still_returns_empty_without_crashing() -> None:
    class _Empty(_DeadSessionBrowser):
        def console_eval(self, expression: str, tab_id: str | None = None) -> _FakeResult:
            self.evals += 1
            return _FakeResult({"result": {"value": {"items": []}}})

    items = _extract_items_with_retry(_Empty([]), "https://x/y", None)

    assert items == []


def test_unwrap_prefers_result_value_for_flows() -> None:
    payload = {
        "ok": True,
        "result": {"value": {"catalog_found": [{"item": "riz"}], "inserted": []}},
    }

    assert list(_unwrap_browser_payload(payload)) == ["catalog_found", "inserted"]


def test_unwrap_returns_result_without_value_for_cart_status() -> None:
    payload = {
        "ok": True,
        "success": True,
        "result": {"store": "carrefour", "counts": {"expected": 2, "matched": 1}},
    }

    unwrapped = _unwrap_browser_payload(payload)

    assert unwrapped["counts"] == {"expected": 2, "matched": 1}


def test_unwrap_tolerates_non_dict_payload() -> None:
    assert _unwrap_browser_payload("boom") == {}
    assert _result({}).data == {}
