"""Capacité réelle par enseigne : collecter ≠ savoir pousser un panier.

`profile accounts` annonçait `ready_to_order: true` pour Intermarché (qui n'a
aucun flux d'ajout) parce qu'une chaîne non vide « unsupported » est *truthy*.
L'UI s'appuyait dessus pour activer « Envoyer au panier », et l'utilisateur
découvrait l'absence de flux après le clic.
"""

from __future__ import annotations

import pytest

import panier.cli as cli


@pytest.mark.parametrize(
    ("store", "expected"),
    [
        ("leclerc", "flow"),
        ("auchan", "flow"),
        ("carrefour", "flow"),
        ("superu", "js_eval"),
        ("intermarche", "js_eval"),
        ("lidl", "unsupported"),
    ],
)
def test_cart_add_capability_per_store(store: str, expected: str) -> None:
    assert cli._cart_add_capability(store) == expected


def test_unsupported_capability_is_not_truthy_ready() -> None:
    """Le bug : `bool("unsupported")` vaut True → « prêt à commander » à tort."""
    capability = cli._cart_add_capability("lidl")

    assert capability == "unsupported"
    assert capability not in cli._CART_CAPABILITIES


def test_capabilities_cover_every_capable_store() -> None:
    for store in cli._CART_CAPABLE_STORES:
        assert cli._cart_add_capability(store) in cli._CART_CAPABILITIES