"""Auchan : sélectionner le drive (« Choisir ce Drive ») avant de chercher les prix.

Mesuré le 2026-12-17 sur auchan-drive-grasse s-537 : visiter la page du drive ne
suffit pas. Sans clic, la recherche rend 30 cartes sur 30 en `outOfStock`
(« Afficher le prix »), aucun prix exploitable. Après le clic, les cartes
portent `meta[itemprop=price]` et un prix au kilo : 1,37 € les 500 g de riz
basmati (2,74 € / kg).
"""

from __future__ import annotations

import json
import subprocess

from panier import drive as drive_module
from panier.drive import (
    _AUCHAN_SELECT_STORE_JS,
    _PRODUCT_EXTRACTION_JS,
    _select_auchan_store,
    collect_drive_offers,
)
from panier.managed_browser import ManagedBrowserClient
from panier.models import ShoppingItem

STORE_URL = "https://www.auchan.fr/magasins/drive/auchan-drive-grasse/s-537"


class _RecordingRunner:
    """Faux Managed Browser : enregistre les appels et rend des payloads types."""

    def __init__(self, click_payload: dict | None = None) -> None:
        self.calls: list[list[str]] = []
        self.click_payload = (
            click_payload
            if click_payload is not None
            else {
                "clicked": True,
                "ref": "537",
            }
        )
        self.items = [
            {
                "title": "AUCHAN Riz basmati prêt en 11 min 500g",
                "price": "1,37€",
                "unitPrice": "2,74€ / kg",
                "url": "/auchan-riz-basmati-pret-en-11-min/pr-C1240660",
            }
        ]

    def __call__(
        self, args: list[str], *, input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if "navigate" in args:
            payload: dict = {"result": {"value": {"tabId": "tab-auchan"}}}
        elif "console" in args:
            expression = args[args.index("--expression") + 1]
            if expression == _AUCHAN_SELECT_STORE_JS:
                payload = {"result": {"value": self.click_payload}}
            else:
                payload = {"result": {"value": {"items": self.items}}}
        else:
            payload = {}
        return subprocess.CompletedProcess(args=args, returncode=0, stdout=json.dumps(payload))


def _arg(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1]


def _client(runner: _RecordingRunner, monkeypatch, store_url: str = STORE_URL):
    monkeypatch.setenv("PANIER_AUCHAN_STORE_URL", store_url)
    monkeypatch.setattr(drive_module, "AUCHAN_STORE_SELECT_WAIT_S", 0.0)
    return ManagedBrowserClient(
        command="managed-browser", profile="courses-auchan", site="auchan", runner=runner
    )


def test_auchan_collect_clicks_choose_drive_once_then_searches(monkeypatch) -> None:
    runner = _RecordingRunner()
    client = _client(runner, monkeypatch)

    offers = collect_drive_offers(
        [ShoppingItem(name="riz basmati"), ShoppingItem(name="riz long grain")],
        "auchan",
        client,
        max_results=1,
    )

    # 1) page du drive, 2) clic « Choisir ce Drive », 3) recherches seulement.
    first, second = runner.calls[0], runner.calls[1]
    assert "navigate" in first
    assert _arg(first, "--url") == STORE_URL
    assert "console" in second
    assert _arg(second, "--expression") == _AUCHAN_SELECT_STORE_JS

    clicks = [
        c
        for c in runner.calls
        if "console" in c and _arg(c, "--expression") == _AUCHAN_SELECT_STORE_JS
    ]
    navigates = [_arg(c, "--url") for c in runner.calls if "navigate" in c]
    assert len(clicks) == 1
    assert navigates[0] == STORE_URL
    assert list(navigates[1:]) == [
        "https://www.auchan.fr/recherche?text=riz+basmati",
        "https://www.auchan.fr/recherche?text=riz+long+grain",
    ]

    assert offers, "une carte prix Auchan doit produire une offre"
    offer = offers[0]
    assert offer.store == "auchan"
    assert offer.price == 1.37
    assert offer.unit_price == 2.74
    assert offer.url == ("https://www.auchan.fr/auchan-riz-basmati-pret-en-11-min/pr-C1240660")


def test_auchan_store_without_choose_button_is_not_reported_as_clicked() -> None:
    runner = _RecordingRunner(click_payload={"clicked": False})
    client = ManagedBrowserClient(
        command="managed-browser", profile="courses-auchan", site="auchan", runner=runner
    )

    assert _select_auchan_store(client, STORE_URL) is False
    assert any("navigate" in c and _arg(c, "--url") == STORE_URL for c in runner.calls)


def test_auchan_click_is_retried_on_next_item_when_button_missing(monkeypatch) -> None:
    runner = _RecordingRunner(click_payload={"clicked": False})
    client = _client(runner, monkeypatch)

    collect_drive_offers(
        [ShoppingItem(name="riz basmati"), ShoppingItem(name="riz long grain")],
        "auchan",
        client,
        max_results=1,
    )

    clicks = [
        c
        for c in runner.calls
        if "console" in c and _arg(c, "--expression") == _AUCHAN_SELECT_STORE_JS
    ]
    # Le clic a échoué : chaque recherche retente, jamais plus d'un clic par article.
    assert len(clicks) == 2


def test_auchan_extraction_targets_drive_card_markup() -> None:
    """La branche Auchan lit le prix structuré et le format réels des cartes drive."""
    assert "article.product-thumbnail" in _PRODUCT_EXTRACTION_JS
    assert 'meta[itemprop="price"]' in _PRODUCT_EXTRACTION_JS
    assert ".product-thumbnail__description" in _PRODUCT_EXTRACTION_JS
    assert ".product-attribute" in _PRODUCT_EXTRACTION_JS
    assert "data-current-seller-type" in _PRODUCT_EXTRACTION_JS
    assert "button[data-store-reference]" in _AUCHAN_SELECT_STORE_JS
    assert "choisir ce drive" in _AUCHAN_SELECT_STORE_JS
