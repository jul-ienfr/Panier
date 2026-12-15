"""Profils foyer nommés : allergènes, préférences, magasins, zone géo.

Chaque foyer vit dans <data_dir>/profiles/<slug>.yaml et étend un
FoodProfile classique avec ses magasins activés, sa zone géographique et
ses paramètres de planification. Le foyer « actif » est mémorisé dans
profiles/active.txt ; tant qu'aucun foyer n'est actif, les commandes
profil continuent d'utiliser le profile.yaml historique (zéro rupture).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

from panier.models import FoodProfile, normalize_name

HOUSEHOLDS_DIRNAME = "profiles"
ACTIVE_HOUSEHOLD_FILENAME = "active.txt"

SAFE_HOUSEHOLD_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


class HouseholdError(ValueError):
    """Erreur opérateur-safe sur la gestion des foyers."""


class HouseholdProfile(BaseModel):
    """Un foyer : préférences alimentaires + contexte magasins/géographie."""

    name: str
    display_name: str | None = None
    geo_zone: str | None = None
    # Rayon de recherche autour de `geo_zone` (None = défaut global 20 km).
    geo_radius_km: float | None = None
    # Comptes drive du foyer : enseigne -> profil Managed Browser porteur de la
    # session (cookies + identifiants). Permet plusieurs identités distinctes
    # (plusieurs personnes, ou plusieurs comptes pour la même personne) sans
    # qu'elles partagent jamais une session navigateur.
    drive_accounts: dict[str, str] = Field(default_factory=dict)
    # Minimum de commande par enseigne (€). Un drive qui exige 30 € n'est pas
    # « comparable » à 3 € de courses : la comparaison doit le signaler.
    store_min_order_eur: dict[str, float] = Field(default_factory=dict)
    # URL du magasin/drive par enseigne. Une ancre magasin absente ne fait pas
    # échouer la collecte : elle la vide (Auchan sans magasin choisi rend 30
    # cartes « outOfStock », 0 bouton « Ajouter », aucun prix). Le magasin est
    # donc une donnée de PROFIL, pas une constante du code : Julien change de
    # zone, le profil suit.
    store_urls: dict[str, str] = Field(default_factory=dict)
    stores: dict[str, bool] = Field(default_factory=dict)
    servings_per_meal: int | None = None
    budget_max_eur: float | None = None
    # Seuils de décision du panier éclaté (split). None = défaut global du
    # planner (8 € et 10 %) ; renseigner ici pour un foyer qui accepte, ou
    # refuse, de faire deux drives pour moins que ça.
    split_min_savings_eur: float | None = None
    split_min_savings_percent: float | None = None
    notes: str | None = None
    preferences: FoodProfile = Field(default_factory=FoodProfile)
    # Marqueur de présence : true = le foyer a un bloc `preferences` explicite
    # (même vide = tout décoché) ; false = jamais configuré, le CLI a matérialisé
    # le défaut `FoodProfile()`. Sans ce marqueur, un foyer neuf et un foyer
    # dont tout a été décoché rendent les mêmes 7 listes vides.
    preferences_configured: bool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        slug = slugify(value)
        if not SAFE_HOUSEHOLD_NAME_RE.fullmatch(slug):
            raise ValueError(
                "nom de foyer invalide (lettre/chiffre en premier, "
                "puis lettres, chiffres, - ou _, 40 caractères max)"
            )
        return slug

    @field_validator("split_min_savings_eur", "split_min_savings_percent")
    @classmethod
    def validate_split_threshold(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value < 0:
            raise ValueError("seuil d'économie négatif")
        return float(value)

    @field_validator("split_min_savings_percent")
    @classmethod
    def validate_split_percent_ceiling(cls, value: float | None) -> float | None:
        if value is not None and value > 100:
            raise ValueError("seuil d'économie en pourcentage > 100")
        return value

    @field_validator("geo_radius_km")
    @classmethod
    def validate_geo_radius(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value <= 0 or value > 100:
            raise ValueError("rayon de zone hors bornes (0 < rayon <= 100 km)")
        return float(value)

    @field_validator("drive_accounts", mode="before")
    @classmethod
    def normalize_drive_accounts(cls, value: object) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        accounts: dict[str, str] = {}
        for store, mb_profile in value.items():
            key = store_key(store)
            name = str(mb_profile or "").strip()
            if key and name:
                accounts[key] = name
        return accounts

    @field_validator("store_min_order_eur", mode="before")
    @classmethod
    def normalize_store_min_orders(cls, value: object) -> dict[str, float]:
        if not isinstance(value, dict):
            return {}
        minimums: dict[str, float] = {}
        for store, amount in value.items():
            key = store_key(store)
            try:
                parsed = float(str(amount).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if key and parsed >= 0:
                minimums[key] = parsed
        return minimums

    @field_validator("store_urls", mode="before")
    @classmethod
    def normalize_store_urls(cls, value: object) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        urls: dict[str, str] = {}
        for store, url in value.items():
            key = store_key(store)
            cleaned = str(url or "").strip().rstrip("/")
            if not key or not cleaned:
                continue
            if not cleaned.startswith(("http://", "https://")):
                raise ValueError(f"URL de magasin invalide pour {key}: {cleaned!r}")
            urls[key] = cleaned
        return urls

    @field_validator("stores", mode="before")
    @classmethod
    def normalize_stores(cls, value: object) -> dict[str, bool]:
        if not isinstance(value, dict):
            return {}
        return {
            normalize_name(str(store)): bool(enabled)
            for store, enabled in value.items()
            if str(store).strip()
        }

    def drive_profile_for(self, store: str) -> str | None:
        """Profil Managed Browser porteur de la session pour cette enseigne."""
        return self.drive_accounts.get(store_key(store))

    def min_order_for(self, store: str) -> float | None:
        """Minimum de commande exigé par cette enseigne, si connu."""
        return self.store_min_order_eur.get(store_key(store))

    def store_url_for(self, store: str) -> str | None:
        """URL du magasin/drive déclarée par ce profil pour cette enseigne."""
        return self.store_urls.get(store_key(store))

    def enabled_stores(self) -> set[str]:
        """Stores explicitement activés."""
        return {store for store, enabled in self.stores.items() if enabled}

    def disabled_stores(self) -> set[str]:
        """Stores explicitement désactivés."""
        return {store for store, enabled in self.stores.items() if not enabled}


def store_key(store: str) -> str:
    """Clé canonique d'enseigne : « Super U » et « superu » désignent la même."""
    return normalize_name(str(store)).replace(" ", "")


def slugify(name: str) -> str:
    slug = normalize_name(name).replace(" ", "-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug


def households_dir(data_dir: Path) -> Path:
    return data_dir / HOUSEHOLDS_DIRNAME


def active_household_file(data_dir: Path) -> Path:
    return households_dir(data_dir) / ACTIVE_HOUSEHOLD_FILENAME


def household_path(data_dir: Path, name: str) -> Path:
    slug = slugify(name)
    if not SAFE_HOUSEHOLD_NAME_RE.fullmatch(slug):
        raise HouseholdError(f"nom de foyer invalide : {name}")
    return households_dir(data_dir) / f"{slug}.yaml"


def list_households(data_dir: Path) -> list[str]:
    directory = households_dir(data_dir)
    if not directory.exists():
        return []
    return sorted(
        path.stem for path in directory.glob("*.yaml") if path.name != ACTIVE_HOUSEHOLD_FILENAME
    )


def active_household_name(data_dir: Path) -> str | None:
    marker = active_household_file(data_dir)
    if not marker.exists():
        return None
    raw = marker.read_text(encoding="utf-8").strip()
    return raw or None


def set_active_household(data_dir: Path, name: str | None) -> None:
    marker = active_household_file(data_dir)
    if name is None:
        marker.unlink(missing_ok=True)
        return
    path = household_path(data_dir, name)
    if not path.exists():
        raise HouseholdError(f"foyer introuvable : {slugify(name)}")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(slugify(name) + "\n", encoding="utf-8")


def load_household(data_dir: Path, name: str) -> HouseholdProfile:
    path = household_path(data_dir, name)
    if not path.exists():
        raise HouseholdError(f"foyer introuvable : {slugify(name)}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(payload, dict) and "preferences_configured" not in payload:
        # Fichiers antérieurs au marqueur : un bloc `preferences` écrit dans le
        # YAML valait configuration explicite ; son absence = jamais configuré.
        payload = {**payload, "preferences_configured": "preferences" in payload}
    return HouseholdProfile.model_validate(payload)


def save_household(data_dir: Path, household: HouseholdProfile) -> Path:
    path = household_path(data_dir, household.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            household.model_dump(mode="json"),
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


LEGACY_COURSES_PROFILE = "courses"

# Variable d'environnement portant l'URL magasin d'une enseigne. Sert de pont
# entre le profil et les fonctions de collecte qui n'ont pas accès au foyer.
STORE_URL_ENV_VARS: dict[str, str] = {
    "auchan": "PANIER_AUCHAN_STORE_URL",
    "carrefour": "PANIER_CARREFOUR_STORE_URL",
    "intermarche": "PANIER_INTERMARCHE_STORE_URL",
    "leclerc": "PANIER_LECLERC_STORE_URL",
    "superu": "PANIER_SUPERU_STORE_URL",
}


def apply_store_urls_to_environ(
    household: HouseholdProfile | None, environ: dict[str, str] | None = None
) -> list[str]:
    """Expose les URL magasin du profil via les variables d'environnement.

    Précédence : variable d'environnement réelle > `store_urls` du profil >
    défaut codé dans `drive.py`. Un `setdefault` garantit que l'env explicite
    (ex. l'override posé dans l'env de l'addon Argos) garde la main.

    Retourne les enseignes effectivement ancrées, pour l'affichage et les tests.
    """
    target = os.environ if environ is None else environ
    if household is None:
        return []
    applied: list[str] = []
    for store, url in sorted(household.store_urls.items()):
        var = STORE_URL_ENV_VARS.get(store_key(store))
        if not var or not url:
            continue
        if str(target.get(var, "")).strip():
            continue
        target[var] = url
        applied.append(store_key(store))
    return applied


def legacy_drive_profile(store: str) -> str:
    """Convention historique : `courses` pour Leclerc, `courses-<drive>` sinon."""
    normalized = normalize_name(store)
    if not normalized or normalized == "leclerc":
        return LEGACY_COURSES_PROFILE
    return f"{LEGACY_COURSES_PROFILE}-{normalized}"


def resolve_drive_profile(
    household: HouseholdProfile | None, store: str, explicit: str | None = None
) -> str:
    """Profil Managed Browser à utiliser pour une enseigne.

    Ordre de priorité : `--profile` explicite, puis le compte déclaré dans le
    foyer (`drive_accounts`), puis la convention historique. Chaque compte a sa
    propre session : deux foyers ne partagent jamais le même profil.
    """
    from_account = household.drive_profile_for(store) if household is not None else None
    explicit_clean = (explicit or "").strip() or None
    # Un `--profile` qui vaut simplement la convention historique n'est pas un
    # choix utilisateur : c'est le défaut du CLI. Le compte du foyer prime alors,
    # sinon changer de foyer n'aurait aucun effet sur la session utilisée.
    if explicit_clean and from_account and explicit_clean == legacy_drive_profile(store):
        return from_account
    if explicit_clean:
        return explicit_clean
    if from_account:
        return from_account
    return legacy_drive_profile(store)


def resolve_profile_file(data_dir: Path) -> Path:
    """Fichier effectif des commandes `profile *`.

    Foyer actif présent ? Son fichier. Sinon le profile.yaml historique.
    """
    active = active_household_name(data_dir)
    if active is not None:
        return household_path(data_dir, active)
    return data_dir / "profile.yaml"


def load_active_household(data_dir: Path) -> HouseholdProfile | None:
    name = active_household_name(data_dir)
    if name is None:
        return None
    try:
        return load_household(data_dir, name)
    except HouseholdError:
        return None
