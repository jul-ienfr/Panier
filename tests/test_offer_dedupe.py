from __future__ import annotations

from panier.drive import _dedupe_offers
from panier.models import StoreOffer


def _offer(product: str, price: float, unit_price: float | None) -> StoreOffer:
    return StoreOffer(
        store="intermarche",
        item="mouchoirs",
        product=product,
        price=price,
        unit_price=unit_price,
    )


def test_drops_unit_price_masquerading_as_product_price() -> None:
    """Intermarché : « 0,02 €/Unité » lu comme prix d'un nœud enfant."""
    offers = [
        _offer("Mouchoirs blancs 3 épaisseurs", 1.36, 0.02),
        _offer("Mouchoirs blancs 3 épaisseurs", 0.02, 0.02),
    ]

    kept = _dedupe_offers(offers)

    assert [offer.price for offer in kept] == [1.36]


def test_keeps_price_equal_to_unit_price_without_product_price() -> None:
    """Un produit vendu au kilo (2,76 € = 2,76 €/kg) reste une offre valide."""
    offers = [_offer("Riz long 1 kg", 2.76, 2.76)]

    kept = _dedupe_offers(offers)

    assert [offer.price for offer in kept] == [2.76]
