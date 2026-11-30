"""Un cache n'a de valeur que s'il est court.

Le cache agrégé (`price_cache.yaml`) aplatit les offres et perd `collected_at` :
un prix de 32 jours y ressemble à un prix de 2 heures. Ces tests verrouillent la
règle : une offre au-delà du TTL de son entrée n'est pas servie par défaut.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from panier.models import StoreOffer
from panier.offers_cache import collect_fresh_offers, save_offers_cache


def _items(*names: str) -> list[SimpleNamespace]:
    return [SimpleNamespace(name=name) for name in names]


def _offer(item: str = "riz", store: str = "carrefour", price: float = 2.0) -> StoreOffer:
    return StoreOffer(store=store, item=item, product="Riz long", price=price)


def test_offre_fraiche_servie_avec_son_age(tmp_path):
    now = datetime.now(UTC)
    save_offers_cache(
        tmp_path,
        "carrefour",
        _items("riz"),
        [_offer()],
        collected_at=now - timedelta(hours=1),
        ttl_hours=6,
    )

    offers, stores, excluded = collect_fresh_offers(tmp_path, now=now)

    assert excluded == 0
    assert len(offers) == 1
    assert offers[0]["stale"] is False
    assert offers[0]["age_h"] == 1.0
    assert offers[0]["collected_at"]
    assert stores["carrefour"]["stale"] is False


def test_offre_perimee_ecartee_par_defaut(tmp_path):
    now = datetime.now(UTC)
    save_offers_cache(
        tmp_path,
        "auchan",
        _items("riz"),
        [_offer(store="auchan")],
        collected_at=now - timedelta(days=32),
        ttl_hours=6,
    )

    offers, stores, excluded = collect_fresh_offers(tmp_path, now=now)

    assert offers == []
    assert excluded == 1
    assert stores["auchan"]["stale"] is True


def test_include_stale_les_rend_visibles_et_marquees(tmp_path):
    now = datetime.now(UTC)
    save_offers_cache(
        tmp_path,
        "auchan",
        _items("riz"),
        [_offer(store="auchan")],
        collected_at=now - timedelta(days=32),
        ttl_hours=6,
    )

    offers, _, excluded = collect_fresh_offers(tmp_path, include_stale=True, now=now)

    assert excluded == 0
    assert len(offers) == 1
    assert offers[0]["stale"] is True
    assert offers[0]["age_h"] > 700


def test_ttl_impose_par_l_appelant(tmp_path):
    now = datetime.now(UTC)
    save_offers_cache(
        tmp_path,
        "carrefour",
        _items("riz"),
        [_offer()],
        collected_at=now - timedelta(hours=2),
        ttl_hours=6,
    )

    frais, _, _ = collect_fresh_offers(tmp_path, now=now)
    assert len(frais) == 1

    # Le même cache avec un TTL imposé d'une heure : l'offre est périmée.
    offers, _, excluded = collect_fresh_offers(tmp_path, max_age_hours=1, now=now)
    assert offers == []
    assert excluded == 1


def test_resume_magasin_garde_l_entree_la_plus_fraiche(tmp_path):
    now = datetime.now(UTC)
    save_offers_cache(
        tmp_path,
        "carrefour",
        _items("riz"),
        [_offer()],
        collected_at=now - timedelta(days=3),
        ttl_hours=6,
    )
    save_offers_cache(
        tmp_path,
        "carrefour",
        _items("lait"),
        [_offer(item="lait")],
        collected_at=now - timedelta(minutes=30),
        ttl_hours=6,
    )

    offers, stores, _ = collect_fresh_offers(tmp_path, now=now)

    assert stores["carrefour"]["age_h"] == 0.5
    assert [o["item"] for o in offers] == ["lait"]
