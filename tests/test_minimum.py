"""Le minimum de commande Carrefour est mesuré, pas déclaré.

« Plus que 12,00 € pour compléter la commande » avec un sous-total de 3,00 €
donne un minimum de 15,00 €. Sans cette mesure, le minimum restait à 0 et le
classement « moins cher » pouvait désigner un drive inatteignable.
"""

from __future__ import annotations

from panier.cli import minimum_depuis_texte, total_depuis_texte


def test_minimum_deduit_du_drawer():
    texte = (
        "Mon panier Vendu et préparé par Drive Market Callian "
        "Plus que 12,00€ pour compléter la commande 10% "
        "Détails de commande Sous-total 3,00 € Provision sacs consignés 1 x 0,35€"
    )
    assert minimum_depuis_texte(texte) == {"min_order_eur": 15.0, "subtotal_eur": 3.0}


def test_minimum_avec_virgule_et_espace():
    texte = "Plus que 12,50 € pour compléter la commande · Sous-total 2,50 €"
    assert minimum_depuis_texte(texte)["min_order_eur"] == 15.0


def test_sans_phrase_de_minimum_on_ne_devine_pas():
    assert minimum_depuis_texte("Sous-total 3,00 €") == {
        "min_order_eur": None,
        "subtotal_eur": None,
    }


def test_texte_vide():
    assert minimum_depuis_texte("") == {"min_order_eur": None, "subtotal_eur": None}


def test_total_lu_sur_le_drawer():
    assert total_depuis_texte("Voir mon panier 3,70 €") == {"total_eur": 3.7}


def test_total_lu_sur_le_recapitulatif():
    assert total_depuis_texte("Total à payer : 1,85 €") == {"total_eur": 1.85}


def test_total_absent_n_est_pas_zero():
    assert total_depuis_texte("Mon panier est vide") == {"total_eur": None}
