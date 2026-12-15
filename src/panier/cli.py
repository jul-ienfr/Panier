from __future__ import annotations

import contextlib
import inspect
import io
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import asdict as _dc_asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml
from pydantic import BaseModel

from panier import __version__
from panier.brands import (
    BrandPreferenceAction,
    BrandPreferences,
    brand_preferences_path,
    load_brand_preferences,
    save_brand_preferences,
)
from panier.cart import (
    AUCHAN_CART_ADD_EVAL_JS,
    AUCHAN_CART_REMOVE_EVAL_JS,
    CARREFOUR_CART_ADD_EVAL_JS,
    CARREFOUR_CART_REMOVE_EVAL_JS,
    CART_ADD_EVAL_JS,
    CART_REMOVE_EVAL_JS,
    INTERMARCHE_CART_ADD_EVAL_JS,
    INTERMARCHE_CART_REMOVE_EVAL_JS,
    SUPERU_CART_ADD_EVAL_JS,
    CartLine,
    CartRun,
    cart_items_b64_param,
    cart_items_json_param,
    cart_lines_from_basket,
    cart_lines_from_recommendation,
    cart_run_path,
    cart_status_expression,
    cart_sync_diff,
    load_cart_run,
    new_cart_run_id,
    save_cart_run,
    store_cart_url,
    store_search_url,
)
from panier.catalog import ProductCatalog, load_catalog
from panier.collector import (
    CollectStatus,
    collect_offers_parallel,
    dedupe_drives,
    managed_browser_profile_for_drive,
    resolve_collect_timeout_seconds,
)
from panier.constraints import (
    BasketConstraints,
    constraints_path,
    load_constraints,
    save_constraints,
)
from panier.deterministic import NO_LLM_ENV_VAR, explain_item, no_llm_status
from panier.drive import (
    _DRIVE_BASE_URLS,
    best_offer_for_item,
    build_drive_search_plan,
    canonical_drive_name,
    collect_drive_offers,
    open_drive_searches,
    store_base_url,
)
from panier.drive_basket import DriveBasketError, compare_from_history, parse_items
from panier.history_store import (
    history_db_path,
    history_stats,
    known_brand_names,
    offers_for_item,
    parse_since,
    price_history_payload,
    promo_candidates,
    record_offers,
    trend_for_item,
)
from panier.household import (
    HouseholdError,
    HouseholdProfile,
    active_household_name,
    apply_store_urls_to_environ,
    household_path,
    list_households,
    load_active_household,
    load_household,
    resolve_drive_profile,
    resolve_profile_file,
    save_household,
    set_active_household,
    slugify,
)
from panier.managed_browser import BrowserCommandResult, ManagedBrowserClient, ManagedBrowserError
from panier.models import (
    FoodProfile,
    Ingredient,
    Pantry,
    PreferenceConfidence,
    PreferenceDetail,
    PreferenceStatus,
    PriceMode,
    Recipe,
    ShoppingItem,
    StoreOffer,
    dump_yaml,
    load_yaml_model,
    normalize_name,
)
from panier.nutrition import BalanceScore, score_recipe_balance
from panier.offers_cache import (
    OffersCacheEntry,
    cache_report_line,
    collect_fresh_offers,
    entry_age_seconds,
    load_cached_entry,
    offers_cache_dir,
    offers_cache_path,
    resolve_cache_ttl_hours,
    save_offers_cache,
)
from panier.planner import (
    WEEK_SLOT_LABELS,
    CompareBy,
    build_week_plan,
    canonical_week_slots,
    compare_basket_options,
    consolidate_ingredients,
    consume_pantry,
    filter_recipes,
    low_stock_items,
    rank_recipes,
    recommend_basket,
    select_meals,
    subtract_pantry,
)
from panier.price_cache import add_offers_to_cache, load_price_cache, price_cache_path
from panier.recipe_cost import RecipeCost, compute_recipe_cost, recipe_cost_sort_key
from panier.substitutions import (
    SubstitutionCatalog,
    load_substitutions,
    save_substitutions,
    substitute_offers_for_requested_items,
    substitutions_path,
)
from panier.zone import (
    DEFAULT_RADIUS_KM,
    MAX_RADIUS_KM,
    ZONE_CACHE_SUBDIR,
    DriveCandidate,
    ZoneError,
    drive_zone,
    toggle_store,
)

app = typer.Typer(
    help="Planifie repas et courses optimisées multi-drive.",
    invoke_without_command=True,
)

OutputFormat = Annotated[
    str, typer.Option("--format", "--compact-json", help="Format de sortie: text ou json")
]
profile_app = typer.Typer(help="Gérer le profil alimentaire.")
recipe_app = typer.Typer(help="Gérer et suggérer des recettes.")
pantry_app = typer.Typer(help="Gérer le stock local.")
shopping_app = typer.Typer(help="Générer des listes de courses.")
drive_app = typer.Typer(help="Préparer les recherches et paniers drive.")
llm_app = typer.Typer(help="État et garde-fous LLM.")
explain_app = typer.Typer(help="Expliquer les choix déterministes locaux.")
brand_app = typer.Typer(help="Gérer les préférences de marques déterministes.")
cache_app = typer.Typer(help="Gérer le cache local des prix/offres.")
substitution_app = typer.Typer(help="Gérer les substitutions déterministes d'articles.")
constraint_app = typer.Typer(help="Gérer les contraintes panier déterministes.")
doctor_app = typer.Typer(help="Diagnostiquer la configuration déterministe locale.")
cart_app = typer.Typer(help="Relire, synchroniser et appliquer des runs panier drive.")
history_app = typer.Typer(help="Historique local des prix collectés (informatif).")
app.add_typer(profile_app, name="profile")
app.add_typer(recipe_app, name="recipe")
app.add_typer(pantry_app, name="pantry")
app.add_typer(shopping_app, name="shopping")
app.add_typer(drive_app, name="drive")
app.add_typer(llm_app, name="llm")
app.add_typer(explain_app, name="explain")
app.add_typer(brand_app, name="brand")
app.add_typer(cache_app, name="cache")
app.add_typer(substitution_app, name="substitution")
app.add_typer(constraint_app, name="constraint")
app.add_typer(doctor_app, name="doctor")
app.add_typer(cart_app, name="cart")
app.add_typer(history_app, name="history")

DEFAULT_DATA_DIR = Path.home() / ".panier"


def profile_path(data_dir: Path) -> Path:
    return data_dir / "profile.yaml"


def recipes_path(data_dir: Path) -> Path:
    return data_dir / "recipes.yaml"


def pantry_path(data_dir: Path) -> Path:
    return data_dir / "pantry.yaml"


def load_profile(data_dir: Path) -> FoodProfile:
    """Préférences effectives : foyer actif si présent, sinon profile.yaml."""
    active = load_active_household(data_dir)
    if active is not None:
        return active.preferences
    path = profile_path(data_dir)
    if not path.exists():
        return FoodProfile()
    return load_yaml_model(path, FoodProfile)


def save_effective_profile(data_dir: Path, profile: FoodProfile) -> Path:
    """Écrit les préférences là où elles seront relues par load_profile."""
    active = load_active_household(data_dir)
    if active is not None:
        active.preferences = profile
        # Toute écriture passe par ici (ajout, retrait, reset, import) : le bloc
        # `preferences` devient explicite, même quand il est vide (tout décoché).
        active.preferences_configured = True
        return save_household(data_dir, active)
    path = profile_path(data_dir)
    dump_yaml(path, profile)
    return path


def load_household_preferences(data_dir: Path) -> HouseholdProfile | None:
    return load_active_household(data_dir)


def split_thresholds(
    data_dir: Path,
    *,
    min_eur: float | None = None,
    min_percent: float | None = None,
) -> dict[str, float]:
    """Seuils de décision du panier éclaté.

    Priorité : option CLI > foyer actif > défaut du planner (8 € / 10 %).
    Seul un seuil explicitement fourni est renvoyé, afin que le planner garde
    ses valeurs par défaut quand rien n'est configuré.
    """
    household = load_active_household(data_dir)
    resolved: dict[str, float] = {}
    eur = (
        min_eur
        if min_eur is not None
        else (household.split_min_savings_eur if household is not None else None)
    )
    percent = (
        min_percent
        if min_percent is not None
        else (household.split_min_savings_percent if household is not None else None)
    )
    if eur is not None:
        resolved["split_min_savings_eur"] = float(eur)
    if percent is not None:
        resolved["split_min_savings_percent"] = float(percent)
    return resolved


def load_recipes(data_dir: Path) -> list[Recipe]:
    path = recipes_path(data_dir)
    if not path.exists():
        raise typer.BadParameter(f"Fichier recettes absent : {path}")
    return read_recipes_file(path)


def read_recipes_file(path: Path) -> list[Recipe]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if isinstance(data, dict):
        data = [data]
    return [Recipe.model_validate(item) for item in data]


def save_recipes(data_dir: Path, recipes: list[Recipe]) -> None:
    path = recipes_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            [recipe.model_dump(mode="json") for recipe in recipes],
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def load_pantry(data_dir: Path) -> Pantry:
    path = pantry_path(data_dir)
    if not path.exists():
        return Pantry()
    return load_yaml_model(path, Pantry)


def load_pantry_if_exists(data_dir: Path) -> Pantry | None:
    path = pantry_path(data_dir)
    if not path.exists():
        return None
    return load_yaml_model(path, Pantry)


def save_pantry(data_dir: Path, pantry: Pantry) -> None:
    dump_yaml(pantry_path(data_dir), pantry)


def load_offers(prices: Path) -> list[StoreOffer]:
    price_data = yaml.safe_load(prices.read_text(encoding="utf-8")) or {}
    return [StoreOffer.model_validate(offer) for offer in price_data.get("offers", [])]


def read_shopping_items(path: Path) -> list[ShoppingItem]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [ShoppingItem.model_validate(item) for item in data.get("items", [])]


def resolve_recipe_arg(value: str, data_dir: Path) -> Recipe:
    """Résout un chemin de recette ou un nom du fichier recipes.yaml.

    L'UI Argos ne peut pas écrire un fichier par recette : elle envoie le nom
    (« Chili sin carne »). Sans cette résolution, le nom était traité comme un
    chemin et échouait en FileNotFoundError.
    """
    path = Path(value)
    if path.exists():
        return load_recipe_file(path)
    recipes = load_recipes(data_dir)
    needle = value.strip().lower()
    exact = [r for r in recipes if r.name.lower() == needle]
    if exact:
        return exact[0]
    partial = [r for r in recipes if needle and needle in r.name.lower()]
    if len(partial) == 1:
        return partial[0]
    names = ", ".join(r.name for r in (partial or recipes)[:6])
    raise typer.BadParameter(f"recette « {value} » introuvable. Disponibles : {names}")


def read_shopping_items_arg(value: str) -> list[ShoppingItem]:
    """Charge une liste de courses depuis un fichier YAML ou une liste inline.

    L'UI Argos ne peut pas écrire de fichier : son champ « liste » envoie
    « riz,thon,lait ». Sans ce repli, `panier compare` recevait une chaîne
    traitée comme un chemin et échouait en FileNotFoundError.
    """
    path = Path(value)
    if path.exists():
        return read_shopping_items(path)
    names = [part.strip() for part in value.split(",") if part.strip()]
    if not names:
        raise typer.BadParameter(
            "liste vide : donnez un fichier YAML ou des articles séparés par des virgules"
        )
    return [ShoppingItem(name=name) for name in names]


def _resolve_collect_items(
    shopping_list: Path | None, items_text: str | None
) -> list[ShoppingItem]:
    """Items de collecte : fichier YAML, ou liste inline `--items a,b,c`."""
    inline = [part.strip() for part in (items_text or "").split(",") if part.strip()]
    if inline and shopping_list is not None:
        raise typer.BadParameter("Choisis soit le fichier YAML soit --items, pas les deux.")
    if inline:
        return [ShoppingItem(name=name) for name in inline]
    if shopping_list is None:
        raise typer.BadParameter("Fournir un fichier liste de courses ou --items a,b,c.")
    return read_shopping_items(shopping_list)


def offers_for_requested_items(
    items: list[ShoppingItem], offers: list[StoreOffer]
) -> list[StoreOffer]:
    requested = {item.name for item in items}
    return [offer for offer in offers if offer.item in requested]


def prepare_items_and_offers(
    items: list[ShoppingItem],
    offers: list[StoreOffer],
    data_dir: Path,
) -> tuple[list[ShoppingItem], list[StoreOffer], BasketConstraints]:
    substitutions = load_substitutions(data_dir)
    constraints = load_constraints(data_dir)
    household = load_active_household(data_dir)
    if household is not None:
        disabled = household.disabled_stores()
        blocked = {normalize_name(s) for s in constraints.blocked_stores} | set(disabled)
        constraints = constraints.model_copy(update={"blocked_stores": sorted(blocked)})
    expanded_offers = substitute_offers_for_requested_items(items, offers, substitutions)
    filtered_offers = apply_store_constraints(expanded_offers, constraints)
    return items, filtered_offers, constraints


def apply_store_constraints(
    offers: list[StoreOffer], constraints: BasketConstraints
) -> list[StoreOffer]:
    blocked = {normalize_name(store) for store in constraints.blocked_stores}
    if not blocked:
        return offers
    return [offer for offer in offers if normalize_name(offer.store) not in blocked]


def validate_recommendation_constraints(
    total: float, item_count: int, constraints: BasketConstraints
) -> list[str]:
    issues: list[str] = []
    if constraints.max_total_eur is not None and total > constraints.max_total_eur:
        issues.append(f"total {total:.2f} € > budget {constraints.max_total_eur:.2f} €")
    if constraints.min_items is not None and item_count < constraints.min_items:
        issues.append(f"{item_count} articles < minimum {constraints.min_items}")
    if constraints.max_items is not None and item_count > constraints.max_items:
        issues.append(f"{item_count} articles > maximum {constraints.max_items}")
    return issues


def parse_quantity_unit(value: str) -> tuple[float, str | None]:
    text = value.strip()
    number = ""
    unit = ""
    for char in text:
        if char.isdigit() or char in ".,":
            if unit:
                raise typer.BadParameter(f"Quantité invalide : {value}")
            number += char.replace(",", ".")
        else:
            unit += char
    if not number:
        raise typer.BadParameter(f"Quantité invalide : {value}")
    return float(number), unit.strip() or None


def load_recipe_file(path: Path) -> Recipe:
    return Recipe.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def recipe_items(recipe: Recipe) -> list[ShoppingItem]:
    return consolidate_ingredients([recipe])


def find_recipe(recipes: list[Recipe], name: str) -> Recipe:
    normalized = normalize_name(name)
    for recipe in recipes:
        if normalize_name(recipe.name) == normalized:
            return recipe
    raise typer.BadParameter(f"Recette introuvable : {name}")


def selected_recipes(data_dir: Path, names: list[str]) -> list[Recipe]:
    recipes = load_recipes(data_dir)
    if not names:
        raise typer.BadParameter("Indique au moins une recette.")
    return [find_recipe(recipes, name) for name in names]


def parse_csv_set(value: str | None) -> set[str] | None:
    if value is None:
        return None
    parsed = {normalize_name(part) for part in value.split(",") if part.strip()}
    return parsed or None


def recipes_to_shopping_payload(items: list[ShoppingItem]) -> dict[str, list[dict[str, object]]]:
    return {"items": [item.model_dump(mode="json", exclude_none=True) for item in items]}


# Enseignes dont l'ajout panier passe par l'eval JS directe, sans flow
# enregistré dans `managed-memory/` : Courses U n'a aucun flow et sa grille de
# recherche n'expose pas de bouton d'ajout (seul le PDP en a un).
_JS_EVAL_CART_STORES = frozenset({"superu", "intermarche"})

# Page drive par défaut quand le foyer ne déclare aucune ancre magasin.
# Carrefour n'a pas d'URL magasin « générique » : sans magasin choisi, la page
# drive est vide, donc on garde une page drive réelle comme point d'entrée.
_DEFAULT_SLOT_URLS = {
    "carrefour": "https://www.carrefour.fr/magasin/market-callian/drive",
}


def cart_flow_name_for_drive(drive: str) -> str:
    normalized = normalize_name(drive)
    if normalized in {"auchan", "carrefour", "leclerc"}:
        return f"add-cart-{normalized}"
    raise typer.BadParameter(f"Drive non supporté pour ajout panier : {drive}")


def cart_remove_flow_name_for_drive(drive: str) -> str:
    normalized = normalize_name(drive)
    if normalized in {"auchan", "carrefour", "leclerc"}:
        return f"remove-cart-{normalized}"
    raise typer.BadParameter(f"Drive non supporté pour suppression panier : {drive}")


def _eval_browser_js(
    browser: ManagedBrowserClient, expression: str, *, reopen_url: str | None = None
) -> object:
    """Évalue du JS ; rouvre la session si le daemon l'a perdue.

    Mesuré : un onglet peut expirer entre deux navigations, et le premier
    `console_eval` lève alors « No session found » alors qu'une navigation
    fraîche rouvre la session.
    """
    try:
        return browser.console_eval(expression).data
    except ManagedBrowserError as exc:
        if reopen_url is None or "no session" not in str(exc).lower():
            raise
        browser.navigate(reopen_url)
        time.sleep(2.0)
        return browser.console_eval(expression).data


def _cart_add_expression(line: CartLine, *, dry_run: bool) -> str:
    payload = {
        "item": line.item,
        "product": line.product,
        "quantity": line.quantity,
        "dryRun": dry_run,
    }
    return f"({CART_ADD_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"


def _intermarche_cart_remove_expression(line: CartLine, *, dry_run: bool) -> str:
    payload = {
        "item": line.item,
        "product": line.product,
        "quantity": line.quantity,
        "dryRun": dry_run,
    }
    return f"({INTERMARCHE_CART_REMOVE_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"


def _cart_remove_expression(store: str, line: CartLine, *, dry_run: bool) -> str:
    payload = {
        "item": line.item,
        "product": line.product,
        "quantity": line.quantity,
        "dryRun": dry_run,
    }
    if normalize_name(store) == "auchan":
        return f"({AUCHAN_CART_REMOVE_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"
    if normalize_name(store) == "carrefour":
        return f"({CARREFOUR_CART_REMOVE_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"
    return f"({CART_REMOVE_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"


def _intermarche_cart_add_expression(line: CartLine, *, dry_run: bool) -> str:
    payload = {
        "item": line.item,
        "product": line.product,
        "quantity": line.quantity,
        "dryRun": dry_run,
    }
    return f"({INTERMARCHE_CART_ADD_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"


def _superu_cart_add_expression(line: CartLine, *, dry_run: bool) -> str:
    payload = {
        "item": line.item,
        "product": line.product,
        "quantity": line.quantity,
        "dryRun": dry_run,
    }
    return f"({SUPERU_CART_ADD_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"


def _flow_payload_from_line_results(
    store: str, lines: list[CartLine], line_results: list[dict], *, dry_run: bool
) -> dict:
    catalog_found = []
    addable = []
    inserted = []
    for line, result in zip(lines, line_results, strict=False):
        entry = {
            "item": line.item,
            "product": line.product,
            "url": result.get("url") or line.url or line.search_url,
            "button_label": result.get("button_label") or "",
        }
        if result.get("blocked_by"):
            entry["blocked_by"] = result.get("blocked_by")
        if result.get("error"):
            entry["error"] = result.get("error")
        if result.get("catalog_found"):
            catalog_found.append({**entry, "status": "catalog_found"})
        if result.get("addable"):
            addable.append({**entry, "status": "addable"})
        if result.get("inserted"):
            inserted.append({**entry, "status": "inserted"})
    return {
        "ok": True,
        "store": store,
        "dryRun": dry_run,
        "catalog_found": catalog_found,
        "addable": addable,
        "inserted": inserted,
        "line_results": line_results,
        "requires_live_flow": False,
        "message": (
            f"Dry-run {store}: pages produit/recherche inspectées, aucun clic panier exécuté."
            if dry_run
            else (
                f"Live {store}: clics Ajouter au panier exécutés pour les "
                "produits ajoutables; aucun paiement/commande."
            )
        ),
    }


def _maybe_agent_fallback(
    store: str,
    line: CartLine,
    deterministic_result: dict | None,
    profile: str,
    browser_command: str | None,
    *,
    action: str,
) -> dict | None:
    """Bascule JEV si le déterminisme a échoué et que le fallback est actif.

    Retourne la line_result agent, ou None (le flux garde le résultat
    déterministe). Ne lève jamais : un fallback en échec reste un échec
    explicite, jamais un crash du run panier.
    """
    from panier.agent_fallback import (
        agent_fallback_enabled,
        line_result_from_agent,
        run_cart_agent_fallback,
    )

    if not agent_fallback_enabled():
        return None
    if deterministic_result and (
        deterministic_result.get("catalog_found")
        or deterministic_result.get("addable")
        or deterministic_result.get("inserted")
        or deterministic_result.get("removable")
        or deterministic_result.get("removed")
    ):
        return None
    try:
        agent = run_cart_agent_fallback(
            store,
            line,
            profile=profile,
            browser_command=browser_command,
            action=action,
        )
    except Exception as exc:
        return {
            "item": line.item,
            "product": line.product,
            "catalog_found": False,
            "blocked_by": f"agent:transport ({exc})",
        }
    return line_result_from_agent(store, line, agent.data, action=action)


def run_cart_flow_for_store(
    store: str,
    lines: list[CartLine],
    *,
    profile: str,
    browser_command: str | None,
    dry_run: bool,
) -> BrowserCommandResult:
    browser = ManagedBrowserClient(
        command=browser_command,
        profile=managed_browser_profile_for_drive(profile, store),
        site=store,
    )
    if dry_run and normalize_name(store) not in _JS_EVAL_CART_STORES:
        return browser.flow_run(
            cart_flow_name_for_drive(store),
            params={
                "itemsB64": cart_items_b64_param(lines),
                "itemsJson": cart_items_json_param(lines),
                "dryRunB64": "dHJ1ZQ==",
            },
            max_side_effect_level="read_only",
        )

    line_results: list[dict] = []
    if not lines:
        return BrowserCommandResult(
            action="flow",
            data=_flow_payload_from_line_results(store, lines, [], dry_run=False),
        )
    try:
        browser.checkpoint(f"before-live-cart-{store}")
    except Exception:
        pass
    for line in lines:
        target_urls = [url for url in [line.url, line.search_url] if url]
        if not target_urls:
            line_results.append(
                {
                    "item": line.item,
                    "product": line.product,
                    "catalog_found": False,
                    "addable": False,
                    "inserted": False,
                    "error": "aucune URL produit/recherche disponible",
                }
            )
            continue
        fallback_result: dict | None = None
        for target_url in target_urls:
            browser.navigate(target_url)
            if normalize_name(store) == "auchan":
                payload = {
                    "item": line.item,
                    "product": line.product,
                    "quantity": line.quantity,
                    "dryRun": False,
                }
                expression = (
                    f"({AUCHAN_CART_ADD_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"
                )
            elif normalize_name(store) == "superu":
                expression = _superu_cart_add_expression(line, dry_run=dry_run)
            elif normalize_name(store) == "intermarche":
                expression = _intermarche_cart_add_expression(line, dry_run=dry_run)
            elif normalize_name(store) == "carrefour":
                payload = {
                    "item": line.item,
                    "product": line.product,
                    "quantity": line.quantity,
                    "dryRun": False,
                }
                expression = (
                    f"({CARREFOUR_CART_ADD_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"
                )
            else:
                expression = _cart_add_expression(line, dry_run=False)
            raw_result = _eval_browser_js(browser, expression, reopen_url=target_url)
            value = _unwrap_browser_payload(raw_result)
            line_result = value if isinstance(value, dict) else {"raw": value}
            # DataDome est intermittent : un challenge peut se lever au premier
            # hit puis laisser passer (cookie posé). Une seule reprise, même URL.
            if line_result.get("blocked_by") == "anti_bot_challenge":
                time.sleep(2.5)
                browser.navigate(target_url)
                retry_raw = _eval_browser_js(browser, expression, reopen_url=target_url)
                retry_value = _unwrap_browser_payload(retry_raw)
                if isinstance(retry_value, dict) and not retry_value.get("blocked_by"):
                    line_result = retry_value
                else:
                    line_result["retried_after_challenge"] = True
            # `catalog_found` seul ne suffit pas : la fiche produit Carrefour
            # affiche le bon libellé mais aucun bouton d'ajout (le drive se
            # choisit sur la page magasin). Il faut donc essayer l'URL de
            # recherche, qui porte les boutons « Ajouter le produit … au panier ».
            if line_result.get("addable") or line_result.get("inserted"):
                line_results.append(line_result)
                break
            fallback_result = line_result
        else:
            line_results.append(
                _maybe_agent_fallback(
                    store, line, fallback_result, profile, browser_command, action="add"
                )
                or fallback_result
                or {"error": "aucun résultat navigateur"}
            )
    return BrowserCommandResult(
        action="flow",
        # `dry_run` doit être propagé : un dry-run annoncé « live » ferait croire
        # à une insertion qui n'a pas eu lieu (et inversement).
        data=_flow_payload_from_line_results(store, lines, line_results, dry_run=dry_run),
    )


CARREFOUR_REMOVE_LINE_JS = r"""
async ({ tokens, dryRun }) => {
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const panel = document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]');
  if (!panel) return { found: false, removable: false, removed: false, error: 'drawer panier absent' };
  const buttons = () => Array.from(panel.querySelectorAll('button'))
    .filter((b) => /supprimer/i.test(b.getAttribute('aria-label') || ''));
  const scored = buttons().map((b) => {
    const text = norm((b.getAttribute('aria-label') || '') + ' ' + (b.innerText || ''));
    const hits = tokens.filter((token) => text.includes(token)).length;
    return { button: b, hits, text };
  }).sort((a, b) => b.hits - a.hits);
  const best = scored.find((entry) => tokens.length > 0 && entry.hits === tokens.length) || null;
  const before = buttons().length;
  let clicked = false;
  let error = null;
  if (best && !dryRun) {
    try {
      best.button.click();
      clicked = true;
      await new Promise((r) => setTimeout(r, 1800));
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const after = buttons().length;
  return {
    found: Boolean(best),
    removable: Boolean(best),
    removed: clicked && !error && after < before,
    label: best ? (best.button.getAttribute('aria-label') || '') : '',
    before,
    after,
    error,
  };
}
"""


CARREFOUR_OPEN_CART_JS = r"""
async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const normText = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, ' ')
    .replace(/\s+/g, ' ')
    .toLowerCase();
  // Le header est hydraté en JS : au retour de navigate, innerText peut être
  // vide ou partiel. On lit aussi le texte et l'aria-label des contrôles
  // (liens/boutons), où « Me connecter » / « Se connecter » apparaît même
  // quand innerText ne l'expose pas encore.
  const controlsText = () => Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .map((e) => [e.innerText || e.textContent || '', e.getAttribute('aria-label') || ''].join(' '))
    .join(' ');
  const pageText = () => normText([document.title || '', document.body?.innerText || '', controlsText()].join(' '));
  const isLoggedOut = () => {
    const text = pageText();
    const loginCta = /\b(me connecter|se connecter|connectez-vous|identifiez-vous|s['’]identifier|creer (mon|un) compte)\b/.test(text);
    const loggedInHint = /\bbonjour\s+[a-z][a-z' -]{1,30}|\b(me |se )?deconnect(er|ez|ion)\b/.test(text);
    return loginCta && !loggedInHint;
  };
  const loginRequired = () => ({
    open: false,
    login_required: true,
    error: "session non connectée : le panier réel n'est pas lisible (Carrefour)",
  });
  const waitFor = async (fn, tries) => {
    for (let i = 0; i < tries; i += 1) {
      const value = fn();
      if (value) return value;
      await sleep(250);
    }
    return null;
  };
  const findBtn = () => {
    const all = Array.from(document.querySelectorAll('a,button,[role=button]'));
    return all.find((e) => /articles?/i.test(e.innerText || '') && /paniers?/i.test(e.innerText || ''))
      || all.find((e) => /^(mon )?panier$/i.test((e.innerText || '').trim()))
      || all.find((e) => /mon panier/i.test(e.getAttribute('aria-label') || ''));
  };
  const drawer = () => document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]');
  // Page drive publique quand la session est déconnectée : le drawer s'ouvre
  // mais son panier est celui d'un visiteur. On refuse de le lire comme un
  // vrai panier vide (mesuré le 2026-12-15 : « Connectez-vous… Me connecter »).
  const signal = await waitFor(() => (isLoggedOut() ? 'logged_out' : (findBtn() ? 'ready' : null)), 40);
  if (signal === 'logged_out') return loginRequired();
  if (drawer()) {
    if (isLoggedOut()) return loginRequired();
    return { open: true, already: true };
  }
  // L'en-tête est hydraté en JS : cliquer trop tôt ne fait rien.
  let btn = signal === 'ready' ? findBtn() : null;
  if (!btn) return { open: false, error: 'bouton panier introuvable' };
  for (let attempt = 0; attempt < 3; attempt += 1) {
    btn.click();
    const opened = await waitFor(drawer, 12);
    if (opened) {
      await sleep(300);
      if (isLoggedOut()) return loginRequired();
      return { open: true, already: false };
    }
    btn = findBtn() || btn;
  }
  return { open: false, error: 'drawer panier non ouvert' };
}
"""


def _carrefour_context_url(data_dir: Path | None) -> str:
    from panier.drive import store_base_url

    store_url = None
    if data_dir is not None:
        household = load_active_household(data_dir)
        store_url = household.store_url_for("carrefour") if household else None
    if not store_url:
        store_url = store_base_url("carrefour")
    return store_url or "https://www.carrefour.fr"


def _carrefour_cart_remove_flow(
    browser: ManagedBrowserClient,
    store: str,
    lines: list[CartLine],
    *,
    dry_run: bool,
    data_dir: Path | None,
) -> BrowserCommandResult:
    """Retrait panier Carrefour dans le drawer de la page drive."""
    try:
        browser.checkpoint(f"before-live-cart-{store}-remove")
    except Exception:
        pass
    browser.navigate(_carrefour_context_url(data_dir))
    browser.console_eval(CARREFOUR_OPEN_CART_JS)
    line_results: list[dict] = []
    for line in lines:
        tokens = [
            token for token in normalize_name(line.product or line.item).split() if len(token) >= 3
        ]
        expression = f"({CARREFOUR_REMOVE_LINE_JS})({json.dumps({'tokens': tokens, 'dryRun': dry_run}, ensure_ascii=False)})"
        raw = browser.console_eval(expression).data
        value = _unwrap_browser_payload(raw)
        row = value if isinstance(value, dict) else {"raw": value}
        row.setdefault("catalog_found", row.get("found", False))
        line_results.append(row)
    return BrowserCommandResult(
        action="flow",
        data=_remove_payload_from_line_results(store, lines, line_results, dry_run=dry_run),
    )


def _intermarche_cart_remove_flow(
    browser: ManagedBrowserClient, store: str, lines: list[CartLine], *, dry_run: bool
) -> BrowserCommandResult:
    """Retrait panier Intermarché dans le drawer, faute de page /panier."""
    try:
        browser.checkpoint(f"before-live-cart-{store}-remove")
    except Exception:
        pass
    browser.navigate(INTERMARCHE_CART_PAGE)
    opened = _unwrap_browser_payload(browser.console_eval(INTERMARCHE_OPEN_CART_JS).data)
    if not isinstance(opened, dict) or not opened.get("open"):
        reason = opened.get("error") if isinstance(opened, dict) else None
        failed = [
            {
                "item": line.item,
                "product": line.product,
                "removable": False,
                "removed": False,
                "error": reason or "drawer panier non ouvert",
            }
            for line in lines
        ]
        return BrowserCommandResult(
            action="flow",
            data=_remove_payload_from_line_results(store, lines, failed, dry_run=dry_run),
        )
    line_results: list[dict] = []
    for line in lines:
        raw = browser.console_eval(_intermarche_cart_remove_expression(line, dry_run=dry_run)).data
        value = _unwrap_browser_payload(raw)
        line_results.append(value if isinstance(value, dict) else {"raw": value})
    return BrowserCommandResult(
        action="flow",
        data=_remove_payload_from_line_results(store, lines, line_results, dry_run=dry_run),
    )


def _remove_payload_from_line_results(
    store: str, lines: list[CartLine], line_results: list[dict], *, dry_run: bool
) -> dict:
    found = []
    removable = []
    removed = []
    for line, result in zip(lines, line_results, strict=False):
        entry = {
            "item": line.item,
            "product": line.product,
            "url": result.get("url") or line.url or line.search_url,
            "button_label": result.get("button_label") or "",
        }
        if result.get("error"):
            entry["error"] = result.get("error")
        if result.get("catalog_found"):
            found.append({**entry, "status": "catalog_found"})
        if result.get("removable"):
            removable.append({**entry, "status": "removable"})
        if result.get("removed"):
            removed.append({**entry, "status": "removed"})
    return {
        "ok": True,
        "store": store,
        "dryRun": dry_run,
        "catalog_found": found,
        "removable": removable,
        "removed": removed,
        "line_results": line_results,
        "message": (
            f"Dry-run {store}: lignes panier inspectées, aucun retrait exécuté."
            if dry_run
            else f"Live {store}: suppressions panier exécutées; aucun paiement/commande."
        ),
    }


def run_cart_remove_flow_for_store(
    store: str,
    lines: list[CartLine],
    *,
    profile: str,
    browser_command: str | None,
    dry_run: bool,
) -> BrowserCommandResult:
    browser = ManagedBrowserClient(
        command=browser_command,
        profile=managed_browser_profile_for_drive(profile, store),
        site=store,
    )
    if normalize_name(store) == "intermarche":
        return _intermarche_cart_remove_flow(browser, store, lines, dry_run=dry_run)
    if normalize_name(store) == "carrefour":
        return _carrefour_cart_remove_flow(browser, store, lines, dry_run=dry_run, data_dir=None)
    if normalize_name(store) == "superu":
        return _superu_cart_remove_flow(browser, store, lines, dry_run=dry_run)
    if dry_run:
        return browser.flow_run(
            cart_remove_flow_name_for_drive(store),
            params={
                "itemsB64": cart_items_b64_param(lines),
                "itemsJson": cart_items_json_param(lines),
                "dryRunB64": "dHJ1ZQ==",
            },
            max_side_effect_level="read_only",
        )
    line_results: list[dict] = []
    if not lines:
        return BrowserCommandResult(
            action="flow",
            data=_remove_payload_from_line_results(store, lines, [], dry_run=False),
        )
    try:
        browser.checkpoint(f"before-live-cart-{store}-remove")
    except Exception:
        pass
    for line in lines:
        target_urls = [url for url in [line.url, line.search_url] if url]
        if not target_urls:
            line_results.append(
                {
                    "item": line.item,
                    "product": line.product,
                    "catalog_found": False,
                    "removable": False,
                    "removed": False,
                    "error": "aucune URL produit/recherche disponible",
                }
            )
            continue
        fallback_result: dict | None = None
        for target_url in target_urls:
            browser.navigate(target_url)
            raw_result = _eval_browser_js(
                browser,
                _cart_remove_expression(store, line, dry_run=False),
                reopen_url=target_url,
            )
            value = _unwrap_browser_payload(raw_result)
            line_result = value if isinstance(value, dict) else {"raw": value}
            if (
                line_result.get("catalog_found")
                or line_result.get("removable")
                or line_result.get("removed")
            ):
                line_results.append(line_result)
                break
            fallback_result = line_result
        else:
            line_results.append(
                _maybe_agent_fallback(
                    store, line, fallback_result, profile, browser_command, action="remove"
                )
                or fallback_result
                or {"error": "aucun résultat navigateur"}
            )
    return BrowserCommandResult(
        action="flow",
        data=_remove_payload_from_line_results(store, lines, line_results, dry_run=False),
    )


def echo_cart_plan(grouped_lines: dict[str, list[CartLine]], *, action: str = "add") -> None:
    if action == "remove":
        title = "\nPaniers à retirer:"
        note = "offre collectée; présence/retrait panier à vérifier"
    else:
        title = "\nPaniers à préparer:"
        note = "offre collectée; disponibilité/ajout panier à vérifier"
    typer.echo(title)
    for store, lines in grouped_lines.items():
        typer.echo(f"- {store}:")
        for line in lines:
            typer.echo(f"  - {line.product} x{line.quantity} ({line.item}) — {note}")


def _unwrap_browser_payload(payload: object) -> dict:
    """Déplie une réponse `console_eval` : `result.value`, sinon `result`.

    Le wrapper renvoie deux formes : `{ok, success, result:{value:{…}}}` pour
    les flows, et `{ok, success, result:{…}}` sans clé `value` pour le statut
    panier. Lire `counts` au mauvais niveau affichait « Attendus: 0 » sur un
    panier non vide — donc un statut faux, pas une absence de données.
    """
    if not isinstance(payload, dict):
        return {}
    inner = payload.get("result")
    if isinstance(inner, dict):
        value = inner.get("value")
        if isinstance(value, dict):
            return value
        return inner
    value = payload.get("value")
    return value if isinstance(value, dict) else payload


def cart_flow_value(result: BrowserCommandResult) -> dict:
    """Extrait le payload métier retourné par un flow Managed Browser."""
    payload = result.data
    nested = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(nested, dict):
        return payload if isinstance(payload, dict) else {}
    steps = nested.get("results")
    if isinstance(steps, list) and steps:
        last = steps[-1]
        if isinstance(last, dict):
            step_result = last.get("result")
            if isinstance(step_result, dict) and isinstance(step_result.get("value"), dict):
                return step_result["value"]
    return nested


def _cart_result_counts(value: dict, action: str) -> dict[str, int]:
    raw_catalog = value.get("catalog_found")
    catalog_found: list = list(raw_catalog) if isinstance(raw_catalog, list) else []
    available_key, done_key = (
        ("removable", "removed") if action == "remove" else ("addable", "inserted")
    )
    raw_available = value.get(available_key)
    raw_done = value.get(done_key)
    available: list = list(raw_available) if isinstance(raw_available, list) else []
    done: list = list(raw_done) if isinstance(raw_done, list) else []
    return {"catalog_found": len(catalog_found), "available": len(available), "done": len(done)}


def echo_cart_flow_result(
    store: str, result: BrowserCommandResult, *, dry_run: bool, action: str = "add"
) -> None:
    value = cart_flow_value(result)
    suffix = "dry-run" if dry_run else "live"
    raw_catalog = value.get("catalog_found")
    catalog_found: list = list(raw_catalog) if isinstance(raw_catalog, list) else []
    if action == "remove":
        available_label = "Produits retirables/disponibles"
        done_label = "Produits effectivement retirés"
        available_key, done_key = "removable", "removed"
    else:
        available_label = "Produits ajoutables/disponibles"
        done_label = "Produits effectivement insérés"
        available_key, done_key = "addable", "inserted"
    raw_available = value.get(available_key)
    raw_done = value.get(done_key)
    available: list = list(raw_available) if isinstance(raw_available, list) else []
    done: list = list(raw_done) if isinstance(raw_done, list) else []
    typer.echo(f"Flow panier {store} exécuté ({suffix}).")
    typer.echo(f"  Produits trouvés/catalogue: {len(catalog_found)}")
    typer.echo(f"  {available_label}: {len(available)}")
    typer.echo(f"  {done_label}: {len(done)}")
    message = value.get("message")
    if message:
        typer.echo(f"  Note: {message}")
    raw_line_results = value.get("line_results")
    line_results: list = list(raw_line_results) if isinstance(raw_line_results, list) else []
    blocked = [
        entry for entry in line_results if isinstance(entry, dict) and entry.get("blocked_by")
    ]
    for entry in blocked:
        target = entry.get("item") or entry.get("product")
        reason = entry.get("error") or entry.get("blocked_by")
        typer.echo(f"  Blocage {target}: {reason}", err=True)
    for entry in line_results:
        if not isinstance(entry, dict) or not entry.get("already_in_cart"):
            continue
        target = entry.get("item") or entry.get("product")
        qty = entry.get("cart_quantity_after")
        typer.echo(f"  Déjà au panier {target}: quantité déjà {qty}, aucun ajout supplémentaire.")
    if value.get("requires_live_flow"):
        typer.echo(
            "  Attention: le clic réel d'ajout panier n'est pas encore "
            "appris/validé pour ce drive.",
            err=True,
        )


def _echo_login_hint_if_blocked(store: str, value: dict, profile: str) -> None:
    """Blocage `login_required` : dire où déclarer les identifiants."""
    raw = value.get("line_results")
    rows = raw if isinstance(raw, list) else []
    blockers = {
        row.get("blocked_by") for row in rows if isinstance(row, dict) and row.get("blocked_by")
    }
    mb_profile = managed_browser_profile_for_drive(profile, store)
    if "anti_bot_challenge" in blockers and "login_required" not in blockers:
        typer.echo(
            f"  → {store}: challenge anti-bot sur le profil {mb_profile}. "
            "Ouvre ce profil dans le Managed Browser et recharge la page pour le passer.",
            err=True,
        )
        return
    if "login_required" not in blockers:
        return
    typer.echo(
        f"  → {store}: session non connectée. Déclare les identifiants dans pass "
        f"(managed-browser/{mb_profile}/{normalize_name(store)}/username|password) "
        "puis connecte le profil Managed Browser.",
        err=True,
    )


def _persist_cart_run(
    data_dir: Path,
    *,
    action: str,
    dry_run: bool,
    grouped_lines: dict[str, list[CartLine]],
    results: dict[str, dict],
) -> Path:
    created_at = datetime.now(UTC).isoformat(timespec="seconds")
    run = CartRun(
        id=new_cart_run_id(),
        action=action,
        dry_run=dry_run,
        grouped_lines=grouped_lines,
        results=results,
        created_at=created_at,
    )
    return save_cart_run(data_dir, run)


def _cart_run_results_summary(run: CartRun) -> dict[str, int]:
    totals = {"stores": len(run.grouped_lines), "catalog_found": 0, "available": 0, "done": 0}
    for value in run.results.values():
        counts = _cart_result_counts(value, run.action)
        totals["catalog_found"] += counts["catalog_found"]
        totals["available"] += counts["available"]
        totals["done"] += counts["done"]
    return totals


def _run_cart_action(
    action: str,
    grouped_lines: dict[str, list[CartLine]],
    *,
    profile: str,
    browser_command: str | None,
    dry_run: bool,
    quiet: bool = False,
    data_dir: Path | None = None,
) -> dict[str, dict]:
    results: dict[str, dict] = {}
    for store, lines in grouped_lines.items():
        store_profile = _drive_profile(data_dir, store, profile) if data_dir else profile
        if action == "remove":
            result = run_cart_remove_flow_for_store(
                store,
                lines,
                profile=store_profile,
                browser_command=browser_command,
                dry_run=dry_run,
            )
        else:
            result = run_cart_flow_for_store(
                store,
                lines,
                profile=store_profile,
                browser_command=browser_command,
                dry_run=dry_run,
            )
        if not quiet:
            echo_cart_flow_result(store, result, dry_run=dry_run, action=action)
            _echo_login_hint_if_blocked(store, cart_flow_value(result), store_profile)
        results[store] = cart_flow_value(result)
    return results


# Redirections d'authentification rencontrées par les drives : Courses U part
# sur `moncompte.magasins-u.com/wamlogininter`, Leclerc sur `Connexion.aspx`.
_LOGIN_URL_RE = re.compile(
    r"wamlogininter|/login|Connexion\.aspx|EspaceClient-Login|/authentification",
    re.IGNORECASE,
)


def _carrefour_cart_status_via_drawer(
    browser: ManagedBrowserClient, store: str, lines: list[CartLine], data_dir: Path | None
) -> dict:
    """Carrefour : le panier est un drawer sur la page drive.

    On lit les libellés réels des boutons « Supprimer <produit> du panier » :
    c'est stable, alors que le parsing de lignes du drawer tombait parfois sur
    la page entière (60 « candidats » et 0 match malgré un article présent).
    """
    from panier.drive import store_base_url

    store_url = None
    if data_dir:
        household = load_active_household(data_dir)
        if household is not None:
            store_url = household.store_url_for(store)
    if not store_url:
        store_url = store_base_url(store)
    if not store_url:
        store_url = store_cart_url(store)
    if not store_url:
        raise typer.BadParameter(f"Drive non supporté pour lecture panier : {store}")

    nav = browser.navigate(store_url)
    landed = (getattr(nav, "data", None) or {}).get("url") or ""
    if _LOGIN_URL_RE.search(landed):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed or store_url,
            "blocked_by": "login_required",
            "message": "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        }

    opened = _unwrap_browser_payload(browser.console_eval(CARREFOUR_OPEN_CART_JS).data)
    if isinstance(opened, dict) and opened.get("login_required"):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed or store_url,
            "blocked_by": "login_required",
            "message": opened.get("error")
            or "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        }
    if not isinstance(opened, dict) or not opened.get("open"):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed or store_url,
            "blocked_by": "cart_unavailable",
            "message": (opened or {}).get("error", "drawer panier Carrefour non ouvert"),
            "counts": {
                "expected": len(lines),
                "actual_candidates": 0,
                "matched": 0,
                "unmatched_expected": len(lines),
            },
            "actual_lines": [],
            "expected_matches": [],
        }

    payload = _unwrap_browser_payload(browser.console_eval(CARREFOUR_CART_LABELS_JS).data)
    labels = payload.get("labels") if isinstance(payload, dict) else []
    texte_drawer = (payload or {}).get("drawer_text") if isinstance(payload, dict) else ""
    extra = {**minimum_depuis_texte(texte_drawer or ""), **total_depuis_texte(texte_drawer or "")}
    return _status_from_labels(
        store,
        lines,
        list(labels or []),
        landed or (payload or {}).get("url", ""),
        extra=extra,
    )


def run_cart_status_for_store(
    store: str,
    lines: list[CartLine],
    *,
    profile: str,
    browser_command: str | None,
    data_dir: Path | None = None,
) -> dict:
    resolved = _drive_profile(data_dir, store, profile) if data_dir else profile
    browser = ManagedBrowserClient(
        command=browser_command,
        profile=managed_browser_profile_for_drive(resolved, store),
        site=store,
    )
    normalized = normalize_name(store)
    if normalized == "carrefour":
        return _carrefour_cart_status_via_drawer(browser, store, lines, data_dir)
    if normalized == "intermarche":
        return _intermarche_cart_status(browser, store, lines)
    if normalized == "superu":
        return _superu_cart_status(browser, store, lines)

    cart_url = store_cart_url(store)
    if not cart_url:
        raise typer.BadParameter(f"Drive non supporté pour lecture panier : {store}")
    nav = browser.navigate(cart_url)
    landed = (getattr(nav, "data", None) or {}).get("url") or ""
    # Un panier qui redirige vers l'authentification n'est pas un panier vide :
    # annoncer « Attendus 1 / Matchés 0 » sur une page de login est un statut
    # faux, pas une absence de données (mesuré sur Courses U : /panier part sur
    # wamlogininter).
    if _LOGIN_URL_RE.search(landed) or _LOGIN_URL_RE.search(cart_url):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed or cart_url,
            "blocked_by": "login_required",
            "message": "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        }
    raw_result = browser.console_eval(cart_status_expression(store, lines)).data
    value = _unwrap_browser_payload(raw_result)
    return value if isinstance(value, dict) else {"raw": value}


def _doctor_collection_probe(browser: ManagedBrowserClient, store: str, url: str) -> dict:
    """Diagnostic de secours : panier non lisible, mais collecte peut-être OK.

    Un doctor qui répond « drive non supporté » alors que `drive collect`
    fonctionne envoie l'opérateur sur une fausse piste. On sonde donc le
    catalogue, seul chemin utilisé par `drive basket`.
    """
    from panier.drive import _extract_items_with_retry

    items = _extract_items_with_retry(browser, url, None)
    sample: list[str] = []
    for item in items:
        title = str(item.get("title", ""))[:80]
        if title and title not in sample:
            sample.append(title)
        if len(sample) == 5:
            break
    return {
        "ok": bool(items),
        "mode": "collection_probe",
        "store": store,
        "url": url,
        "blocked_by": None if items else "no_items",
        "message": (
            f"{len(items)} produit(s) extraits"
            if items
            else "aucun produit extrait (anti-bot ou sélecteurs à revoir)"
        ),
        "items": len(items),
        "sample": sample,
    }


INTERMARCHE_CART_PAGE = "https://www.intermarche.com/"

INTERMARCHE_OPEN_CART_JS = r"""
async () => {
  const normText = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, ' ')
    .replace(/\s+/g, ' ')
    .toLowerCase();
  // Visiteur anonyme : le header affiche le bouton « S’inscrire » (et « Compte »
  // sans nom ni déconnexion). Sans ce test, la page d'accueil publique passait
  // pour une session connectée et son panier vide était lu comme un vrai panier.
  const controlsText = () => Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .map((e) => [e.innerText || e.textContent || '', e.getAttribute('aria-label') || ''].join(' '))
    .join(' ');
  const pageText = () => normText([document.title || '', document.body?.innerText || '', controlsText()].join(' '));
  const accountState = () => {
    const text = pageText();
    const signupCta = /\bs['’]inscrire\b/.test(text);
    const loggedInHint = /\bbonjour\s+[a-z][a-z' -]{1,30}|\b(me |se )?deconnect(er|ez|ion)\b/.test(text);
    return { loggedOut: signupCta && !loggedInHint, loggedIn: loggedInHint };
  };
  const loginRequired = () => ({
    open: false,
    login_required: true,
    error: "session non connectée : le panier réel n'est pas lisible (Intermarché)",
  });
  const drawer = () => document.querySelector('dialog#mini-cart-id');
  const findBtn = () => Array.from(document.querySelectorAll('button,[role=button]'))
    .find((b) => (b.getAttribute('aria-label') || '').trim() === 'Panier');
  const waitFor = async (fn, tries) => {
    for (let i = 0; i < tries; i += 1) {
      const value = fn();
      if (value) return value;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    return null;
  };
  if (drawer()?.hasAttribute('open')) return { open: true, already: true };
  // La page est hydratée en JS : cliquer avant les listeners ne fait rien, et
  // le header compte peut apparaître après le bouton Panier. On attend les deux.
  const signal = await waitFor(() => {
    const account = accountState();
    if (account.loggedOut) return 'logged_out';
    if (findBtn() && account.loggedIn) return 'ready';
    return null;
  }, 32);
  if (signal === 'logged_out') return loginRequired();
  let btn = findBtn();
  if (!btn) btn = await waitFor(findBtn, 32);
  if (!btn) return { open: false, error: 'bouton Panier introuvable' };
  for (let attempt = 0; attempt < 3; attempt += 1) {
    btn.click();
    const opened = await waitFor(() => drawer()?.hasAttribute('open'), 12);
    if (opened) {
      if (accountState().loggedOut) return loginRequired();
      return { open: true, already: false };
    }
    btn = findBtn() || btn;
  }
  return { open: false, error: 'drawer panier non ouvert' };
}
"""


def _intermarche_cart_status(
    browser: ManagedBrowserClient, store: str, lines: list[CartLine]
) -> dict:
    """Intermarché : le panier est un drawer, il n'existe pas d'URL /panier.

    On ouvre la page d'accueil, on clique le bouton « Panier » de l'en-tête, puis
    on lit les lignes du drawer. Sans ouverture réussie, on renvoie un statut
    explicite (`cart_unavailable`) au lieu de compter 0 article.
    """
    nav = browser.navigate(INTERMARCHE_CART_PAGE)
    landed = (getattr(nav, "data", None) or {}).get("url") or INTERMARCHE_CART_PAGE
    opened = _unwrap_browser_payload(browser.console_eval(INTERMARCHE_OPEN_CART_JS).data)
    if isinstance(opened, dict) and opened.get("login_required"):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed,
            "blocked_by": "login_required",
            "message": opened.get("error")
            or "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        }
    if not isinstance(opened, dict) or not opened.get("open"):
        reason = opened.get("error") if isinstance(opened, dict) else None
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed,
            "blocked_by": "cart_unavailable",
            "message": reason or "drawer panier Intermarché non ouvert",
            "counts": {
                "expected": len(lines),
                "actual_candidates": 0,
                "matched": 0,
                "unmatched_expected": len(lines),
            },
            "actual_lines": [],
            "expected_matches": [],
        }
    raw = browser.console_eval(cart_status_expression(store, lines)).data
    value = _unwrap_browser_payload(raw)
    return value if isinstance(value, dict) else {"raw": value}


SUPERU_CART_LABELS_JS = r"""
async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const normText = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, ' ')
    .replace(/\s+/g, ' ')
    .toLowerCase();
  // « Se connecter » est un bouton du header dont innerText n'expose pas
  // toujours le libellé : on lit aussi le texte/aria-label des contrôles.
  const controlsText = () => Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .map((e) => [e.innerText || e.textContent || '', e.getAttribute('aria-label') || ''].join(' '))
    .join(' ');
  const pageText = () => normText([document.title || '', document.body?.innerText || '', controlsText()].join(' '));
  const state = () => {
    const text = pageText();
    const loginCta = /\b(me connecter|se connecter|connectez-vous|identifiez-vous|s['’]identifier|creer (mon|un) compte)\b/.test(text);
    const loggedInHint = /\bbonjour\s+[a-z][a-z' -]{1,30}|\b(me |se )?deconnect(er|ez|ion)\b/.test(text);
    const labels = Array.from(document.querySelectorAll('button[aria-label^="Retirer une quantité de"]'))
      .map((b) => (b.getAttribute('aria-label') || '').replace(/^Retirer une quantité de\s*/i, '').trim())
      .filter(Boolean);
    return { url: location.href, login_required: loginCta && !loggedInHint, labels };
  };
  // Hydratation JS : attendre que le header (compte) ou les lignes panier
  // soient rendus avant de conclure, sinon la page vide passait pour connectée.
  for (let i = 0; i < 24; i += 1) {
    const current = state();
    if (current.login_required || current.labels.length > 0) return current;
    const text = pageText();
    if (/\bbonjour\s+[a-z]|\b(me |se )?deconnect/.test(text)) return current;
    if (i === 23) return current;
    await sleep(250);
  }
  return state();
}
"""

CARREFOUR_CART_LABELS_JS = r"""
() => {
  const drawer = document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]');
  const texte = (node) => (node?.innerText || node?.textContent || '').replace(/\s+/g, ' ').trim();
  return {
    url: location.href,
    labels: Array.from(document.querySelectorAll('button[aria-label]'))
      .map((b) => (b.getAttribute('aria-label') || ''))
      .filter((label) => /^Supprimer .+ du panier$/i.test(label))
      .map((label) => label.replace(/^Supprimer\s+/i, '').replace(/\s+du panier$/i, '').trim())
      .filter(Boolean),
    // Texte du drawer : porte le minimum de commande (« Plus que 12,00 €
    // pour compléter la commande ») et le sous-total. Sans lui, le minimum
    // restait déclaré à 0 et le classement « moins cher » était faux.
    drawer_text: texte(drawer).slice(0, 1600),
  };
}
"""

SUPERU_REMOVE_LINE_JS = r"""
async ({ tokens, dryRun }) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const rows = () => Array.from(document.querySelectorAll('.cart-row, [class*="cart-row"], [class*="product-tile"]'));
  const matchRow = () => rows().find((row) => {
    const dec = row.querySelector('button[aria-label^="Retirer une quantité de"]');
    const text = norm((dec?.getAttribute('aria-label') || '') + ' ' + (row.innerText || ''));
    return tokens.length > 0 && tokens.every((token) => text.includes(token));
  });
  const row = matchRow();
  if (!row) return { found: false, removable: false, removed: false, error: 'ligne introuvable' };
  // Le bouton « Supprimer le produit » retire la ligne ; décrémenter la
  // quantité ne persiste pas sur /panier (mesuré : 2 clics = ligne toujours là).
  const del = Array.from(row.querySelectorAll('button, a, [role=button], span'))
    .find((el) => /supprimer le produit/i.test((el.innerText || '').trim())
      || /supprimer le produit/i.test(el.getAttribute('aria-label') || ''));
  if (!del) return { found: true, removable: false, removed: false, error: 'bouton supprimer introuvable' };
  if (dryRun) return { found: true, removable: true, removed: false, clicks: 0 };
  const target = del.closest('button, a, [role=button]') || del;
  target.click();
  await sleep(2500);
  rows().forEach(() => {});
  const still = matchRow();
  return { found: true, removable: true, removed: !still, clicks: 1, error: null };
}
"""


def total_depuis_texte(texte: str) -> dict:
    """Total du panier affiché par le drawer Carrefour.

    « Voir mon panier 3,70 € » ou « Total à payer : 3,70 € ». Rend
    `{"total_eur": 3.7}` ou `{"total_eur": None}` — jamais 0 par défaut.
    """
    import re

    t = " ".join(str(texte or "").split())
    for motif in (
        r"voir mon panier\s*(\d+[.,]\d{2})\s*€",
        r"total\s*(?:à\s*)?payer\s*:?\s*(\d+[.,]\d{2})\s*€",
        r"sous-total\s*(\d+[.,]\d{2})\s*€",
    ):
        m = re.search(motif, t, re.IGNORECASE)
        if m:
            return {"total_eur": float(m.group(1).replace(",", "."))}
    return {"total_eur": None}


def minimum_depuis_texte(texte: str) -> dict:
    """Minimum de commande déduit du drawer Carrefour.

    « Plus que 12,00 € pour compléter la commande » + « Sous-total 3,00 € »
    ⇒ minimum 15,00 €. Rend `{min_order_eur, subtotal_eur}` ou des `None`.
    """
    import re

    t = " ".join(str(texte or "").split())
    sous = re.search(r"sous-total\s*(\d+[.,]\d{2})\s*€", t, re.IGNORECASE)
    reste = re.search(r"plus que\s*(\d+[.,]\d{2})\s*€\s*pour compl[ée]ter", t, re.IGNORECASE)
    if not sous or not reste:
        return {"min_order_eur": None, "subtotal_eur": None}
    sous_num = float(sous.group(1).replace(",", "."))
    reste_num = float(reste.group(1).replace(",", "."))
    return {
        "min_order_eur": round(sous_num + reste_num, 2),
        "subtotal_eur": sous_num,
    }


def _status_from_labels(
    store: str,
    lines: list[CartLine],
    labels: list[str],
    url: str,
    blocked_by: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Statut panier à partir des libellés d'articles réellement présents."""
    actual_lines = [{"text": label[:280], "quantity": None} for label in labels]
    expected_matches: list[dict] = []
    for index, line in enumerate(lines):
        wanted = [t for t in normalize_name(line.product or line.item).split() if len(t) >= 3]
        best: tuple[float, int | None, list[str]] = (0.0, None, [])
        for label_index, label in enumerate(labels):
            text = normalize_name(label)
            hits = [token for token in wanted if token in text]
            score = len(hits) / len(wanted) if wanted else 0.0
            if score > best[0]:
                best = (score, label_index, hits)
        score, actual_index, hits = best
        confidence = "none" if score == 0 else "high" if score >= 0.75 else "low"
        expected_matches.append(
            {
                "expected_index": index,
                "item": line.item,
                "product": line.product,
                "expected_quantity": line.quantity,
                "matched": score > 0,
                "confidence": confidence,
                "actual_index": actual_index if score > 0 else None,
                "actual_quantity": None,
                "matched_tokens": hits,
            }
        )
    matched = sum(1 for match in expected_matches if match["matched"])
    return {
        "ok": blocked_by is None,
        "mode": "read_only_cart_status",
        "store": store,
        "url": url,
        "blocked_by": blocked_by,
        "counts": {
            "expected": len(lines),
            "actual_candidates": len(actual_lines),
            "matched": matched,
            "unmatched_expected": len(lines) - matched,
        },
        "actual_lines": actual_lines,
        "expected_matches": expected_matches,
        **(extra or {}),
    }


def _superu_cart_status(browser: ManagedBrowserClient, store: str, lines: list[CartLine]) -> dict:
    nav = browser.navigate("https://www.coursesu.com/panier")
    landed = (getattr(nav, "data", None) or {}).get("url") or ""
    if _LOGIN_URL_RE.search(landed):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed,
            "blocked_by": "login_required",
            "message": "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        }
    payload = _unwrap_browser_payload(browser.console_eval(SUPERU_CART_LABELS_JS).data)
    if isinstance(payload, dict) and payload.get("login_required"):
        return {
            "ok": False,
            "mode": "read_only_cart_status",
            "store": store,
            "url": landed or payload.get("url", ""),
            "blocked_by": "login_required",
            "message": "session non connectée : le panier réel n'est pas lisible",
            "counts": {},
            "actual_lines": [],
            "expected_matches": [],
        }
    labels = payload.get("labels") if isinstance(payload, dict) else []
    return _status_from_labels(store, lines, list(labels or []), landed or payload.get("url", ""))


def _superu_cart_remove_flow(
    browser: ManagedBrowserClient, store: str, lines: list[CartLine], *, dry_run: bool
) -> BrowserCommandResult:
    try:
        browser.checkpoint(f"before-live-cart-{store}-remove")
    except Exception:
        pass
    browser.navigate("https://www.coursesu.com/panier")
    line_results: list[dict] = []
    for line in lines:
        tokens = [t for t in normalize_name(line.product or line.item).split() if len(t) >= 3]
        expression = (
            f"({SUPERU_REMOVE_LINE_JS})"
            f"({json.dumps({'tokens': tokens, 'dryRun': dry_run}, ensure_ascii=False)})"
        )
        raw = browser.console_eval(expression).data
        value = _unwrap_browser_payload(raw)
        row = value if isinstance(value, dict) else {"raw": value}
        row.setdefault("catalog_found", row.get("found", False))
        line_results.append(row)
    return BrowserCommandResult(
        action="flow",
        data=_remove_payload_from_line_results(store, lines, line_results, dry_run=dry_run),
    )


def _echo_cart_status(store: str, status: dict) -> None:
    raw_counts = status.get("counts")
    counts: dict = raw_counts if isinstance(raw_counts, dict) else {}
    typer.echo(f"État panier {store} (read-only).")
    typer.echo(f"  URL: {status.get('url', '')}")
    blocked = status.get("blocked_by")
    if blocked:
        # Des compteurs à 0 sur une page de login/erreur ne sont pas un panier
        # vide : les afficher serait un statut faux.
        reason = status.get("message") or blocked
        typer.echo(f"  Panier réel illisible: {reason} ({blocked})", err=True)
        return
    typer.echo(f"  Attendus: {counts.get('expected', 0)}")
    typer.echo(f"  Candidats panier: {counts.get('actual_candidates', 0)}")
    typer.echo(f"  Matchés: {counts.get('matched', 0)}")


def _echo_cart_sync_diff(store: str, diff: dict) -> None:
    raw_summary = diff.get("summary")
    summary: dict = raw_summary if isinstance(raw_summary, dict) else {}
    typer.echo(f"Diff sync panier {store} (dry-run).")
    typer.echo(f"  À garder: {summary.get('unchanged_count', 0)}")
    typer.echo(f"  À ajouter: {summary.get('to_add_count', 0)}")
    typer.echo(f"  À retirer: {summary.get('to_remove_count', 0)}")
    typer.echo(f"  Quantités à corriger: {summary.get('to_update_quantity_count', 0)}")
    typer.echo(f"  Ambigus: {summary.get('ambiguous_count', 0)}")
    if diff.get("safe_to_apply"):
        typer.echo("  Application sûre: oui")
    else:
        typer.echo("  Application sûre: non")
        raw_errors = diff.get("errors")
        errors: list = raw_errors if isinstance(raw_errors, list) else []
        blockers = [str(err) for err in errors if err]
        if blockers:
            typer.echo(f"  Blocage: {', '.join(blockers)}")
        if summary.get("ambiguous_count", 0):
            typer.echo("  Résolution requise: correspondances ambiguës à confirmer")


def _store_worker(
    items: list[ShoppingItem],
    drives_profile: str,
    browser_command: str | None,
    max_results: int,
    catalog: ProductCatalog | None,
    bucket: dict[str, list[StoreOffer]] | None = None,
    data_dir: Path | None = None,
) -> Callable[[str], list[StoreOffer]]:
    """Worker d'un store : client isolé (profil par store) + collecte séquentielle.

    Si `bucket` est fourni, les offres du store y sont déposées (dict thread-safe
    pour une écriture par clé unique) afin de ventiler le résultat agrégé.
    """

    def worker(drive: str) -> list[StoreOffer]:
        base_profile = (
            _drive_profile(data_dir, drive, drives_profile) if data_dir else drives_profile
        )
        resolved_profile = managed_browser_profile_for_drive(base_profile, drive)
        browser = ManagedBrowserClient(
            command=browser_command, profile=resolved_profile, site=drive
        )
        offers = _collect_drive_offers_with_optional_catalog(
            items, drive, browser, max_results=max_results, catalog=catalog
        )
        if bucket is not None:
            bucket[drive] = list(offers)
        return list(offers)

    return worker


def _echo_collect_status(
    drive: str,
    status: CollectStatus,
    offer_count: int,
    error: str | None,
    timeout_seconds: float,
) -> None:
    if status == "ok":
        typer.echo(f"Collecte {drive}: {offer_count} offres")
        return
    if status == "empty":
        typer.echo(
            f"Avertissement {drive}: 0 offre extraite (page vide, mur de "
            "consentement ou structure changée); drive considéré en échec.",
            err=True,
        )
        return
    if status == "timeout":
        typer.echo(
            f"Avertissement timeout {drive}: cycle de collecte > {timeout_seconds:g}s; "
            "collecte ignorée pour ce drive.",
            err=True,
        )
        return
    typer.echo(
        f"Avertissement Managed Browser {drive}: {error}; collecte ignorée pour ce drive.",
        err=True,
    )


def _record_history(data_dir: Path, drive: str, collected: list[StoreOffer]) -> None:
    """Alimente l'historique SQLite ; un échec local n'interrompt jamais la collecte."""
    try:
        record_offers(data_dir, drive, collected, known_brands=known_brand_names(data_dir))
    except Exception as exc:
        typer.echo(f"Avertissement historique {drive}: {exc}", err=True)


def echo_price_history_block(
    recommendation_items: dict[str, StoreOffer],
    data_dir: Path,
    *,
    enabled: bool,
) -> None:
    """Bloc strictement informatif : n'influence jamais la recommandation."""
    if not enabled or not history_db_path(data_dir).exists():
        return
    block = price_history_payload(
        data_dir,
        [offer.item for offer in recommendation_items.values()],
        offers=recommendation_items,
    )
    if not block:
        return
    typer.echo("\nHistorique prix (informatif):")
    for name in sorted(block):
        info = block[name]
        delta = f"{info['delta_pct']:+.1f} %" if info["delta_pct"] is not None else "n/a"
        promo = "candidat promo" if info["is_promo_candidate"] else "pas une promo"
        typer.echo(
            f"- {name}: dernier {info['last_price']:.2f} € ({delta} vs moyenne; "
            f"{info['observations']} obs.) — {promo}"
        )


def _enrich_collect_output_with_history(
    output: Path,
    recommendation_items: dict[str, StoreOffer],
    data_dir: Path,
) -> None:
    """Ajoute le bloc price_history au payload déjà écrit (--collect-output)."""
    try:
        payload = yaml.safe_load(output.read_text(encoding="utf-8")) or {}
        block = price_history_payload(
            data_dir, [offer.item for offer in recommendation_items.values()]
        )
        if block:
            payload["price_history"] = block
            output.write_text(
                yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
    except Exception as exc:
        typer.echo(f"Avertissement historique (payload): {exc}", err=True)


def collect_offers_for_drives(
    items: list[ShoppingItem],
    drives: list[str],
    *,
    profile: str,
    browser_command: str | None,
    max_results: int,
    catalog: ProductCatalog | None = None,
    data_dir: Path | None = None,
) -> tuple[list[StoreOffer], bool]:
    """Collecte parallélisée entre stores (un worker par store), sans cache."""
    unique_drives = dedupe_drives(drives)
    timeout_seconds = resolve_collect_timeout_seconds()
    bucket: dict[str, list[StoreOffer]] = {}
    worker = _store_worker(
        items, profile, browser_command, max_results, catalog, bucket, data_dir=data_dir
    )
    _, statuses, errors = collect_offers_parallel(unique_drives, worker)
    aggregated: list[StoreOffer] = []
    for drive in unique_drives:
        status = statuses.get(drive, "timeout")
        offers_of_drive = bucket.get(drive, [])
        aggregated.extend(offers_of_drive)
        _echo_collect_status(
            drive, status, len(offers_of_drive), errors.get(drive), timeout_seconds
        )
    return aggregated, any(status != "ok" for status in statuses.values())


def collect_offers_with_cache(
    items: list[ShoppingItem],
    drives: list[str],
    *,
    profile: str,
    browser_command: str | None,
    max_results: int,
    catalog: ProductCatalog | None,
    data_dir: Path | None = None,
    use_cache: bool = True,
    ttl_hours: float | None = None,
    timeout_seconds: float | None = None,
) -> tuple[list[StoreOffer], bool, dict[str, dict]]:
    """Cycle complet : cache offres (TTL) puis collecte parallèle des manquants.

    - cache hit frais : zéro requête réseau pour ce store ;
    - entrée stale : tentative de recollecte, repli sur l'entrée stale si échec ;
    - chaque collecte réussie (même partielle) réécrit le cache du store.

    Retourne (offres agrégées dans l'ordre demandé, échec présent, rapport
    par store {source, count, age_s, stale}).
    """
    unique_drives = dedupe_drives(drives)
    effective_ttl = resolve_cache_ttl_hours(ttl_hours)
    effective_timeout = resolve_collect_timeout_seconds(timeout_seconds)
    now = datetime.now(UTC)
    report: dict[str, dict] = {}
    fresh_cache_offers: dict[str, list[StoreOffer]] = {}
    stale_entries: dict[str, OffersCacheEntry] = {}
    pending: list[str] = []

    for drive in unique_drives:
        entry = (
            load_cached_entry(offers_cache_path(data_dir, drive, items))
            if use_cache and data_dir is not None
            else None
        )
        if entry is None or not entry.offers:
            pending.append(drive)
            continue
        age_s = entry_age_seconds(entry, now=now)
        if age_s < effective_ttl * 3600:
            fresh_cache_offers[drive] = list(entry.offers)
            report[drive] = {
                "source": "cache",
                "count": len(entry.offers),
                "age_s": age_s,
                "stale": False,
            }
        else:
            stale_entries[drive] = entry
            pending.append(drive)

    bucket: dict[str, list[StoreOffer]] = {}
    worker = _store_worker(
        items, profile, browser_command, max_results, catalog, bucket, data_dir=data_dir
    )
    _, statuses, errors = collect_offers_parallel(pending, worker, timeout_seconds=timeout_seconds)

    aggregated: list[StoreOffer] = []
    had_failure = False
    for drive in unique_drives:
        if drive in fresh_cache_offers:
            cached = fresh_cache_offers[drive]
            aggregated.extend(cached)
            info = report[drive]
            typer.echo(cache_report_line(drive, info["count"], age_s=info["age_s"], stale=False))
            continue
        status = statuses.get(drive, "timeout")
        collected = bucket.get(drive, [])
        if status == "ok":
            aggregated.extend(collected)
            typer.echo(f"Collecte {drive}: {len(collected)} offres")
            if data_dir is not None and use_cache and collected:
                save_offers_cache(data_dir, drive, items, collected, ttl_hours=effective_ttl)
                report[drive] = {
                    "source": "collected",
                    "count": len(collected),
                    "age_s": 0.0,
                    "stale": False,
                }
            else:
                report[drive] = {
                    "source": "collected",
                    "count": len(collected),
                    "age_s": None,
                    "stale": False,
                }
            if data_dir is not None and collected:
                _record_history(data_dir, drive, collected)
            continue

        had_failure = True
        entry = stale_entries.get(drive)
        if entry is not None and entry.offers:
            entry_offers = list(entry.offers)
            age_s = entry_age_seconds(entry, now=now)
            reason = errors.get(drive) or ("0 offre extraite" if status == "empty" else status)
            typer.echo(
                f"Avertissement {drive}: recollecte impossible ({reason}); "
                "usage des offres en cache au-delà du TTL.",
                err=True,
            )
            aggregated.extend(entry_offers)
            report[drive] = {
                "source": "cache_stale",
                "count": len(entry_offers),
                "age_s": age_s,
                "stale": True,
            }
            typer.echo(cache_report_line(drive, len(entry_offers), age_s=age_s, stale=True))
            continue
        report[drive] = {"source": str(status), "count": 0, "age_s": None, "stale": False}
        _echo_collect_status(drive, status, 0, errors.get(drive), effective_timeout)

    return aggregated, had_failure, report


def _collect_drive_offers_with_optional_catalog(
    items: list[ShoppingItem],
    drive: str,
    browser: ManagedBrowserClient,
    *,
    max_results: int,
    catalog: ProductCatalog | None,
) -> list[StoreOffer]:
    # Tests and callers may monkeypatch collect_drive_offers with the historical
    # signature. Keep that backward-compatible while passing catalog to the real
    # implementation when supported.
    if "catalog" in inspect.signature(collect_drive_offers).parameters:
        return collect_drive_offers(items, drive, browser, max_results=max_results, catalog=catalog)
    return collect_drive_offers(items, drive, browser, max_results=max_results)


def parse_recipe_ingredient(value: str) -> Ingredient:
    parts = [part.strip() for part in value.split(":")]
    if not parts or not parts[0]:
        raise typer.BadParameter("Ingrédient invalide. Format: nom[:quantité[:unité]]")
    name = parts[0]
    quantity = None
    unit = None
    if len(parts) >= 2 and parts[1]:
        quantity = float(parts[1].replace(",", "."))
    if len(parts) >= 3 and parts[2]:
        unit = parts[2]
    if len(parts) > 3:
        raise typer.BadParameter("Ingrédient invalide. Format: nom[:quantité[:unité]]")
    return Ingredient(name=name, quantity=quantity, unit=unit)


def shopping_items_for_recipes(
    recipes: list[Recipe], pantry: Pantry | None = None
) -> list[ShoppingItem]:
    items = consolidate_ingredients(recipes)
    if pantry is not None:
        return subtract_pantry(items, pantry)
    return items


def echo_recipe_selection(recipes: list[Recipe], *, show_balance: bool = False) -> None:
    typer.echo("Recettes:")
    for recipe in recipes:
        suffix = ""
        if show_balance:
            score = score_recipe_balance(recipe)
            suffix = f" — équilibre {score.score}/100 ({score.verdict})"
        typer.echo(f"- {recipe.name}{suffix}")


def format_balance_score(score: BalanceScore) -> str:
    positives = ", ".join(score.positives) if score.positives else "aucun signal positif"
    penalties = ", ".join(score.penalties) if score.penalties else "aucune pénalité"
    return f"Équilibre: {score.score}/100 ({score.verdict})\n+ {positives}\n- {penalties}"


def echo_items(title: str, items: list[ShoppingItem]) -> None:
    typer.echo(title)
    if not items:
        typer.echo("- rien")
        return
    for item in items:
        typer.echo(f"- {format_item(item)}")


def format_item(item: ShoppingItem) -> str:
    quantity = f" {item.quantity:g}" if item.quantity is not None else ""
    unit = f" {item.unit}" if item.unit else ""
    return f"{item.name}{quantity}{unit}"


def echo_basket_options(
    items: list[ShoppingItem],
    offers: list[StoreOffer],
    *,
    max_stores: int,
    compare_by: CompareBy,
    brand_preferences: BrandPreferences | None = None,
) -> None:
    options = compare_basket_options(
        items,
        offers,
        max_stores=max_stores,
        compare_by=compare_by,
        brand_preferences=brand_preferences,
    )
    if not options:
        return

    typer.echo("\nComparatif paniers:")
    for option in options:
        label = " + ".join(option.stores)
        if len(option.stores) == 1:
            label = f"Tout {label}"
        else:
            label = f"Hybride {label}"
        if option.total is None:
            partial_total = sum(float(offer.price) for offer in option.by_item.values())
            typer.echo(
                f"- {label}: incomplet ({partial_total:.2f} € partiel; manque: "
                f"{', '.join(option.missing_items)})"
            )
        else:
            typer.echo(f"- {label}: {option.total:.2f} €")


def echo_recommendation(
    items: list[ShoppingItem],
    recommendation_items: dict[str, StoreOffer],
    mode: PriceMode,
    stores: tuple[str, ...],
    total: float,
    savings_vs_best_single: float,
    reason: str,
    compare_by: CompareBy = "price",
) -> None:
    typer.echo("\nRecommandation achat:")
    if len(stores) > 1:
        typer.echo("Type: panier hybride — commander dans plusieurs drives")
    else:
        typer.echo("Type: panier simple — commander dans un seul drive")
    typer.echo(f"Mode: {mode}")
    typer.echo(f"Drives: {', '.join(stores)}")
    typer.echo(f"Total: {total:.2f} €")
    if savings_vs_best_single:
        typer.echo(f"Économie vs meilleur panier simple: {savings_vs_best_single:.2f} €")
    typer.echo(f"Raison: {reason}")
    typer.echo("\nDétail achat:")
    items_by_name = {item.name: item for item in items}
    for item_name, offer in recommendation_items.items():
        requested = format_item(items_by_name[item_name])
        typer.echo(
            f"- {requested}: {offer.product} — {offer.store} — "
            f"{format_offer_price(offer, items_by_name[item_name], compare_by)} "
            f"({offer.confidence})"
        )


def format_offer_price(
    offer: StoreOffer, item: ShoppingItem | None = None, compare_by: CompareBy = "price"
) -> str:
    price = f"{offer.price:.2f} €"
    if compare_by == "unit_price" and offer.unit_price is not None:
        return f"{price}; {offer.unit_price:.2f} €/{unit_price_label(item)}"
    return price


def explain_offer_lines(
    item: ShoppingItem,
    offer: StoreOffer,
    *,
    compare_by: CompareBy,
    brand_preferences: BrandPreferences,
    substitutions: SubstitutionCatalog,
) -> list[str]:
    chosen = best_offer_for_item(item, [offer], compare_by=compare_by)
    brand_action = brand_preferences.action_for_offer(offer)
    substitute_source = next(
        (
            rule.item
            for rule in substitutions.rules
            if normalize_name(offer.item) in rule.substitutes
            and normalize_name(item.name) == rule.item
        ),
        None,
    )
    lines = [
        f"Article demandé: {format_item(item)}",
        f"Offre: {offer.product}",
        f"Drive: {offer.store}",
        f"Prix: {format_offer_price(offer, item, compare_by)}",
        f"Confiance: {offer.confidence}",
    ]
    if chosen is not None:
        lines.append(f"Score matching: {chosen.score:.2f} ({chosen.reason})")
    lines.append(f"Préférence marque: {brand_action.value}")
    if substitute_source:
        lines.append(f"Substitution: {substitute_source} -> {offer.item}")
    else:
        lines.append("Substitution: non")
    lines.append("Décision: déterministe locale, aucun appel LLM")
    return lines


def unit_price_label(item: ShoppingItem | None) -> str:
    if item is None or item.unit is None:
        return "kg/L"
    unit = normalize_name(item.unit)
    if unit in {"l", "litre", "litres", "ml", "cl"}:
        return "L"
    if unit in {"g", "kg", "gramme", "grammes"}:
        return "kg"
    return "unité"


def normalize_compare_by(value: str) -> CompareBy:
    normalized = normalize_name(value).replace("-", "_")
    if normalized in {"unit_price", "prix_unitaire", "prix_quantite", "kg", "l"}:
        return "unit_price"
    if normalized == "price":
        return "price"
    raise typer.BadParameter("compare-by doit être 'price' ou 'unit-price'")


def normalize_output_format(value: str) -> str:
    normalized = normalize_name(value)
    if normalized not in {"text", "json"}:
        raise typer.BadParameter("format doit être 'text' ou 'json'")
    return normalized


def echo_json(payload: dict) -> None:
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


_cli_no_llm = False


def _history_since(value: str | None) -> datetime | None:
    try:
        return parse_since(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@history_app.command("show")
def history_show(
    ingredient: Annotated[str, typer.Argument(help="Nom canonique d'ingrédient")],
    store: Annotated[str | None, typer.Option("--store")] = None,
    since: Annotated[str | None, typer.Option("--since", help="Ex: 7d, 24h, date ISO")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    cutoff = _history_since(since)
    points = offers_for_item(data_dir, ingredient, store=store, since=cutoff)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "ingredient": normalize_name(ingredient),
                "points": [_dc_asdict(point) for point in points],
            }
        )
        return
    if not points:
        typer.echo(f"Aucun historique pour {normalize_name(ingredient)}")
        return
    for point in points:
        price = f"{point.price:.2f} €"
        unit_price = f" ({point.unit_price:.2f} €/kg-L)" if point.unit_price else ""
        brand = f" [{point.brand}]" if point.brand else ""
        typer.echo(
            f"- {point.collected_at} {point.store}: {point.product_title}{brand}"
            f" — {price}{unit_price}"
        )


@history_app.command("trend")
def history_trend(
    ingredient: Annotated[str, typer.Argument(help="Nom canonique d'ingrédient")],
    store: Annotated[str | None, typer.Option("--store")] = None,
    since: Annotated[str | None, typer.Option("--since", help="Ex: 7d, 24h, date ISO")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    cutoff = _history_since(since)
    trend = trend_for_item(data_dir, ingredient, store=store, since=cutoff)
    if trend is None:
        if normalize_output_format(output_format) == "json":
            echo_json({"canonical_name": normalize_name(ingredient), "observations": 0})
            return
        typer.echo(f"Aucun historique pour {normalize_name(ingredient)}")
        return
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "canonical_name": trend.canonical_name,
                "store": trend.store,
                "observations": trend.observations,
                "min_price": trend.min_price,
                "mean_price": round(trend.mean_price, 4),
                "median_price": round(trend.median_price, 4),
                "price_basis": trend.price_basis,
                "median_price_raw": round(trend.median_price_raw, 4),
                "normalized_observations": trend.normalized_observations,
                "last_price": trend.last_price,
                "last_collected_at": trend.last_collected_at,
                "delta_pct": (round(trend.delta_pct, 2) if trend.delta_pct is not None else None),
                "is_promo_candidate": trend.is_promo_candidate,
            }
        )
        return
    typer.echo(f"Tendance {trend.canonical_name} ({trend.store}):")
    typer.echo(f"  Observations: {trend.observations}")
    typer.echo(f"  Min: {trend.min_price:.2f} €")
    typer.echo(f"  Moyenne: {trend.mean_price:.2f} €")
    typer.echo(f"  Médiane: {trend.median_price:.2f} € [{trend.price_basis}]")
    typer.echo(f"  Dernier: {trend.last_price:.2f} € ({trend.last_collected_at})")
    if trend.delta_pct is not None:
        typer.echo(f"  Variation dernier vs moyenne: {trend.delta_pct:+.1f} %")
    verdict = "candidat promo" if trend.is_promo_candidate else "pas une promo"
    typer.echo(f"  Candidat promo: {'oui' if trend.is_promo_candidate else 'non'} ({verdict})")


@history_app.command("promos")
def history_promos(
    since: Annotated[str | None, typer.Option("--since", help="Ex: 7d (défaut), date ISO")] = "7d",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    cutoff = _history_since(since)
    candidates = promo_candidates(data_dir, since=cutoff)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "candidates": [
                    {
                        "canonical_name": promo.canonical_name,
                        "store": promo.store,
                        "product": promo.product_title,
                        "last_price": promo.last_price,
                        "reference_price": (
                            round(promo.reference_price, 4)
                            if promo.reference_price is not None
                            else None
                        ),
                        "delta_pct": (
                            round(promo.delta_pct, 2) if promo.delta_pct is not None else None
                        ),
                        "reason": promo.reason,
                        "promo_label": promo.promo_label,
                        "unit_price": promo.unit_price,
                    }
                    for promo in candidates
                ]
            }
        )
        return
    if not candidates:
        typer.echo("Aucune promo détectée")
        return
    typer.echo("Promos détectées (badge drive ou baisse ≥ 10 % sur le même produit):")
    for promo in candidates:
        delta = f"{promo.delta_pct:+.1f} %" if promo.delta_pct is not None else "n/a"
        if promo.reason == "badge":
            detail = promo.promo_label or "badge drive"
        else:
            detail = f"vs médiane {promo.reference_price:.2f} € ({delta})"
        per_kg = f" [{promo.unit_price:.2f} €/kg]" if promo.unit_price is not None else ""
        typer.echo(
            f"- {promo.canonical_name} ({promo.store}): {promo.product_title}{per_kg} "
            f"à {promo.last_price:.2f} € — {detail}"
        )


@app.callback()
def main(
    version: Annotated[bool, typer.Option("--version", help="Afficher la version.")] = False,
    no_llm: Annotated[
        bool,
        typer.Option(
            "--no-llm",
            help=f"Forcer le mode déterministe sans LLM (équivalent {NO_LLM_ENV_VAR}=1).",
            envvar=NO_LLM_ENV_VAR,
        ),
    ] = False,
) -> None:
    global _cli_no_llm
    _cli_no_llm = bool(no_llm)
    if version:
        typer.echo(__version__)
        raise typer.Exit()


def current_cli_no_llm() -> bool:
    return _cli_no_llm


@llm_app.command("status")
def llm_status(output_format: OutputFormat = "text") -> None:
    status = no_llm_status(cli_no_llm=current_cli_no_llm())
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "mode": status.mode,
                "no_llm": status.no_llm,
                "guard": NO_LLM_ENV_VAR,
                "source": status.source,
                "raw_value": status.raw_value,
                "llm_calls_implemented": False,
            }
        )
        return
    typer.echo(f"Mode: {status.mode}")
    typer.echo(f"LLM autorisé: {'non' if status.no_llm else 'oui'}")
    typer.echo(f"Garde-fou: {NO_LLM_ENV_VAR}")
    typer.echo(f"Source: {status.source}")
    if status.raw_value is not None:
        typer.echo(f"Valeur: {status.raw_value}")
    typer.echo("Appels LLM implémentés: non")


@explain_app.command("item")
def explain_item_command(
    name: Annotated[str, typer.Argument(help="Nom d'ingrédient ou produit à expliquer")],
    output_format: OutputFormat = "text",
) -> None:
    explanation = explain_item(name)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "input_name": explanation.input_name,
                "canonical_name": explanation.canonical_name,
                "query": explanation.query,
                "confidence": explanation.confidence,
                "reason": explanation.reason,
            }
        )
        return
    typer.echo(f"Entrée: {explanation.input_name}")
    typer.echo(f"Nom canonique: {explanation.canonical_name}")
    typer.echo(f"Requête: {explanation.query}")
    typer.echo(f"Confiance: {explanation.confidence}")
    typer.echo(f"Raison: {explanation.reason}")


def _brand_action_label(action: BrandPreferenceAction) -> str:
    return {
        BrandPreferenceAction.PREFER: "préférée",
        BrandPreferenceAction.AVOID: "à éviter",
        BrandPreferenceAction.BLOCK: "bloquée",
        BrandPreferenceAction.NEUTRAL: "neutre",
    }[action]


def _set_brand_preference(action: BrandPreferenceAction, brand: str, data_dir: Path) -> None:
    preferences = load_brand_preferences(data_dir)
    normalized = preferences.add(action, brand)
    save_brand_preferences(data_dir, preferences)
    typer.echo(f"Marque {normalized}: {_brand_action_label(action)}")


@explain_app.command("offer")
def explain_offer_command(
    item: Annotated[str, typer.Argument(help="Article demandé")],
    product: Annotated[str, typer.Argument(help="Produit/offre à expliquer")],
    price: Annotated[float, typer.Option("--price", min=0.01)],
    store: Annotated[str, typer.Option("--store")] = "local",
    unit_price: Annotated[float | None, typer.Option("--unit-price", min=0.01)] = None,
    confidence: Annotated[str, typer.Option("--confidence")] = "medium",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
    output_format: OutputFormat = "text",
) -> None:
    shopping_item = ShoppingItem(name=item)
    offer = StoreOffer(
        store=store,
        item=shopping_item.name,
        product=product,
        price=price,
        unit_price=unit_price,
        confidence=confidence,
    )
    if normalize_output_format(output_format) == "json":
        lines = list(
            explain_offer_lines(
                shopping_item,
                offer,
                compare_by=normalize_compare_by(compare_by),
                brand_preferences=load_brand_preferences(data_dir),
                substitutions=load_substitutions(data_dir),
            )
        )
        echo_json(
            {"item": item, "product": product, "price": price, "store": store, "lines": lines}
        )
        return
    for line in explain_offer_lines(
        shopping_item,
        offer,
        compare_by=normalize_compare_by(compare_by),
        brand_preferences=load_brand_preferences(data_dir),
        substitutions=load_substitutions(data_dir),
    ):
        typer.echo(line)


@brand_app.command("prefer")
def brand_prefer(
    brand: Annotated[str, typer.Argument(help="Marque à privilégier")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _set_brand_preference(BrandPreferenceAction.PREFER, brand, data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json({"brand": brand, "action": "prefer"})
        return


@brand_app.command("avoid")
def brand_avoid(
    brand: Annotated[str, typer.Argument(help="Marque à éviter sauf gros avantage prix")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _set_brand_preference(BrandPreferenceAction.AVOID, brand, data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json({"brand": brand, "action": "avoid"})
        return


@brand_app.command("block")
def brand_block(
    brand: Annotated[str, typer.Argument(help="Marque à exclure totalement")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _set_brand_preference(BrandPreferenceAction.BLOCK, brand, data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json({"brand": brand, "action": "block"})
        return


@brand_app.command("remove")
def brand_remove(
    brand: Annotated[str, typer.Argument(help="Marque à retirer des préférences")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    preferences = load_brand_preferences(data_dir)
    normalized = preferences.remove(brand)
    save_brand_preferences(data_dir, preferences)
    if normalize_output_format(output_format) == "json":
        echo_json({"removed": normalized})
        return
    typer.echo(f"Marque retirée: {normalized}")


@brand_app.command("list")
def brand_list(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    preferences = load_brand_preferences(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "prefer": sorted(preferences.prefer),
                "avoid": sorted(preferences.avoid),
                "block": sorted(preferences.block),
                "prefer_max_price_delta_eur": preferences.prefer_max_price_delta_eur,
                "prefer_max_price_delta_percent": preferences.prefer_max_price_delta_percent,
                "avoid_min_savings_eur": preferences.avoid_min_savings_eur,
                "avoid_min_savings_percent": preferences.avoid_min_savings_percent,
            }
        )
        return
    typer.echo(f"Fichier: {brand_preferences_path(data_dir)}")
    for label, values in (
        ("prefer", preferences.prefer),
        ("avoid", preferences.avoid),
        ("block", preferences.block),
    ):
        rendered = ", ".join(sorted(values)) if values else "—"
        typer.echo(f"{label}: {rendered}")
    typer.echo(
        "Garde-fou prefer: "
        f"+{preferences.prefer_max_price_delta_eur:g} € et "
        f"+{preferences.prefer_max_price_delta_percent:g} % max"
    )
    typer.echo(
        "Garde-fou avoid: avantage prix significatif si "
        f">={preferences.avoid_min_savings_eur:g} € ou "
        f">={preferences.avoid_min_savings_percent:g} %"
    )


@brand_app.command("show")
def brand_show(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    preferences = load_brand_preferences(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json(preferences.model_dump(mode="json"))
        return
    typer.echo(
        yaml.safe_dump(
            preferences.model_dump(mode="json"),
            allow_unicode=True,
            sort_keys=True,
        )
    )


@cache_app.command("show")
def cache_show(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
    include_stale: Annotated[
        bool, typer.Option("--include-stale", help="Inclure les offres au-delà de leur TTL")
    ] = False,
    max_age_hours: Annotated[
        float | None,
        typer.Option("--max-age-hours", help="TTL imposé (heures) au lieu de celui de l'entrée"),
    ] = None,
) -> None:
    """Offres en cache avec leur âge ; les entrées périmées sont écartées.

    Un cache n'a de valeur que s'il est court : au-delà du TTL de l'entrée, le
    prix n'est plus servi (il reste consultable via `--include-stale`).
    """
    offers, stores, excluded = collect_fresh_offers(
        data_dir, include_stale=include_stale, max_age_hours=max_age_hours
    )
    if normalize_output_format(output_format) == "json":
        echo_json({"offers": offers, "stores": stores, "excluded_stale": excluded})
        return
    typer.echo(f"Offres servies: {len(offers)} (écartées car périmées: {excluded})")
    for store, info in sorted(stores.items()):
        state = "PÉRIMÉ" if info["stale"] else "frais"
        age = info["age_h"]
        age_txt = "âge inconnu" if age is None else f"{age:.1f} h"
        typer.echo(
            f"- {store}: {info['offers']} offres, {age_txt} ({state}, TTL {info['ttl_hours']:.0f} h)"
        )
    for offer in offers:
        typer.echo(
            f"  {offer['item']}: {offer['product']} — {offer['store']} — {offer['price']:.2f} €"
        )


@cache_app.command("import")
def cache_import(
    prices: Annotated[Path, typer.Argument(help="YAML: offers: [...]")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    offers = load_offers(prices)
    cache = add_offers_to_cache(data_dir, offers)
    if normalize_output_format(output_format) == "json":
        echo_json({"imported": len(offers), "total": len(cache.offers)})
        return
    typer.echo(f"Offres importées: {len(offers)}")
    typer.echo(f"Cache: {price_cache_path(data_dir)} ({len(cache.offers)} offres)")


@substitution_app.command("add")
def substitution_add(
    item: Annotated[str, typer.Argument(help="Article source")],
    substitute: Annotated[str, typer.Argument(help="Article substitut")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    catalog = load_substitutions(data_dir)
    normalized_item, normalized_substitute = catalog.add(item, substitute)
    save_substitutions(data_dir, catalog)
    if normalize_output_format(output_format) == "json":
        echo_json({"item": normalized_item, "substitute": normalized_substitute})
        return
    typer.echo(f"Substitution ajoutée: {normalized_item} -> {normalized_substitute}")


@substitution_app.command("remove")
def substitution_remove(
    item: Annotated[str, typer.Argument(help="Article source")],
    substitute: Annotated[
        str | None, typer.Argument(help="Substitut précis, sinon règle entière")
    ] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    catalog = load_substitutions(data_dir)
    normalized_item, normalized_substitute = catalog.remove(item, substitute)
    save_substitutions(data_dir, catalog)
    if normalize_output_format(output_format) == "json":
        echo_json({"item": normalized_item, "substitute": normalized_substitute})
        return
    if normalized_substitute:
        typer.echo(f"Substitution retirée: {normalized_item} -> {normalized_substitute}")
    else:
        typer.echo(f"Substitutions retirées: {normalized_item}")


@substitution_app.command("list")
def substitution_list(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    catalog = load_substitutions(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json({"substitutions": catalog.model_dump(mode="json")})
        return
    typer.echo(f"Fichier: {substitutions_path(data_dir)}")
    if not catalog.rules:
        typer.echo("- aucune substitution")
        return
    for rule in catalog.rules:
        typer.echo(f"- {rule.item}: {', '.join(rule.substitutes)}")


@constraint_app.command("show")
def constraint_show(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    if normalize_output_format(output_format) == "json":
        echo_json(load_constraints(data_dir).model_dump(mode="json"))
        return
    typer.echo(
        yaml.safe_dump(
            load_constraints(data_dir).model_dump(mode="json"),
            allow_unicode=True,
            sort_keys=True,
        )
    )


@constraint_app.command("set")
def constraint_set(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    max_total_eur: Annotated[float | None, typer.Option("--max-total-eur", min=0.01)] = None,
    min_items: Annotated[int | None, typer.Option("--min-items", min=0)] = None,
    max_items: Annotated[int | None, typer.Option("--max-items", min=1)] = None,
    blocked_store: Annotated[list[str] | None, typer.Option("--blocked-store")] = None,
    preferred_store: Annotated[list[str] | None, typer.Option("--preferred-store")] = None,
    output_format: OutputFormat = "text",
) -> None:
    constraints = load_constraints(data_dir)
    payload = constraints.model_dump()
    for key, value in (
        ("max_total_eur", max_total_eur),
        ("min_items", min_items),
        ("max_items", max_items),
    ):
        if value is not None:
            payload[key] = value
    if blocked_store is not None:
        payload["blocked_stores"] = [normalize_name(store) for store in blocked_store]
    if preferred_store is not None:
        payload["preferred_stores"] = [normalize_name(store) for store in preferred_store]
    updated = BasketConstraints.model_validate(payload)
    save_constraints(data_dir, updated)
    if normalize_output_format(output_format) == "json":
        echo_json(updated.model_dump(mode="json"))
        return
    typer.echo("Contraintes sauvegardées")


def _safe_count(load_fn) -> int | None:
    try:
        value = load_fn()
    except Exception:
        return None
    if isinstance(value, list):
        return len(value)
    items = getattr(value, "items", None)
    if isinstance(items, list):
        return len(items)
    rules = getattr(value, "rules", None)
    if isinstance(rules, list):
        return len(rules)
    offers = getattr(value, "offers", None)
    if isinstance(offers, list):
        return len(offers)
    return None


def doctor_status_payload(data_dir: Path) -> dict:
    llm = no_llm_status(cli_no_llm=current_cli_no_llm())
    files = {
        "profile": {
            "path": str(profile_path(data_dir)),
            "present": profile_path(data_dir).exists(),
            "effective_path": str(resolve_profile_file(data_dir)),
            "household": active_household_name(data_dir),
        },
        "recipes": {
            "path": str(recipes_path(data_dir)),
            "present": recipes_path(data_dir).exists(),
            "count": _safe_count(lambda: load_recipes(data_dir)),
        },
        "pantry": {
            "path": str(pantry_path(data_dir)),
            "present": pantry_path(data_dir).exists(),
            "count": _safe_count(lambda: load_pantry(data_dir)),
        },
        "brands": {
            "path": str(brand_preferences_path(data_dir)),
            "present": brand_preferences_path(data_dir).exists(),
        },
        "substitutions": {
            "path": str(substitutions_path(data_dir)),
            "present": substitutions_path(data_dir).exists(),
            "count": _safe_count(lambda: load_substitutions(data_dir)),
        },
        "constraints": {
            "path": str(constraints_path(data_dir)),
            "present": constraints_path(data_dir).exists(),
        },
        "price_cache": {
            "path": str(price_cache_path(data_dir)),
            "present": price_cache_path(data_dir).exists(),
        },
        "offers_cache": {
            "path": str(offers_cache_dir(data_dir)),
            "present": offers_cache_dir(data_dir).exists(),
        },
        "history_db": {
            "path": str(history_db_path(data_dir)),
            "present": history_db_path(data_dir).exists(),
        },
    }
    next_actions: list[str] = []
    if not files["profile"]["present"]:
        next_actions.append("panier profile init")
    if not files["recipes"]["present"]:
        next_actions.append("panier recipe add <recette.yaml>")
    if not files["pantry"]["present"]:
        next_actions.append("panier pantry init")
    if not files["price_cache"]["present"]:
        next_actions.append("panier drive collect <liste.yaml> --output <offers.yaml>")
    return {
        "mode": llm.mode,
        "llm_allowed": not llm.no_llm,
        "llm_source": llm.source,
        "data_dir": str(data_dir),
        "files": files,
        "critical_path": "règles locales + fichiers YAML + tie-breaks stables",
        "next_actions": next_actions,
    }


@doctor_app.command("status")
def doctor_status(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    payload = doctor_status_payload(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json(payload)
        return
    typer.echo("Diagnostic Panier")
    typer.echo(f"Mode: {payload['mode']}")
    typer.echo(f"LLM autorisé: {'oui' if payload['llm_allowed'] else 'non'}")
    for label, info in payload["files"].items():
        count = info.get("count")
        count_suffix = f" ({count})" if count is not None else ""
        typer.echo(
            f"{label}: {'présent' if info['present'] else 'absent'}{count_suffix} — {info['path']}"
        )
    typer.echo(f"Chemin critique: {payload['critical_path']}")
    if payload["next_actions"]:
        typer.echo("Prochaines actions:")
        for action in payload["next_actions"]:
            typer.echo(f"- {action}")


@doctor_app.command("determinism")
def doctor_determinism(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    payload = doctor_status_payload(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json(payload)
        return
    typer.echo("Diagnostic déterminisme Panier")
    typer.echo(f"Mode: {payload['mode']}")
    typer.echo(f"LLM autorisé: {'oui' if payload['llm_allowed'] else 'non'}")
    label_map = {
        "profile": "profil",
        "recipes": "recettes",
        "pantry": "stock",
        "brands": "marques",
        "substitutions": "substitutions",
        "price_cache": "cache prix",
    }
    for key, label in label_map.items():
        info = payload["files"][key]
        typer.echo(f"{label}: {'présent' if info['present'] else 'absent'} — {info['path']}")
    typer.echo(f"Chemin critique: {payload['critical_path']}")


@app.command("init")
def init_project(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    force: Annotated[bool, typer.Option("--force", help="Réécrire les fichiers starter.")] = False,
    output_format: OutputFormat = "text",
) -> None:
    _json_init = normalize_output_format(output_format) == "json"
    if not _json_init:
        typer.echo("Initialisation Panier")
    profile = profile_path(data_dir)
    recipes = recipes_path(data_dir)
    pantry = pantry_path(data_dir)
    constraints = constraints_path(data_dir)
    starter_recipes = [
        Recipe(
            name="Bowl riz thon",
            servings=1,
            prep_minutes=10,
            cost_level="budget",
            tags=["rapide", "budget"],
            ingredients=[
                Ingredient(name="riz", quantity=150, unit="g"),
                Ingredient(name="thon", quantity=1, unit="boîte"),
                Ingredient(name="tomates", quantity=2, unit="pièce"),
            ],
        )
    ]
    targets: list[tuple[Path, BaseModel | list[dict[str, Any]]]] = [
        (profile, FoodProfile()),
        (recipes, [recipe.model_dump(mode="json") for recipe in starter_recipes]),
        (pantry, Pantry()),
        (constraints, BasketConstraints()),
    ]
    created: list[str] = []
    skipped: list[str] = []
    for path, payload in targets:
        if path.exists() and not force:
            skipped.append(str(path))
            if not _json_init:
                typer.echo(f"déjà présent: {path}")
            continue
        if isinstance(payload, list):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8"
            )
        else:
            dump_yaml(path, payload)
        created.append(str(path))
        if not _json_init:
            typer.echo(f"créé: {path}")
    if _json_init:
        echo_json({"created": created, "skipped": skipped, "data_dir": str(data_dir)})
        return
    typer.echo("Suite: panier doctor status puis panier plan --data-dir <dir>")


@doctor_app.command("drive")
def doctor_drive(
    store: Annotated[
        str, typer.Argument(help="Drive à diagnostiquer: leclerc, auchan, intermarche ou carrefour")
    ],
    profile: Annotated[str, typer.Option("--profile")] = "courses",
    browser_command: Annotated[str | None, typer.Option("--browser-command")] = None,
    output_format: OutputFormat = "text",
) -> None:
    _activate_store_urls(Path(os.environ.get("PANIER_DATA_DIR", str(DEFAULT_DATA_DIR))))
    _json_dd = normalize_output_format(output_format) == "json"
    normalized = normalize_name(store)
    browser = ManagedBrowserClient(
        command=browser_command,
        profile=managed_browser_profile_for_drive(profile, normalized),
        site=normalized,
    )
    url = store_search_url(normalized, "riz")
    typer.echo(f"Diagnostic drive {normalized}")
    typer.echo(f"Profil Managed Browser: {managed_browser_profile_for_drive(profile, normalized)}")
    typer.echo(f"URL test: {url}")
    try:
        if url:
            browser.navigate(url)
        status = run_cart_status_for_store(
            normalized,
            [CartLine(store=normalized, item="riz", product="riz", search_url=url)],
            profile=profile,
            browser_command=browser_command,
        )
    except typer.BadParameter:
        # Panier non lisible (pas de page /panier stable) ≠ drive inutilisable :
        # la collecte peut très bien fonctionner (Intermarché). Diagnostiquer le
        # chemin réellement utilisé par `drive basket`.
        status = _doctor_collection_probe(browser, normalized, url)
    except ManagedBrowserError as exc:
        typer.echo(f"Managed Browser indisponible: {exc}", err=True)
        raise typer.Exit(1) from exc
    if _json_dd:
        echo_json(
            {
                "store": normalized,
                "profile": managed_browser_profile_for_drive(profile, normalized),
                "url": url,
                "status": status,
            }
        )
        return
    if status.get("mode") == "collection_probe":
        typer.echo(f"Collecte {normalized}: {status.get('message', '')}")
        for title in status.get("sample", []):
            typer.echo(f"  - {title}")
    else:
        _echo_cart_status(normalized, status)
    if normalized == "leclerc" and status.get("blocked_by") == "anti_bot_challenge":
        typer.echo(
            "Leclerc: session/drive bloqué par anti-bot; ajout panier live non validable.", err=True
        )


@profile_app.command("init")
def profile_init(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    force: Annotated[bool, typer.Option("--force")] = False,
    output_format: OutputFormat = "text",
) -> None:
    path = resolve_profile_file(data_dir)
    if path.exists() and not force:
        typer.echo(f"Profil déjà présent : {path}")
        return
    save_effective_profile(data_dir, FoodProfile())
    if normalize_output_format(output_format) == "json":
        echo_json({"profile": str(path)})
        return
    typer.echo(f"Profil créé : {path}")


def _format_split_thresholds(eur: float | None, percent: float | None) -> str:
    """Rend lisible un couple de seuils, avec « défaut » pour les non réglés."""
    eur_text = f"{eur:.2f} €" if eur is not None else "défaut"
    percent_text = f"{percent:.1f} %" if percent is not None else "défaut"
    return f"{eur_text} et {percent_text}"


def _activate_store_urls(data_dir: Path) -> list[str]:
    """Ancre magasin du foyer actif → variables d'environnement du process.

    Les fonctions de collecte (`drive_search_url`, `store_search_url`,
    `drive_store_url_for_profile`) n'ont pas accès au foyer et lisent
    `PANIER_<STORE>_STORE_URL`. Sans ce pont, le magasin du profil n'atteint
    jamais la collecte : deux chemins (CLI vs addon) collectent deux magasins,
    et un profil mobile garde l'ancre de la zone précédente.
    """
    household = load_active_household(data_dir)
    return apply_store_urls_to_environ(household)


def _drive_profile(data_dir: Path, store: str, explicit: str | None) -> str:
    """Profil Managed Browser pour une enseigne, résolu depuis le foyer actif."""
    household = load_active_household(data_dir)
    return resolve_drive_profile(household, store, explicit)


def _password_store_dir() -> Path:
    raw = str(os.environ.get("PASSWORD_STORE_DIR", "")).strip()
    return Path(raw).expanduser() if raw else Path("~/.password-store").expanduser()


# Enseignes dont le CLI sait réellement pousser un panier : flow enregistré
# (`add-cart-<store>`) ou eval JS dédiée. Toute autre enseigne collecte mais ne
# commande pas — le dire côté UI, pas après l'échec.
_CART_CAPABLE_STORES = frozenset({"leclerc", "auchan", "carrefour", "superu"})
_CART_CAPABILITIES = frozenset({"flow", "js_eval"})


def _cart_add_capability(store: str) -> str:
    """Comment cette enseigne sait ajouter au panier, ou `unsupported`."""
    normalized = normalize_name(store)
    if normalized in _JS_EVAL_CART_STORES:
        return "js_eval"
    if normalized in _CART_CAPABLE_STORES:
        return "flow"
    return "unsupported"


def _account_credentials_present(mb_profile: str, store: str) -> bool:
    """Identifiants `pass` déclarés pour ce profil/enseigne (fichier présent)."""
    base = _password_store_dir() / "managed-browser" / mb_profile / normalize_name(store)
    return any((base / f"{field}.gpg").exists() for field in ("username", "password"))


def _echo_household_meta(household: HouseholdProfile) -> None:
    typer.echo(f"Foyer: {household.name}")
    if household.display_name:
        typer.echo(f"  Nom affiché: {household.display_name}")
    if household.geo_zone:
        radius = (
            f" (rayon {household.geo_radius_km:g} km)"
            if household.geo_radius_km is not None
            else ""
        )
        typer.echo(f"  Zone géographique: {household.geo_zone}{radius}")
    if household.store_urls:
        typer.echo(
            "  Magasins ancrés: "
            + ", ".join(f"{store}={url}" for store, url in sorted(household.store_urls.items()))
        )
    if household.store_min_order_eur:
        typer.echo(
            "  Minimums de commande: "
            + ", ".join(
                f"{store}={amount:g} €"
                for store, amount in sorted(household.store_min_order_eur.items())
            )
        )
    if household.drive_accounts:
        typer.echo(
            "  Comptes drive: "
            + ", ".join(f"{store}={mb}" for store, mb in sorted(household.drive_accounts.items()))
        )
    enabled = sorted(household.enabled_stores())
    disabled = sorted(household.disabled_stores())
    unknown = sorted(set(household.stores) - set(enabled) - set(disabled))
    if enabled or disabled:
        parts = []
        if enabled:
            parts.append(f"activés: {', '.join(enabled)}")
        if disabled:
            parts.append(f"désactivés: {', '.join(disabled)}")
        suffix = f" (non déclarés: {', '.join(unknown)})" if unknown else ""
        typer.echo(f"  Magasins {'; '.join(parts)}{suffix}")
    if household.servings_per_meal is not None:
        typer.echo(f"  Portions par repas: {household.servings_per_meal}")
    if household.budget_max_eur is not None:
        typer.echo(f"  Budget max: {household.budget_max_eur:.2f} €")
    if (
        household.split_min_savings_eur is not None
        or household.split_min_savings_percent is not None
    ):
        typer.echo(
            "  Seuil panier éclaté: "
            + _format_split_thresholds(
                household.split_min_savings_eur,
                household.split_min_savings_percent,
            )
        )
    if household.notes:
        typer.echo(f"  Notes: {household.notes}")


@profile_app.command("create")
def profile_create(
    name: Annotated[str, typer.Argument()],
    display_name: Annotated[str | None, typer.Option("--display-name")] = None,
    geo_zone: Annotated[str | None, typer.Option("--geo-zone", help="Ville / code postal")] = None,
    enable_store: Annotated[list[str] | None, typer.Option("--enable-store")] = None,
    disable_store: Annotated[list[str] | None, typer.Option("--disable-store")] = None,
    servings_per_meal: Annotated[int | None, typer.Option("--servings", min=1)] = None,
    budget_max_eur: Annotated[float | None, typer.Option("--budget-max-eur", min=0.01)] = None,
    split_min_savings_eur: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-eur",
            min=0,
            help="Économie minimale (€) pour accepter un panier éclaté.",
        ),
    ] = None,
    split_min_savings_percent: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-percent",
            min=0,
            max=100,
            help="Économie minimale (%) pour accepter un panier éclaté.",
        ),
    ] = None,
    notes: Annotated[str | None, typer.Option("--notes")] = None,
    from_base: Annotated[
        bool,
        typer.Option(
            "--from-base",
            help="Initialiser les préférences depuis le profile.yaml historique.",
        ),
    ] = False,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    path = household_path(data_dir, name)
    if path.exists():
        raise typer.BadParameter(f"le foyer existe déjà : {slugify(name)}")
    preferences = load_profile(data_dir) if from_base else FoodProfile()
    stores: dict[str, bool] = {}
    for store in enable_store or []:
        stores[normalize_name(store)] = True
    for store in disable_store or []:
        stores[normalize_name(store)] = False
    household = HouseholdProfile(
        name=name,
        display_name=display_name,
        geo_zone=geo_zone,
        stores=stores,
        servings_per_meal=servings_per_meal,
        budget_max_eur=budget_max_eur,
        split_min_savings_eur=split_min_savings_eur,
        split_min_savings_percent=split_min_savings_percent,
        notes=notes,
        preferences=preferences,
        preferences_configured=bool(from_base),
    )
    saved = save_household(data_dir, household)
    if normalize_output_format(output_format) == "json":
        echo_json({"household": household.model_dump(mode="json"), "path": str(saved)})
        return
    typer.echo(f"Foyer créé : {saved}")
    _echo_household_meta(household)


@profile_app.command("list")
def profile_list(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    if normalize_output_format(output_format) == "json":
        names = list_households(data_dir)
        active = active_household_name(data_dir)
        echo_json(
            {"households": [{"name": n, "active": n == active} for n in names], "active": active}
        )
        return
    names = list_households(data_dir)
    active = active_household_name(data_dir)
    base_path = profile_path(data_dir)
    typer.echo(
        f"Base historique: {base_path}"
        + (" (effective)" if active is None and base_path.exists() else "")
    )
    if not names:
        typer.echo("Aucun foyer nommé (panier profile create <nom>)")
        return
    for name in names:
        marker = " [actif]" if name == active else ""
        try:
            household = load_household(data_dir, name)
            label = household.display_name or ""
            zone = f" — {household.geo_zone}" if household.geo_zone else ""
            extra = f" ({label}{zone})" if label or zone else ""
        except HouseholdError:
            extra = " (illisible)"
        typer.echo(f"- {name}{marker}{extra}")


@profile_app.command("use")
def profile_use(
    name: Annotated[str, typer.Argument()],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    try:
        set_active_household(data_dir, name)
    except HouseholdError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if normalize_output_format(output_format) == "json":
        echo_json({"active": slugify(name)})
        return
    typer.echo(f"Foyer actif : {slugify(name)}")


@profile_app.command("unuse")
def profile_unuse(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    set_active_household(data_dir, None)
    if normalize_output_format(output_format) == "json":
        echo_json({"active": None})
        return
    typer.echo("Retour au profil de base (profile.yaml)")


@profile_app.command("remove")
def profile_remove(
    name: Annotated[str, typer.Argument()],
    force: Annotated[
        bool,
        typer.Option("--force", help="Autoriser la suppression du foyer actif"),
    ] = False,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    slug = slugify(name)
    path = household_path(data_dir, name)
    if not path.exists():
        raise typer.BadParameter(f"foyer introuvable : {slug}")
    if active_household_name(data_dir) == slug and not force:
        raise typer.BadParameter(
            f"{slug} est le foyer actif ; bascule d'abord (profile use) ou --force."
        )
    path.unlink()
    if active_household_name(data_dir) == slug:
        set_active_household(data_dir, None)
    if normalize_output_format(output_format) == "json":
        echo_json({"removed": slug})
        return
    typer.echo(f"Foyer supprimé : {slug}")


@profile_app.command("accounts")
def profile_accounts(
    name: Annotated[
        str | None,
        typer.Argument(help="Foyer à inspecter (défaut : foyer actif)"),
    ] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Comptes drive d'un foyer : enseigne -> profil Managed Browser.

    Affiche pour chaque compte déclaré si les identifiants `pass` sont présents
    et si le profil navigateur existe sur disque. Un foyer = une identité ;
    deux foyers ne partagent jamais la même session.
    """
    target = name or active_household_name(data_dir)
    if target is None:
        raise typer.BadParameter(
            "aucun foyer actif ; précisez un nom ou activez un foyer (profile use)."
        )
    try:
        household = load_household(data_dir, target)
    except HouseholdError as exc:
        raise typer.BadParameter(str(exc)) from exc
    registered: set[str] = set()
    try:
        from managed_browser_client import ManagedBrowserClient as _SdkClient

        listed = _SdkClient(
            os.environ.get("PANIER_MANAGED_BROWSER_URL", "http://127.0.0.1:9377"),
            user_agent="panier-drive-cli",
        ).profiles_list()
        entries = listed.get("profiles") if isinstance(listed, dict) else listed
        registered = {
            str(entry.get("profile"))
            for entry in (entries or [])
            if isinstance(entry, dict) and entry.get("profile")
        }
    except Exception:
        registered = set()
    rows = []
    for store in sorted(
        set(household.drive_accounts) | household.enabled_stores() | set(household.store_urls)
    ):
        declared = household.drive_accounts.get(store)
        mb_profile = resolve_drive_profile(household, store)
        capability = _cart_add_capability(store)
        rows.append(
            {
                "store": store,
                "managed_browser_profile": mb_profile,
                "declared": declared is not None,
                "credentials": _account_credentials_present(mb_profile, store),
                # Le profil compte s'il est enregistré côté Managed Browser ; le
                # dossier sur disque n'existe qu'après la première ouverture.
                "browser_profile": mb_profile in registered,
                "min_order_eur": household.min_order_for(store),
                "store_url": household.store_url_for(store),
                # Capacité réelle du CLI pour cette enseigne : sans ça l'UI laisse
                # cliquer « Envoyer au panier » et l'utilisateur découvre après
                # coup que le flux n'existe pas ou qu'il n'y a pas de compte.
                "cart_add": capability,
                # « unsupported » est une chaîne non vide : comparer la valeur au
                # set, sinon une enseigne sans flux s'annonce prête à commander.
                "ready_to_order": capability in _CART_CAPABILITIES
                and _account_credentials_present(mb_profile, store),
            }
        )
    if normalize_output_format(output_format) == "json":
        echo_json({"household": household.name, "accounts": rows})
        return
    typer.echo(f"Comptes drive — foyer {household.name}")
    if not rows:
        typer.echo("  Aucun compte déclaré.")
        return
    for row in rows:
        state = "identifiants OK" if row["credentials"] else "identifiants absents"
        browser = "profil MB enregistré" if row["browser_profile"] else "profil MB absent"
        source = "déclaré" if row["declared"] else "convention"
        typer.echo(
            f"  {row['store']:12} -> {row['managed_browser_profile']:28} "
            f"[{source}] {state}, {browser}"
        )


@profile_app.command("set")
def profile_set(
    name: Annotated[
        str | None,
        typer.Argument(help="Foyer à modifier (défaut : foyer actif)"),
    ] = None,
    display_name: Annotated[str | None, typer.Option("--display-name")] = None,
    geo_zone: Annotated[str | None, typer.Option("--geo-zone")] = None,
    geo_radius: Annotated[
        float | None,
        typer.Option("--geo-radius", min=0.5, max=100, help="Rayon de zone en km"),
    ] = None,
    store_account: Annotated[
        list[str] | None,
        typer.Option(
            "--store-account",
            help="Compte drive du foyer, format enseigne=profil Managed Browser (répétable)",
        ),
    ] = None,
    remove_store_account: Annotated[
        list[str] | None,
        typer.Option("--remove-store-account", help="Retirer le compte d'une enseigne (répétable)"),
    ] = None,
    clear_drive_accounts: Annotated[
        bool, typer.Option("--clear-drive-accounts", help="Effacer tous les comptes drive du foyer")
    ] = False,
    store_min_order: Annotated[
        list[str] | None,
        typer.Option(
            "--store-min-order",
            help="Minimum de commande, format enseigne=montant (répétable)",
        ),
    ] = None,
    remove_store_min_order: Annotated[
        list[str] | None,
        typer.Option("--remove-store-min-order", help="Retirer le minimum d'une enseigne"),
    ] = None,
    store_url: Annotated[
        list[str] | None,
        typer.Option(
            "--store-url",
            help="Magasin du profil, format enseigne=URL (répétable) — ancre la collecte",
        ),
    ] = None,
    remove_store_url: Annotated[
        list[str] | None,
        typer.Option("--remove-store-url", help="Retirer l'ancre magasin d'une enseigne"),
    ] = None,
    enable_store: Annotated[list[str] | None, typer.Option("--enable-store")] = None,
    disable_store: Annotated[list[str] | None, typer.Option("--disable-store")] = None,
    servings_per_meal: Annotated[int | None, typer.Option("--servings", min=1)] = None,
    budget_max_eur: Annotated[float | None, typer.Option("--budget-max-eur", min=0.01)] = None,
    split_min_savings_eur: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-eur",
            min=0,
            help="Économie minimale (€) pour accepter un panier éclaté.",
        ),
    ] = None,
    split_min_savings_percent: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-percent",
            min=0,
            max=100,
            help="Économie minimale (%) pour accepter un panier éclaté.",
        ),
    ] = None,
    notes: Annotated[str | None, typer.Option("--notes")] = None,
    clear_geo: Annotated[bool, typer.Option("--clear-geo-zone")] = False,
    clear_budget: Annotated[bool, typer.Option("--clear-budget")] = False,
    clear_split: Annotated[
        bool,
        typer.Option("--clear-split", help="Revenir aux seuils par défaut (8 € / 10 %)."),
    ] = False,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    target = name or active_household_name(data_dir)
    if target is None:
        raise typer.BadParameter(
            "aucun foyer actif ; précisez un nom ou activez un foyer (profile use)."
        )
    try:
        household = load_household(data_dir, target)
    except HouseholdError as exc:
        raise typer.BadParameter(str(exc)) from exc
    updates: dict[str, object] = {}
    if display_name is not None:
        updates["display_name"] = display_name
    if geo_zone is not None:
        updates["geo_zone"] = geo_zone
    if clear_geo:
        updates["geo_zone"] = None
    if geo_radius is not None:
        updates["geo_radius_km"] = geo_radius
    if clear_drive_accounts:
        updates["drive_accounts"] = {}
    if store_url or remove_store_url:
        urls = dict(household.store_urls)
        for item in store_url or []:
            if "=" not in item:
                raise typer.BadParameter(f"--store-url attend enseigne=URL, reçu {item!r}")
            store_key_text, url_text = item.split("=", 1)
            key = normalize_name(store_key_text).replace(" ", "")
            cleaned = url_text.strip().rstrip("/")
            if not key or not cleaned.startswith(("http://", "https://")):
                raise typer.BadParameter(f"--store-url invalide : {item!r}")
            urls[key] = cleaned
        for store_key_text in remove_store_url or []:
            urls.pop(normalize_name(store_key_text).replace(" ", ""), None)
        updates["store_urls"] = urls
    if store_min_order or remove_store_min_order:
        minimums = dict(household.store_min_order_eur)
        for item in store_min_order or []:
            if "=" not in item:
                raise typer.BadParameter(
                    f"--store-min-order attend enseigne=montant, reçu {item!r}"
                )
            store_key_text, amount_text = item.split("=", 1)
            try:
                minimums[normalize_name(store_key_text).replace(" ", "")] = float(
                    amount_text.replace(",", ".")
                )
            except ValueError as exc:
                raise typer.BadParameter(f"--store-min-order invalide : {item!r}") from exc
        for store_key_text in remove_store_min_order or []:
            minimums.pop(normalize_name(store_key_text).replace(" ", ""), None)
        updates["store_min_order_eur"] = minimums
    if store_account or remove_store_account:
        accounts = dict(household.drive_accounts)
        for item in store_account or []:
            if "=" not in item:
                raise typer.BadParameter(f"--store-account attend enseigne=profil, reçu {item!r}")
            store_key, mb_profile = item.split("=", 1)
            if not store_key.strip() or not mb_profile.strip():
                raise typer.BadParameter(f"--store-account invalide : {item!r}")
            accounts[normalize_name(store_key)] = mb_profile.strip()
        for store_key in remove_store_account or []:
            accounts.pop(normalize_name(store_key), None)
        updates["drive_accounts"] = accounts
    if servings_per_meal is not None:
        updates["servings_per_meal"] = servings_per_meal
    if budget_max_eur is not None:
        updates["budget_max_eur"] = budget_max_eur
    if clear_budget:
        updates["budget_max_eur"] = None
    if clear_split:
        updates["split_min_savings_eur"] = None
        updates["split_min_savings_percent"] = None
    if split_min_savings_eur is not None:
        updates["split_min_savings_eur"] = split_min_savings_eur
    if split_min_savings_percent is not None:
        updates["split_min_savings_percent"] = split_min_savings_percent
    if notes is not None:
        updates["notes"] = notes
    stores = dict(household.stores)
    for store in enable_store or []:
        stores[normalize_name(store)] = True
    for store in disable_store or []:
        stores[normalize_name(store)] = False
    if stores != household.stores:
        updates["stores"] = stores
    if not updates:
        typer.echo("Rien à modifier.")
        return
    updated = household.model_copy(update=updates)
    save_household(data_dir, updated)
    if normalize_output_format(output_format) == "json":
        echo_json(updated.model_dump(mode="json"))
        return
    typer.echo(f"Foyer mis à jour : {updated.name}")
    _echo_household_meta(updated)


def _resolve_show_household(data_dir: Path, name: str | None) -> HouseholdProfile | None:
    """`--household <name>` : foyer nommé, exit !=0 si absent ; défaut = foyer actif."""
    if name is None:
        return load_active_household(data_dir)
    try:
        return load_household(data_dir, name)
    except HouseholdError as exc:
        raise typer.BadParameter(str(exc)) from exc


@profile_app.command("show")
def profile_show(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
    household: Annotated[
        str | None,
        typer.Option(
            "--household",
            help="Foyer nommé à afficher (défaut : foyer actif ; échec si absent).",
        ),
    ] = None,
) -> None:
    target = _resolve_show_household(data_dir, household)
    profile = target.preferences if target is not None else load_profile(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "household": target.model_dump(mode="json") if target else None,
                "profile": profile.model_dump(mode="json"),
            }
        )
        return
    if target is not None:
        _echo_household_meta(target)
        typer.echo("Préférences:")
    typer.echo(
        yaml.safe_dump(
            profile.model_dump(mode="json"),
            allow_unicode=True,
            sort_keys=True,
        )
    )


def add_preference(kind: str, value: str, data_dir: Path) -> None:
    profile = load_profile(data_dir)
    normalized = normalize_name(value)
    getattr(profile, kind).add(normalized)
    save_effective_profile(data_dir, profile)
    typer.echo(f"Ajouté à {kind}: {normalized}")


def preference_label(kind: str) -> str:
    return {
        "allergies": "allergies",
        "forbidden": "interdits",
        "dislikes": "détestés",
        "likes": "préférés",
        "accepted_recipes": "recettes acceptées",
        "rejected_recipes": "recettes rejetées",
    }.get(kind, kind)


def _preference_confidence(value: str | None) -> PreferenceConfidence:
    if value is None:
        return PreferenceConfidence.CONFIRMED
    try:
        return PreferenceConfidence(normalize_name(value))
    except ValueError as exc:
        raise typer.BadParameter(
            f"confiance invalide : {value} (attendues: confirmed, strong, medium, low)"
        ) from exc


def _preference_status(value: str | None) -> PreferenceStatus:
    if value is None:
        return PreferenceStatus.PERMANENT
    normalized = normalize_name(value).replace("_", "-")
    try:
        return PreferenceStatus(normalized)
    except ValueError as exc:
        raise typer.BadParameter(
            f"statut invalide : {value} (attendus: permanent, temporary-context)"
        ) from exc


def set_preference_detail(
    kind: str,
    value: str,
    data_dir: Path,
    *,
    reason: str | None = None,
    confidence: str | None = None,
    status: str | None = None,
    source: str | None = None,
) -> None:
    profile = load_profile(data_dir)
    normalized = normalize_name(value)
    getattr(profile, kind).add(normalized)
    profile.set_detail(
        kind,
        PreferenceDetail(
            value=normalized,
            reason=reason,
            confidence=_preference_confidence(confidence),
            status=_preference_status(status),
            source=source,
            since=datetime.now(UTC).date().isoformat(),
        ),
    )
    if kind == "accepted_recipes":
        profile.rejected_recipes.discard(normalized)
        profile.clear_detail("rejected_recipes", normalized)
    elif kind == "rejected_recipes":
        profile.accepted_recipes.discard(normalized)
        profile.clear_detail("accepted_recipes", normalized)
    save_effective_profile(data_dir, profile)


def remove_preference_value(kind: str, value: str, data_dir: Path) -> None:
    profile = load_profile(data_dir)
    normalized = normalize_name(value)
    getattr(profile, kind).discard(normalized)
    profile.clear_detail(kind, normalized)
    save_effective_profile(data_dir, profile)
    typer.echo(f"Retiré de {preference_label(kind)}: {normalized}")


def apply_recipe_feedback_order(recipes: list[Recipe], profile: FoodProfile) -> list[Recipe]:
    accepted = profile.accepted_recipes
    rejected = profile.rejected_recipes
    kept = [recipe for recipe in recipes if normalize_name(recipe.name) not in rejected]
    return sorted(
        kept,
        key=lambda recipe: (
            normalize_name(recipe.name) not in accepted,
            normalize_name(recipe.name),
        ),
    )


def _profile_preference_command(
    kind: str,
    action: str,
    value: str,
    data_dir: Path,
    *,
    reason: str | None = None,
    confidence: str | None = None,
    status: str | None = None,
    source: str | None = None,
) -> None:
    if action == "add":
        set_preference_detail(
            kind,
            value,
            data_dir,
            reason=reason,
            confidence=confidence,
            status=status,
            source=source,
        )
        typer.echo(f"Ajouté à {preference_label(kind)}: {normalize_name(value)}")
        return
    if action == "remove":
        remove_preference_value(kind, value, data_dir)
        return
    raise typer.BadParameter("Action attendue : add ou remove.")


@profile_app.command("allergy")
def profile_allergy(
    action: Annotated[str, typer.Argument(help="add|remove")],
    value: Annotated[str, typer.Argument()],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
    confidence: Annotated[str | None, typer.Option("--confidence")] = None,
    status: Annotated[
        str | None,
        typer.Option("--status", help="permanent (défaut) ou temporary-context"),
    ] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _profile_preference_command(
        "allergies",
        action,
        value,
        data_dir,
        reason=reason,
        confidence=confidence,
        status=status,
        source=source,
    )
    if _json:
        echo_json({"kind": "allergies", "action": action, "value": normalize_name(value)})


@profile_app.command("dislike")
def profile_dislike(
    action: Annotated[str, typer.Argument(help="add|remove")],
    value: Annotated[str, typer.Argument()],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
    confidence: Annotated[str | None, typer.Option("--confidence")] = None,
    status: Annotated[
        str | None,
        typer.Option("--status", help="permanent (défaut) ou temporary-context"),
    ] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _profile_preference_command(
        "dislikes",
        action,
        value,
        data_dir,
        reason=reason,
        confidence=confidence,
        status=status,
        source=source,
    )
    if _json:
        echo_json({"kind": "dislikes", "action": action, "value": normalize_name(value)})


@profile_app.command("forbid")
def profile_forbid(
    action: Annotated[str, typer.Argument(help="add|remove")],
    value: Annotated[str, typer.Argument()],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
    confidence: Annotated[str | None, typer.Option("--confidence")] = None,
    status: Annotated[
        str | None,
        typer.Option("--status", help="permanent (défaut) ou temporary-context"),
    ] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _profile_preference_command(
        "forbidden",
        action,
        value,
        data_dir,
        reason=reason,
        confidence=confidence,
        status=status,
        source=source,
    )
    if _json:
        echo_json({"kind": "forbidden", "action": action, "value": normalize_name(value)})


@profile_app.command("like")
def profile_like(
    action: Annotated[str, typer.Argument(help="add|remove")],
    value: Annotated[str, typer.Argument()],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
    confidence: Annotated[str | None, typer.Option("--confidence")] = None,
    status: Annotated[
        str | None,
        typer.Option("--status", help="permanent (défaut) ou temporary-context"),
    ] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _profile_preference_command(
        "likes",
        action,
        value,
        data_dir,
        reason=reason,
        confidence=confidence,
        status=status,
        source=source,
    )
    if _json:
        echo_json({"kind": "likes", "action": action, "value": normalize_name(value)})


@profile_app.command("accept-recipe")
def profile_accept_recipe(
    action: Annotated[str, typer.Argument(help="add|remove")],
    value: Annotated[str, typer.Argument()],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
    confidence: Annotated[str | None, typer.Option("--confidence")] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _profile_preference_command(
        "accepted_recipes",
        action,
        value,
        data_dir,
        reason=reason,
        confidence=confidence,
        source=source,
    )
    if _json:
        echo_json({"kind": "accepted_recipes", "action": action, "value": normalize_name(value)})


@profile_app.command("reject-recipe")
def profile_reject_recipe(
    action: Annotated[str, typer.Argument(help="add|remove")],
    value: Annotated[str, typer.Argument()],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
    confidence: Annotated[str | None, typer.Option("--confidence")] = None,
    status: Annotated[
        str | None,
        typer.Option("--status", help="permanent (défaut) ou temporary-context"),
    ] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _profile_preference_command(
        "rejected_recipes",
        action,
        value,
        data_dir,
        reason=reason,
        confidence=confidence,
        status=status,
        source=source,
    )
    if _json:
        echo_json({"kind": "rejected_recipes", "action": action, "value": normalize_name(value)})


@pantry_app.command("init")
def pantry_init(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    force: Annotated[bool, typer.Option("--force")] = False,
    output_format: OutputFormat = "text",
) -> None:
    path = pantry_path(data_dir)
    if path.exists() and not force:
        if normalize_output_format(output_format) == "json":
            echo_json({"path": str(path), "created": False})
            return
        typer.echo(f"Stock déjà présent : {path}")
        return
    dump_yaml(path, Pantry())
    if normalize_output_format(output_format) == "json":
        echo_json({"path": str(path), "created": True})
        return
    typer.echo(f"Stock créé : {path}")


@pantry_app.command("list")
def pantry_list(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    pantry = load_pantry(data_dir)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "items": [
                    {
                        "name": i.name,
                        "quantity": i.quantity,
                        "unit": i.unit,
                        "min_quantity": i.min_quantity,
                        "min_unit": i.min_unit,
                    }
                    for i in pantry.items
                ]
            }
        )
        return
    if not pantry.items:
        typer.echo("Stock vide")
        return
    for item in pantry.items:
        line = f"- {format_item(item)}"
        if item.min_quantity is not None:
            min_unit = item.min_unit or item.unit or ""
            line += f" (min {item.min_quantity:g}{(' ' + min_unit) if min_unit else ''})"
        typer.echo(line)
    low = low_stock_items(pantry)
    if low:
        echo_items("\nAlerte réachat:", low)


@pantry_app.command("add")
def pantry_add(
    name: Annotated[str, typer.Argument()],
    quantity: Annotated[float | None, typer.Option("--quantity", "-q", min=0)] = None,
    unit: Annotated[str | None, typer.Option("--unit", "-u")] = None,
    minimum: Annotated[
        str | None, typer.Option("--min", help="Seuil de réachat, ex: 300g ou 1kg")
    ] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    pantry = load_pantry(data_dir)
    min_quantity = None
    min_unit = None
    if minimum is not None:
        min_quantity, min_unit = parse_quantity_unit(minimum)
    item = ShoppingItem(
        name=name, quantity=quantity, unit=unit, min_quantity=min_quantity, min_unit=min_unit
    )
    matched = False
    for existing in pantry.items:
        if existing.name == item.name and existing.unit == item.unit:
            matched = True
            if existing.quantity is None or item.quantity is None:
                existing.quantity = item.quantity
            else:
                existing.quantity += item.quantity
            if min_quantity is not None:
                existing.min_quantity = min_quantity
                existing.min_unit = min_unit or unit
            break
    if not matched:
        pantry.items.append(item)
    save_pantry(data_dir, pantry)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "added": {"name": item.name, "quantity": item.quantity, "unit": item.unit},
                "count": len(pantry.items),
            }
        )
        return
    typer.echo(f"Stock ajouté : {format_item(item)}")


@pantry_app.command("remove")
def pantry_remove(
    name: Annotated[str, typer.Argument()],
    quantity: Annotated[float | None, typer.Option("--quantity", "-q", min=0)] = None,
    unit: Annotated[str | None, typer.Option("--unit", "-u")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    pantry = load_pantry(data_dir)
    item = ShoppingItem(name=name, quantity=quantity, unit=unit)
    remaining: list[ShoppingItem] = []
    removed = False
    for existing in pantry.items:
        if existing.name != item.name or existing.unit != item.unit:
            remaining.append(existing)
            continue
        removed = True
        if quantity is None or existing.quantity is None:
            continue
        new_quantity = existing.quantity - quantity
        if new_quantity > 0:
            existing.quantity = new_quantity
            remaining.append(existing)
    pantry.items = remaining
    save_pantry(data_dir, pantry)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "removed": removed,
                "item": {"name": item.name, "quantity": item.quantity, "unit": item.unit},
                "count": len(pantry.items),
            }
        )
        return
    if removed:
        typer.echo(f"Stock retiré : {format_item(item)}")
    else:
        typer.echo(f"Stock introuvable : {format_item(item)}")


@pantry_app.command("need")
def pantry_need(
    recipe: Annotated[Path, typer.Argument(help="YAML recette: {name, ingredients}")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    missing = subtract_pantry(recipe_items(load_recipe_file(recipe)), load_pantry(data_dir))
    if normalize_output_format(output_format) == "json":
        echo_json(
            {"missing": [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in missing]}
        )
        return
    echo_items("Manquant:", missing)


@pantry_app.command("consume")
def pantry_consume(
    recipe: Annotated[Path, typer.Argument(help="YAML recette: {name, ingredients}")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    requested = recipe_items(load_recipe_file(recipe))
    updated, missing = consume_pantry(requested, load_pantry(data_dir))
    save_pantry(data_dir, updated)
    if normalize_output_format(output_format) == "json":
        consumed = subtract_pantry(requested, Pantry(items=missing))
        echo_json(
            {
                "consumed": [
                    {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in consumed
                ],
                "missing": [
                    {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in missing
                ],
                "low_stock": [
                    {"name": i.name, "quantity": i.quantity, "unit": i.unit}
                    for i in low_stock_items(updated)
                ],
            }
        )
        return
    consumed = subtract_pantry(requested, Pantry(items=missing))
    echo_items("Consommé:", consumed)
    if missing:
        echo_items("\nManquant:", missing)
    low = low_stock_items(updated)
    if low:
        echo_items("\nAlerte réachat:", low)


@shopping_app.command("from-recipe")
def shopping_from_recipe(
    recipe: Annotated[str, typer.Argument(help="YAML recette ou nom d'une recette du foyer")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
    prices: Annotated[Path | None, typer.Option("--prices", help="YAML: offers: [...]")] = None,
    mode: Annotated[
        PriceMode,
        typer.Option(
            "--mode",
            help="Stratégie prix : simple (prix payé), economic (prix/kg), hybrid (défaut)",
        ),
    ] = PriceMode.HYBRID,
    max_stores: Annotated[int, typer.Option("--max-stores", min=1)] = 2,
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
) -> None:
    items = subtract_pantry(
        recipe_items(resolve_recipe_arg(recipe, data_dir)), load_pantry(data_dir)
    )
    if normalize_output_format(output_format) == "json":
        payload: dict = {
            "items": [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items]
        }
        if prices is not None and items:
            comparison = normalize_compare_by(compare_by)
            try:
                rec = recommend_basket(
                    items,
                    load_offers(prices),
                    mode=mode,
                    max_stores=max_stores,
                    compare_by=comparison,
                    brand_preferences=load_brand_preferences(data_dir),
                )
                payload["recommendation"] = {"stores": rec.stores, "total": rec.total}
            except Exception as exc:
                typer.echo(f"Recommandation indisponible: {exc}", err=True)
        echo_json(payload)
        return
    echo_items("Liste à acheter:", items)
    if prices is None or not items:
        return
    comparison = normalize_compare_by(compare_by)
    recommendation = recommend_basket(
        items,
        load_offers(prices),
        mode=mode,
        max_stores=max_stores,
        compare_by=comparison,
        brand_preferences=load_brand_preferences(data_dir),
    )
    echo_recommendation(
        items=items,
        recommendation_items=recommendation.by_item,
        mode=recommendation.mode,
        stores=recommendation.stores,
        total=recommendation.total,
        savings_vs_best_single=recommendation.savings_vs_best_single,
        reason=recommendation.reason,
        compare_by=comparison,
    )


def _split_stores(values: list[str] | None) -> list[str]:
    """Découpe les valeurs répétables et les listes séparées par des virgules."""
    out: list[str] = []
    for value in values or []:
        for part in str(value).split(","):
            cleaned = " ".join(part.split())
            if cleaned:
                out.append(cleaned)
    return out


def _apply_store_toggles(
    data_dir: Path,
    household: HouseholdProfile | None,
    *,
    enable: list[str] | None,
    disable: list[str] | None,
) -> HouseholdProfile | None:
    """Applique les bascules d'enseignes au foyer actif et le persiste."""
    if not enable and not disable:
        return household
    if household is None:
        raise typer.BadParameter("aucun foyer actif : créez-en un avec `panier profile create`")
    updated = household
    for store in _split_stores(enable):
        updated = toggle_store(updated, store, enabled=True)
    for store in _split_stores(disable):
        updated = toggle_store(updated, store, enabled=False)
    save_household(data_dir, updated)
    return updated


def _echo_profile_hint(detail: str, profile: str) -> None:
    """Erreur de profil Managed Browser : afficher le correctif concret."""
    lowered = detail.lower()
    if "unknown managed_browser profile" not in lowered and "http 404" not in lowered:
        return
    typer.echo(
        f"→ profil « {profile} » absent côté daemon : crée-le "
        "(POST /managed/profiles/ensure) ou passe --profile <profil existant> "
        "(courses, courses-auchan, courses-carrefour, courses-intermarche, courses-superu).",
        err=True,
    )


def _default_drive(data_dir: Path) -> str:
    """Premier drive actif du foyer, sinon leclerc (compat historique)."""
    household = load_active_household(data_dir)
    enabled = sorted(household.enabled_stores()) if household is not None else []
    return enabled[0] if enabled else "leclerc"


@drive_app.command("select")
def drive_select(
    enable: Annotated[
        list[str] | None,
        typer.Option("--enable", help="Enseigne à activer dans le foyer (répétable)"),
    ] = None,
    disable: Annotated[
        list[str] | None,
        typer.Option("--disable", help="Enseigne à désactiver dans le foyer (répétable)"),
    ] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Active/désactive des enseignes sans requête géographique."""
    household = load_active_household(data_dir)
    household = _apply_store_toggles(data_dir, household, enable=enable, disable=disable)
    enabled = sorted(household.enabled_stores()) if household is not None else []
    disabled = sorted(household.disabled_stores()) if household is not None else []
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "household": household.name if household is not None else None,
                "enabled_stores": enabled,
                "disabled_stores": disabled,
            }
        )
        return
    if household is None:
        typer.echo("Aucun foyer actif : aucune sélection à afficher.")
        return
    typer.echo(f"Foyer: {household.name}")
    typer.echo(f"Actives: {', '.join(enabled) if enabled else 'aucune'}")
    typer.echo(f"Désactivées: {', '.join(disabled) if disabled else 'aucune'}")


@drive_app.command("zone")
def drive_zone_command(
    query: Annotated[
        str | None,
        typer.Argument(help="Code postal ou ville (défaut : zone du foyer actif)"),
    ] = None,
    radius: Annotated[
        float | None,
        typer.Option(
            "--radius",
            min=0.5,
            max=MAX_RADIUS_KM,
            help="Rayon de recherche en km (défaut : rayon du foyer, sinon 20)",
        ),
    ] = None,
    enable: Annotated[
        list[str] | None,
        typer.Option("--enable", help="Enseigne à activer dans le foyer (répétable)"),
    ] = None,
    disable: Annotated[
        list[str] | None,
        typer.Option("--disable", help="Enseigne à désactiver dans le foyer (répétable)"),
    ] = None,
    show_all: Annotated[
        bool,
        typer.Option("--all", help="Afficher aussi les magasins hors panier (bruit)"),
    ] = False,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Découvre les drives d'une zone et met à jour la sélection du foyer."""
    household = _apply_store_toggles(
        data_dir,
        load_active_household(data_dir),
        enable=enable,
        disable=disable,
    )
    resolved_query = (query or "").strip() or (household.geo_zone if household else "") or ""
    if not resolved_query:
        raise typer.BadParameter(
            "aucune zone : fournir un code postal/ville ou renseigner la zone du foyer "
            "(profile set --geo-zone)"
        )
    resolved_radius = (
        radius
        if radius is not None
        else (
            household.geo_radius_km if household and household.geo_radius_km else DEFAULT_RADIUS_KM
        )
    )
    try:
        zone = drive_zone(
            resolved_query,
            radius_km=resolved_radius,
            household=household,
            cache_dir=data_dir / ZONE_CACHE_SUBDIR,
        )
    except ZoneError as exc:
        typer.echo(f"Zone indisponible: {exc}", err=True)
        raise typer.Exit(1) from exc
    if normalize_output_format(output_format) == "json":
        payload = zone.as_dict()
        payload["household"] = household.name if household is not None else None
        echo_json(payload)
        return
    typer.echo(f"Zone: {zone.location.label} — rayon {zone.radius_km:g} km")
    if not zone.candidates:
        typer.echo("Aucun magasin trouvé dans ce rayon.")
        return
    typer.echo("")
    visible = (
        zone.candidates
        if show_all
        else [c for c in zone.candidates if _zone_state_label(c) != "hors panier"]
    )
    hidden = len(zone.candidates) - len(visible)
    for candidate in visible:
        state = _zone_state_label(candidate)
        store = candidate.store or "—"
        address = f" — {candidate.address}" if candidate.address else ""
        typer.echo(
            f"{candidate.distance_km:5.1f} km  {store:12} {candidate.name}{address}  [{state}]"
        )
    if hidden:
        typer.echo(f"… {hidden} magasin(s) hors panier masqué(s) — --all pour tout afficher")
    # Une enseigne peut avoir plusieurs magasins dans le rayon : la sélection
    # porte sur l'enseigne, pas sur chaque point de vente.
    selected = list(dict.fromkeys(c.store for c in zone.candidates if c.selected and c.store))
    typer.echo("")
    if zone.suggested_stores:
        typer.echo(f"Suggérés: {', '.join(zone.suggested_stores)}")
    typer.echo(f"Actives: {', '.join(selected) if selected else 'aucune'}")
    if household is None:
        typer.echo("Aucun foyer actif : la sélection n'est pas persistée.")
    else:
        typer.echo(
            "Activer/désactiver : panier drive zone <zone> --enable <enseigne> --disable <enseigne>"
        )


def _zone_state_label(candidate: DriveCandidate) -> str:
    # Un point de vente non collectable (« espace culturel » Leclerc, Lidl…)
    # reste hors panier même si son enseigne est désactivée dans le foyer.
    if not candidate.collectable:
        return "hors panier"
    if candidate.enabled is True:
        return "active"
    if candidate.enabled is False:
        return "désactivée"
    return "disponible"


@drive_app.command("plan")
def drive_plan(
    shopping_list: Annotated[
        Path | None, typer.Argument(help="YAML: items: [...] (ou utiliser --items)")
    ] = None,
    items_text: Annotated[
        str | None,
        typer.Option("--items", help="Articles séparés par des virgules (alternative au YAML)"),
    ] = None,
    drive: Annotated[
        str | None,
        typer.Option("--drive", help="Nom du drive cible (défaut : premier drive actif)"),
    ] = None,
    data_dir: Annotated[
        Path, typer.Option("--data-dir", help="Répertoire données Panier")
    ] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Génère les requêtes de recherche produit à lancer sur un drive."""
    drive = drive or _default_drive(data_dir)
    items = _resolve_collect_items(shopping_list, items_text)
    catalog = load_catalog(data_dir)
    if normalize_output_format(output_format) == "json":
        plan = build_drive_search_plan(items, drive, catalog=catalog)
        echo_json(
            {
                "drive": drive,
                "items": [
                    {
                        "name": e.item.name,
                        "quantity": e.item.quantity,
                        "unit": e.item.unit,
                        "query": e.query,
                        "confidence": e.confidence,
                    }
                    for e in plan
                ],
            }
        )
        return
    echo_items("Liste drive:", items)
    typer.echo("\nRecherches à lancer:")
    for entry in build_drive_search_plan(items, drive, catalog=catalog):
        typer.echo(f"- {format_item(entry.item)} -> {entry.query} ({entry.confidence})")


@drive_app.command("open")
def drive_open(
    shopping_list: Annotated[
        Path | None, typer.Argument(help="YAML: items: [...] (ou utiliser --items)")
    ] = None,
    items_text: Annotated[
        str | None,
        typer.Option("--items", help="Articles séparés par des virgules (alternative au YAML)"),
    ] = None,
    drive: Annotated[
        str | None,
        typer.Option("--drive", help="Nom du drive cible (défaut : premier drive actif)"),
    ] = None,
    profile: Annotated[str, typer.Option("--profile", help="Profil Managed Browser")] = "courses",
    site: Annotated[str | None, typer.Option("--site", help="Site Managed Browser")] = None,
    browser_command: Annotated[
        str | None,
        typer.Option("--browser-command", help="Commande wrapper Managed Browser"),
    ] = None,
    data_dir: Annotated[
        Path, typer.Option("--data-dir", help="Répertoire données Panier")
    ] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Ouvre les recherches du plan dans le Managed Browser."""
    drive = drive or _default_drive(data_dir)
    items = _resolve_collect_items(shopping_list, items_text)
    if normalize_output_format(output_format) == "json":
        echo_json({"drive": drive, "items": [{"name": i.name} for i in items]})
        return
    _activate_store_urls(data_dir)
    catalog = load_catalog(data_dir)
    browser = ManagedBrowserClient(
        command=browser_command,
        profile=_drive_profile(data_dir, site or drive, profile),
        site=site or drive,
    )
    try:
        results = open_drive_searches(items, drive, browser, catalog=catalog)
    except ManagedBrowserError as exc:
        typer.echo(f"Erreur Managed Browser: {exc}", err=True)
        _echo_profile_hint(str(exc), _drive_profile(data_dir, site or drive, profile))
        raise typer.Exit(1) from exc

    typer.echo("Recherches ouvertes dans Managed Browser:")
    for result in results:
        tab_id = result.browser_result.data.get("tabId") or result.browser_result.data.get(
            "currentTabId"
        )
        suffix = f" [tab {tab_id}]" if tab_id else ""
        typer.echo(f"- {format_item(result.entry.item)} -> {result.url}{suffix}")


@drive_app.command("pick")
def drive_pick(
    shopping_list: Annotated[Path, typer.Argument(help="YAML: items: [...]")],
    prices: Annotated[Path, typer.Argument(help="YAML: offers: [...]")],
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Choisit le meilleur produit par article parmi des offres collectées."""
    items = read_shopping_items(shopping_list)
    offers = load_offers(prices)
    comparison = normalize_compare_by(compare_by)
    if normalize_output_format(output_format) == "json":
        picks = []
        for item in items:
            chosen = best_offer_for_item(item, offers, compare_by=comparison)
            picks.append(
                {
                    "item": item.name,
                    "product": chosen.offer.product if chosen else None,
                    "price": chosen.offer.price if chosen else None,
                    "store": chosen.offer.store if chosen else None,
                }
            )
        echo_json({"picks": picks})
        return
    items, offers, _constraints = prepare_items_and_offers(items, offers, data_dir)
    typer.echo("Meilleurs produits:")
    for item in items:
        chosen = best_offer_for_item(item, offers, compare_by=comparison)
        if chosen is None:
            typer.echo(f"- {format_item(item)}: aucune offre")
            continue
        typer.echo(
            f"- {format_item(item)}: {chosen.offer.product} — {chosen.offer.store} — "
            f"{format_offer_price(chosen.offer, item, comparison)} "
            f"(score {chosen.score:.2f}; {chosen.reason})"
        )


@drive_app.command("basket")
def drive_basket(
    item: Annotated[
        list[str] | None,
        typer.Option("--item", help="Article à comparer (répétable ou CSV)"),
    ] = None,
    items_text: Annotated[
        str, typer.Option("--items", help="Articles séparés par des virgules")
    ] = "",
    store: Annotated[
        list[str] | None,
        typer.Option("--store", help="Enseigne à comparer (répétable) ; vide = foyer actif"),
    ] = None,
    since: Annotated[
        str, typer.Option("--since", help="Fenêtre d'historique ex. 7d, 30d, 90d")
    ] = "90d",
    mode: Annotated[
        PriceMode,
        typer.Option(
            "--mode",
            help="Stratégie prix : simple (prix payé), economic (prix/kg), hybrid (défaut)",
        ),
    ] = PriceMode.HYBRID,
    max_stores: Annotated[
        int, typer.Option("--max-stores", min=1, max=6, help="Nombre max de drives (défaut : 2)")
    ] = 2,
    compare_by: Annotated[
        str,
        typer.Option("--compare-by", help="Critère : price (défaut) ou unit-price (prix au kg/L)"),
    ] = "price",
    include_disabled: Annotated[
        bool,
        typer.Option("--include-disabled", help="Comparer aussi les enseignes désactivées"),
    ] = False,
    min_order: Annotated[
        list[str] | None,
        typer.Option(
            "--min-order",
            help="Minimum de commande, format enseigne=montant (répétable ; défaut = foyer)",
        ),
    ] = None,
    add_to_cart: Annotated[
        bool,
        typer.Option(
            "--add-to-cart",
            help="Pousse le panier recommandé dans le drive réel via Managed Browser.",
        ),
    ] = False,
    remove_from_cart: Annotated[
        bool,
        typer.Option(
            "--remove-from-cart",
            help="Retire le panier recommandé du drive réel (symétrique de --add-to-cart).",
        ),
    ] = False,
    cart_dry_run: Annotated[
        bool,
        typer.Option(
            "--cart-dry-run/--cart-live",
            help="Dry-run par défaut : cherche et vérifie les produits sans rien insérer.",
        ),
    ] = True,
    profile: Annotated[str, typer.Option("--profile", help="Profil Managed Browser")] = "courses",
    browser_command: Annotated[
        str | None,
        typer.Option("--browser-command", help="Commande wrapper Managed Browser"),
    ] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Compare un panier sur les drives retenus, à partir des prix collectés."""
    _activate_store_urls(data_dir)
    _household = load_active_household(data_dir)
    min_orders: dict[str, float] = (
        dict(_household.store_min_order_eur) if _household is not None else {}
    )
    for entry in min_order or []:
        if "=" not in entry:
            raise typer.BadParameter(f"--min-order attend enseigne=montant, reçu {entry!r}")
        store_key_text, amount_text = entry.split("=", 1)
        try:
            min_orders[normalize_name(store_key_text).replace(" ", "")] = float(
                amount_text.replace(",", ".")
            )
        except ValueError as exc:
            raise typer.BadParameter(f"--min-order invalide : {entry!r}") from exc
    try:
        shopping = parse_items(item, extra=items_text)
        payload = compare_from_history(
            data_dir,
            shopping,
            stores=store,
            since=since,
            mode=mode,
            max_stores=max_stores,
            compare_by=compare_by,
            include_disabled=include_disabled,
            store_min_order_eur=min_orders,
        )
    except DriveBasketError as exc:
        typer.echo(f"Panier drive indisponible: {exc}", err=True)
        raise typer.Exit(1) from exc
    if add_to_cart and remove_from_cart:
        raise typer.BadParameter(
            "Choisis soit --add-to-cart soit --remove-from-cart, pas les deux."
        )
    is_json = normalize_output_format(output_format) == "json"
    cart_payload: dict | None = None
    if add_to_cart or remove_from_cart:
        action = "remove" if remove_from_cart else "add"
        grouped_lines = cart_lines_from_basket(payload)
        if not grouped_lines:
            typer.echo("Aucun produit recommandé : rien à pousser au panier.", err=True)
            raise typer.Exit(1)
        if not is_json:
            echo_cart_plan(grouped_lines, action=action)
        results: dict[str, dict] = {}
        for store_name, lines in grouped_lines.items():
            try:
                store_results = _run_cart_action(
                    action,
                    {store_name: lines},
                    profile=profile,
                    browser_command=browser_command,
                    dry_run=cart_dry_run,
                    quiet=is_json,
                    data_dir=data_dir,
                )
            except ManagedBrowserError as exc:
                operation = "Retrait" if remove_from_cart else "Ajout"
                typer.echo(f"{operation} panier {store_name} indisponible: {exc}", err=True)
                continue
            results.update(store_results)
        run_path = _persist_cart_run(
            data_dir,
            action=action,
            dry_run=cart_dry_run,
            grouped_lines=grouped_lines,
            results=results,
        )
        cart_payload = {
            "action": action,
            "dry_run": cart_dry_run,
            "run_file": str(run_path),
            "stores": sorted(grouped_lines),
            "results": results,
        }
        if not is_json:
            typer.echo(f"Run panier sauvegardé: {run_path}")
    if is_json:
        if cart_payload is not None:
            payload["cart"] = cart_payload
        echo_json(payload)
        return

    def eur(value: float) -> str:
        return f"{value:.2f} €"

    typer.echo(f"Panier drive — {len(payload['items'])} article(s), fenêtre {since}")
    for store_name, info in (payload.get("min_orders") or {}).items():
        minimum = info.get("min_order_eur")
        basket = info.get("known_basket_eur")
        shortfall = info.get("shortfall_eur")
        if basket is None:
            typer.echo(f"  Minimum {store_name}: {minimum:.2f} € (panier inconnu)")
        elif shortfall:
            typer.echo(
                f"  Minimum {store_name}: {minimum:.2f} € — il manque {shortfall:.2f} € "
                f"(panier connu {basket:.2f} €)"
            )
        else:
            typer.echo(f"  Minimum {store_name}: {minimum:.2f} € — atteint ({basket:.2f} €)")
    typer.echo("")
    for entry in payload["stores"]:
        state = (
            "active"
            if entry["enabled"] is True
            else "désactivée"
            if entry["enabled"] is False
            else "non choisie"
        )
        coverage_text = f"{entry['items_covered']}/{entry['items_total']} articles"
        typer.echo(
            f"- {entry['store']:12} [{state}] {coverage_text} · "
            f"{entry['offers_count']} offres · dernier relevé {entry['last_collected_at'] or '—'}"
        )
        if entry["items_missing"]:
            typer.echo(f"    manquants: {', '.join(entry['items_missing'])}")
    typer.echo("")
    for option in payload["options"]:
        stores = " + ".join(option["stores"])
        suffix = " [split]" if len(option["stores"]) > 1 else ""
        if option["complete"] and option["total"] is not None:
            typer.echo(f"{stores}: {eur(option['total'])}{suffix}")
        else:
            missing = ", ".join(option["missing_items"]) or "—"
            typer.echo(f"{stores}: incomplet (manquants: {missing})")
    recommendation = payload["recommendation"]
    typer.echo("")
    if recommendation is not None:
        stores = " + ".join(recommendation["stores"])
        typer.echo(f"Recommandation: {stores} — {eur(recommendation['total'])}")
        typer.echo(recommendation["reason"])
        for line in recommendation["by_item"]:
            typer.echo(
                f"  - {line['item']}: {line['product']} — {line['store']} — {eur(line['price'])}"
            )
    else:
        typer.echo(f"Pas de recommandation: {payload['error']}")
    if payload["missing_items"]:
        typer.echo("")
        typer.echo("Articles sans aucune offre: " + ", ".join(payload["missing_items"]))


def _drives_for_zone(data_dir: Path, query: str, radius_km: float) -> list[str]:
    """Drives à collecter pour une zone : sélection du foyer, sinon suggestion.

    La sélection manuelle prime toujours : si le foyer a activé des enseignes,
    seules celles présentes dans le rayon sont collectées. Sans activation
    explicite, on retombe sur la présélection automatique (les drives
    collectables les plus proches).
    """
    household = load_active_household(data_dir)
    zone_result = drive_zone(
        query, radius_km=radius_km, household=household, cache_dir=data_dir / ZONE_CACHE_SUBDIR
    )
    if household is not None:
        enabled = household.enabled_stores()
        if enabled:
            # Plusieurs magasins d'une même enseigne dans le rayon : la collecte
            # porte sur l'ENSEIGNE, pas sur chaque point de vente.
            chosen = list(
                dict.fromkeys(
                    c.store for c in zone_result.candidates if c.store and c.store in enabled
                )
            )
            if chosen:
                return chosen
    return list(dict.fromkeys(zone_result.suggested_stores))


def _resolve_collect_drives(
    collect: str | None,
    zone_query: str | None,
    radius_km: float,
    data_dir: Path,
) -> list[str]:
    """Drives à collecter depuis `--collect` ou depuis `--zone` (exclusif)."""
    if zone_query is not None:
        return _drives_for_zone(data_dir, zone_query, radius_km)
    if collect:
        return [drive.strip() for drive in collect.split(",") if drive.strip()]
    return []


def _collect_zone_drives(
    *,
    items: list[ShoppingItem],
    zone_query: str,
    radius_km: float,
    profile: str,
    browser_command: str | None,
    max_results: int,
    update_cache: bool,
    data_dir: Path,
    output: Path | None,
    json_output: bool,
) -> None:
    """Collecte un panier sur les drives actifs autour d'une zone.

    Les statuts de collecte (cache, échecs) sont écrits sur stderr en mode JSON
    pour ne pas corrompre le document machine.
    """
    try:
        drives = _drives_for_zone(data_dir, zone_query, radius_km)
    except ZoneError as exc:
        typer.echo(f"Zone indisponible: {exc}", err=True)
        raise typer.Exit(1) from exc
    if not drives:
        typer.echo("Aucun drive collectable dans ce rayon.", err=True)
        raise typer.Exit(1)
    if not json_output:
        typer.echo(f"Drives collectés: {', '.join(drives)}")
    sink = io.StringIO()
    buffer = contextlib.redirect_stdout(sink) if json_output else contextlib.nullcontext()
    with buffer:
        offers, had_failure, cache_report = collect_offers_with_cache(
            items,
            drives,
            profile=profile,
            browser_command=browser_command,
            max_results=max_results,
            catalog=load_catalog(data_dir),
            data_dir=data_dir,
        )
    if json_output:
        statuses = sink.getvalue().strip()
        if statuses:
            typer.echo(statuses, err=True)
    if update_cache:
        add_offers_to_cache(data_dir, offers)
        if not json_output:
            typer.echo(f"Cache prix mis à jour: {price_cache_path(data_dir)}")
    for drive in drives:
        collected = [offer for offer in offers if normalize_name(offer.store) == drive]
        if collected:
            _record_history(data_dir, drive, collected)
    payload = {
        "zone": zone_query,
        "radius_km": radius_km,
        "drives": drives,
        "offers": [offer.model_dump(mode="json") for offer in offers],
        "count": len(offers),
        "cache": [{"store": store, **info} for store, info in sorted(cache_report.items())],
        "had_failure": had_failure,
        "output": str(output) if output else None,
    }
    if json_output:
        echo_json(payload)
        return
    if had_failure:
        typer.echo("Collecte partielle: au moins un drive a échoué.", err=True)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            yaml.safe_dump({"offers": payload["offers"]}, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        typer.echo(f"Offres collectées: {len(offers)} -> {output}")
        return
    typer.echo(yaml.safe_dump({"offers": payload["offers"]}, allow_unicode=True, sort_keys=False))


@drive_app.command("slots")
def drive_slots(
    store: Annotated[
        str,
        typer.Option("--store", help="Enseigne: carrefour, leclerc, superu, auchan, intermarche"),
    ] = "carrefour",
    date: Annotated[
        str | None, typer.Option("--date", help="Jour à réserver, ex. 'Mar 1 Déc'")
    ] = None,
    time: Annotated[str | None, typer.Option("--time", help="Créneau, ex. '09:30 - 10:00'")] = None,
    confirm: Annotated[
        bool, typer.Option("--confirm", help="Réserver réellement le créneau")
    ] = False,
    profile: Annotated[str, typer.Option("--profile")] = "courses",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Liste (ou réserve) les créneaux drive disponibles.

    Lecture seule par défaut. La réservation exige `--confirm` ET `--date`/`--time`.
    Seul Carrefour a un lecteur validé en live ; les autres enseignes utilisent
    un lecteur générique qui signale explicitement l'absence de sélecteur détecté.
    """
    from panier.slots import list_or_book_slots, slot_store_info, slot_store_names

    normalized = canonical_drive_name(store)
    try:
        slot_store_info(normalized)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    household = load_active_household(data_dir)
    url = household.store_url_for(normalized) if household is not None else None
    if not url:
        url = (
            store_base_url(normalized)
            or _DEFAULT_SLOT_URLS.get(normalized)
            or _DRIVE_BASE_URLS.get(normalized)
        )
    if not url:
        raise typer.BadParameter(
            f"aucune URL connue pour {normalized!r} ; ajoutez --store-url dans profile edit."
        )
    accounts = (household.drive_accounts if household is not None else {}) or {}
    browser_profile = accounts.get(normalized) or managed_browser_profile_for_drive(
        profile, normalized
    )
    dry_run = not (confirm and date and time)
    result = list_or_book_slots(
        store=normalized,
        url=url,
        profile=browser_profile,
        date=date,
        time=time,
        dry_run=dry_run,
    )
    if normalize_output_format(output_format) == "json":
        echo_json(result)
        return
    if not result.get("ok"):
        typer.echo(f"Échec: {result.get('error') or result.get('note')}", err=True)
        raise typer.Exit(code=1)
    if dry_run:
        slots = result.get("slots") or []
        typer.echo(f"Créneaux {normalized} — {len(slots)} disponible(s)")
        for slot in slots:
            typer.echo(f"  {slot}")
        if result.get("note"):
            typer.echo(f"Note: {result['note']}")
        if normalized not in {"carrefour"}:
            typer.echo(
                f"Lecteur générique (non validé en live) ; enseignes supportées : {', '.join(slot_store_names())}."
            )
        typer.echo("Lecture seule : ajoutez --date/--time et --confirm pour réserver.")
    else:
        typer.echo(
            f"Créneau réservé: {date} {time}"
            if result.get("booked")
            else "Réservation non confirmée"
        )


@drive_app.command("collect")
def drive_collect(
    shopping_list: Annotated[
        Path | None, typer.Argument(help="YAML: items: [...] (ou utiliser --items)")
    ] = None,
    items_text: Annotated[
        str | None,
        typer.Option(
            "--items",
            help="Articles séparés par des virgules (alternative au fichier YAML) — ex. riz,thon,courgettes",
        ),
    ] = None,
    drive: Annotated[
        str | None,
        typer.Option("--drive", help="Nom du drive cible (défaut : premier drive actif)"),
    ] = None,
    zone: Annotated[
        str | None,
        typer.Option("--zone", help="Code postal ou ville : collecte les drives du rayon"),
    ] = None,
    radius: Annotated[
        float,
        typer.Option("--radius", min=0.5, max=MAX_RADIUS_KM, help="Rayon de la zone en km"),
    ] = DEFAULT_RADIUS_KM,
    profile: Annotated[str, typer.Option("--profile", help="Profil Managed Browser")] = "courses",
    site: Annotated[str | None, typer.Option("--site", help="Site Managed Browser")] = None,
    browser_command: Annotated[
        str | None,
        typer.Option("--browser-command", help="Commande wrapper Managed Browser"),
    ] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    max_results: Annotated[int, typer.Option("--max-results", min=1)] = 5,
    update_cache: Annotated[bool, typer.Option("--update-cache/--no-update-cache")] = False,
    data_dir: Annotated[
        Path, typer.Option("--data-dir", help="Répertoire données Panier")
    ] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    """Collecte les offres réelles d'un drive (ou d'une zone) via Managed Browser."""
    drive = drive or _default_drive(data_dir)
    _activate_store_urls(data_dir)
    _json_collect = normalize_output_format(output_format) == "json"
    items = _resolve_collect_items(shopping_list, items_text)
    if zone is not None:
        _collect_zone_drives(
            items=items,
            zone_query=zone,
            radius_km=radius,
            profile=profile,
            browser_command=browser_command,
            max_results=max_results,
            update_cache=update_cache,
            data_dir=data_dir,
            output=output,
            json_output=normalize_output_format(output_format) == "json",
        )
        return
    resolved_profile = managed_browser_profile_for_drive(
        _drive_profile(data_dir, site or drive, profile), site or drive
    )
    catalog = load_catalog(data_dir)
    browser = ManagedBrowserClient(
        command=browser_command,
        profile=resolved_profile,
        site=site or drive,
    )
    try:
        offers = _collect_drive_offers_with_optional_catalog(
            items, drive, browser, max_results=max_results, catalog=catalog
        )
    except ManagedBrowserError as exc:
        typer.echo(f"Erreur Managed Browser: {exc}", err=True)
        _echo_profile_hint(str(exc), resolved_profile)
        raise typer.Exit(1) from exc

    if update_cache:
        add_offers_to_cache(data_dir, offers)
        if not _json_collect:
            typer.echo(f"Cache prix mis à jour: {price_cache_path(data_dir)}")
    if offers:
        _record_history(data_dir, drive, offers)
    payload = {"offers": [offer.model_dump(mode="json") for offer in offers]}
    if _json_collect:
        echo_json(
            {
                "drive": drive,
                "offers": payload["offers"],
                "count": len(offers),
                "output": str(output) if output else None,
            }
        )
        return
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        typer.echo(f"Offres collectées: {len(offers)} -> {output}")
    else:
        typer.echo(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False))


def echo_recipe_cost(cost: RecipeCost) -> None:
    """Affiche le coût d'une recette ; ingrédients non pricés explicites."""
    typer.echo(f"Coût {cost.recipe.name} ({cost.recipe.servings} portions):")
    for entry in cost.costs:
        if entry.price is None:
            typer.echo(f"- {entry.name}: unpriced (aucun prix connu)")
            continue
        source = f"historique {entry.store}" if entry.source == "history" else entry.store
        typer.echo(f"- {entry.name}: {entry.price:.2f} € ({source})")
    if cost.total is not None:
        typer.echo(f"Total: {cost.total:.2f} €")
        per = cost.per_servings()
        if per is not None:
            typer.echo(f"Coût par portion: {per:.2f} €")
    else:
        typer.echo(
            f"Total partiel: {cost.partial_total:.2f} € "
            f"({len(cost.unpriced)} article(s) non pricé(s))"
        )


@recipe_app.command("cost")
def recipe_cost_command(
    name: Annotated[str, typer.Argument()],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    prices: Annotated[
        Path | None,
        typer.Option("--prices", help="YAML prioritaire: offers: [...]"),
    ] = None,
    output_format: OutputFormat = "text",
) -> None:
    recipe = find_recipe(load_recipes(data_dir), name)
    offers = load_offers(prices) if prices is not None else None
    cost = compute_recipe_cost(recipe, data_dir=data_dir, prices_offers=offers)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "recipe": recipe.name,
                "servings": recipe.servings,
                "total": cost.total,
                "partial_total": cost.partial_total if cost.total is None else None,
                "unpriced": cost.unpriced,
                "items": [
                    {
                        "name": entry.name,
                        "price": entry.price,
                        "source": entry.source,
                        "store": entry.store,
                    }
                    for entry in cost.costs
                ],
            }
        )
        return
    echo_recipe_cost(cost)


def _sorted_recipes_by_cost(recipes: list, *, data_dir: Path, prices: Path | None) -> list:
    offers = load_offers(prices) if prices is not None else None
    costs = [
        compute_recipe_cost(recipe, data_dir=data_dir, prices_offers=offers) for recipe in recipes
    ]
    return sorted(costs, key=recipe_cost_sort_key)


def _recipe_cost_suffix(cost: RecipeCost) -> str:
    total = cost.total
    if total is None:
        return " — coût inconnu"
    return f" — {total:.2f} €"


@recipe_app.command("list")
def recipe_list(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    tag: Annotated[str | None, typer.Option("--tag", help="Filtrer par tag")] = None,
    include_tags: Annotated[str | None, typer.Option("--include-tags")] = None,
    exclude_tags: Annotated[str | None, typer.Option("--exclude-tags")] = None,
    max_prep_minutes: Annotated[int | None, typer.Option("--max-prep-minutes", min=1)] = None,
    cost_level: Annotated[str | None, typer.Option("--cost-level")] = None,
    min_balance_score: Annotated[
        int | None, typer.Option("--min-balance-score", min=0, max=100)
    ] = None,
    balanced: Annotated[bool, typer.Option("--balanced", help="Recettes équilibrées")] = False,
    sort_cost: Annotated[
        bool,
        typer.Option("--sort-cost", help="Trier par coût croissant (non pricées en dernier)."),
    ] = False,
    prices: Annotated[
        Path | None,
        typer.Option("--prices", help="YAML prioritaire pour les coûts: offers: [...]"),
    ] = None,
    output_format: OutputFormat = "text",
) -> None:
    _json_rl = normalize_output_format(output_format) == "json"
    if balanced and min_balance_score is None:
        min_balance_score = 70
    include = parse_csv_set(include_tags)
    if tag:
        include = (include or set()) | {normalize_name(tag)}
    recipes = filter_recipes(
        load_recipes(data_dir),
        include_tags=include,
        exclude_tags=parse_csv_set(exclude_tags),
        max_prep_minutes=max_prep_minutes,
        cost_level=cost_level,
        min_balance_score=min_balance_score,
    )
    if _json_rl:
        if sort_cost:
            costs = _sorted_recipes_by_cost(recipes, data_dir=data_dir, prices=prices)
            echo_json(
                {
                    "recipes": [
                        {
                            "name": c.recipe.name,
                            "tags": c.recipe.tags,
                            "servings": c.recipe.servings,
                            "prep_minutes": c.recipe.prep_minutes,
                            "cost_level": c.recipe.cost_level,
                            "total": c.total,
                        }
                        for c in costs
                    ],
                    "count": len(costs),
                }
            )
            return
        echo_json(
            {
                "recipes": [
                    {
                        "name": r.name,
                        "tags": r.tags,
                        "servings": r.servings,
                        "prep_minutes": r.prep_minutes,
                        "cost_level": r.cost_level,
                        "ingredients": [
                            {"name": i.name, "quantity": i.quantity, "unit": i.unit}
                            for i in r.ingredients
                        ],
                    }
                    for r in recipes
                ],
                "count": len(recipes),
            }
        )
        return
    if not recipes:
        typer.echo("Aucune recette")
        return
    if sort_cost:
        costs = _sorted_recipes_by_cost(recipes, data_dir=data_dir, prices=prices)
        for cost in costs:
            tags = f" [{', '.join(cost.recipe.tags)}]" if cost.recipe.tags else ""
            balance = ""
            if balanced or min_balance_score is not None:
                score = score_recipe_balance(cost.recipe)
                balance = f" — équilibre {score.score}/100 ({score.verdict})"
            typer.echo(f"- {cost.recipe.name}{tags}{balance}{_recipe_cost_suffix(cost)}")
        return
    for recipe in recipes:
        tags = f" [{', '.join(recipe.tags)}]" if recipe.tags else ""
        prep = f" ({recipe.prep_minutes} min)" if recipe.prep_minutes is not None else ""
        cost = f" {{{recipe.cost_level}}}" if recipe.cost_level else ""
        balance = ""
        if balanced or min_balance_score is not None:
            score = score_recipe_balance(recipe)
            balance = f" — équilibre {score.score}/100 ({score.verdict})"
        typer.echo(f"- {recipe.name}{tags}{prep}{cost}{balance}")


@recipe_app.command("score")
def recipe_score(
    name: Annotated[str, typer.Argument()],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    recipe = find_recipe(load_recipes(data_dir), name)
    score = score_recipe_balance(recipe)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "recipe": recipe.name,
                "balance": {
                    "score": score.score,
                    "verdict": score.verdict,
                    "details": score.details if hasattr(score, "details") else None,
                },
            }
        )
        return
    typer.echo(recipe.name)
    typer.echo(format_balance_score(score))


@recipe_app.command("add")
def recipe_add(
    source: Annotated[str, typer.Argument(help="Fichier YAML à importer ou nom de recette")],
    ingredients: Annotated[
        list[str] | None,
        typer.Option(
            "--ingredient",
            "-i",
            help="Ingrédient au format nom[:quantité[:unité]], ex: 'emmental râpé:100:g'",
        ),
    ] = None,
    tags: Annotated[list[str] | None, typer.Option("--tag", "-t")] = None,
    servings: Annotated[int, typer.Option("--servings", min=1)] = 1,
    prep_minutes: Annotated[int | None, typer.Option("--prep-minutes", min=1)] = None,
    cost_level: Annotated[str | None, typer.Option("--cost-level")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    source_path = Path(source)
    if source_path.exists():
        new_recipes = read_recipes_file(source_path)
    else:
        parsed_ingredients = [parse_recipe_ingredient(value) for value in ingredients or []]
        if not parsed_ingredients:
            raise typer.BadParameter("Passe un fichier YAML ou ajoute au moins un --ingredient.")
        new_recipes = [
            Recipe(
                name=source,
                servings=servings,
                tags=list(tags or []),
                prep_minutes=prep_minutes,
                cost_level=cost_level,
                ingredients=parsed_ingredients,
            )
        ]

    recipes = load_recipes(data_dir) if recipes_path(data_dir).exists() else []
    existing = {normalize_name(recipe.name) for recipe in recipes}
    for recipe in new_recipes:
        if normalize_name(recipe.name) in existing:
            raise typer.BadParameter(f"Recette déjà présente : {recipe.name}")
        recipes.append(recipe)
        existing.add(normalize_name(recipe.name))
    save_recipes(data_dir, recipes)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "added": [
                    {
                        "name": r.name,
                        "servings": r.servings,
                        "tags": r.tags,
                        "prep_minutes": r.prep_minutes,
                        "cost_level": r.cost_level,
                        "ingredients": [
                            {"name": i.name, "quantity": i.quantity, "unit": i.unit}
                            for i in r.ingredients
                        ],
                    }
                    for r in new_recipes
                ],
                "count": len(new_recipes),
            }
        )
        return
    for recipe in new_recipes:
        typer.echo(f"Recette ajoutée : {recipe.name}")


@recipe_app.command("show")
def recipe_show(
    name: Annotated[str, typer.Argument()],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    recipe = find_recipe(load_recipes(data_dir), name)
    if normalize_output_format(output_format) == "json":
        echo_json(
            {
                "recipe": {
                    "name": recipe.name,
                    "servings": recipe.servings,
                    "tags": recipe.tags,
                    "prep_minutes": recipe.prep_minutes,
                    "cost_level": recipe.cost_level,
                    "ingredients": [
                        {"name": i.name, "quantity": i.quantity, "unit": i.unit}
                        for i in recipe.ingredients
                    ],
                }
            }
        )
        return
    typer.echo(recipe.name)
    typer.echo(f"Portions: {recipe.servings}")
    if recipe.tags:
        typer.echo(f"Tags: {', '.join(recipe.tags)}")
    if recipe.prep_minutes is not None:
        typer.echo(f"Préparation: {recipe.prep_minutes} min")
    if recipe.cost_level:
        typer.echo(f"Coût: {recipe.cost_level}")
    echo_items(
        "Ingrédients:",
        [
            ShoppingItem(name=ingredient.name, quantity=ingredient.quantity, unit=ingredient.unit)
            for ingredient in recipe.ingredients
        ],
    )


@recipe_app.command("remove")
def recipe_remove(
    name: Annotated[str, typer.Argument()],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    output_format: OutputFormat = "text",
) -> None:
    recipes = load_recipes(data_dir)
    normalized_name = normalize_name(name)
    kept = [recipe for recipe in recipes if normalize_name(recipe.name) != normalized_name]
    if len(kept) == len(recipes):
        typer.echo(f"Recette introuvable : {name}")
        return
    save_recipes(data_dir, kept)
    if normalize_output_format(output_format) == "json":
        echo_json({"removed": name, "remaining": len(kept)})
        return
    typer.echo(f"Recette supprimée : {name}")


@recipe_app.command("shopping")
def recipe_shopping(
    names: Annotated[list[str], typer.Argument(help="Noms des recettes à consolider")],
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    prices: Annotated[Path | None, typer.Option("--prices", help="YAML: offers: [...]")] = None,
    output_format: OutputFormat = "text",
    mode: Annotated[
        PriceMode,
        typer.Option(
            "--mode",
            help="Stratégie prix : simple (prix payé), economic (prix/kg), hybrid (défaut)",
        ),
    ] = PriceMode.HYBRID,
    max_stores: Annotated[int, typer.Option("--max-stores", min=1)] = 2,
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
) -> None:
    recipes = selected_recipes(data_dir, names)
    pantry = load_pantry_if_exists(data_dir)
    items = shopping_items_for_recipes(recipes, pantry)
    if normalize_output_format(output_format) == "json":
        payload: dict = {
            "recipes": [r.name for r in recipes],
            "items": [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items],
        }
        if prices is not None and items:
            comparison = normalize_compare_by(compare_by)
            try:
                rec = recommend_basket(
                    items,
                    load_offers(prices),
                    mode=mode,
                    max_stores=max_stores,
                    compare_by=comparison,
                    brand_preferences=load_brand_preferences(data_dir),
                )
                payload["recommendation"] = {
                    "stores": rec.stores,
                    "total": rec.total,
                    "by_item": [
                        {
                            "item": _item,
                            "product": _offer.product,
                            "store": _offer.store,
                            "price": _offer.price,
                        }
                        for _item, _offer in rec.by_item.items()
                    ],
                }
            except Exception as exc:
                typer.echo(f"Recommandation indisponible: {exc}", err=True)
        echo_json(payload)
        return
    echo_recipe_selection(recipes)
    echo_items("\nListe à acheter:", items)
    if prices is None or not items:
        return
    comparison = normalize_compare_by(compare_by)
    recommendation = recommend_basket(
        items,
        load_offers(prices),
        mode=mode,
        max_stores=max_stores,
        compare_by=comparison,
        brand_preferences=load_brand_preferences(data_dir),
    )
    echo_recommendation(
        items=items,
        recommendation_items=recommendation.by_item,
        mode=recommendation.mode,
        stores=recommendation.stores,
        total=recommendation.total,
        savings_vs_best_single=recommendation.savings_vs_best_single,
        reason=recommendation.reason,
        compare_by=comparison,
    )


@recipe_app.command("suggest")
def recipe_suggest(
    meals: Annotated[int, typer.Option("--meals", min=1)] = 3,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    include_tags: Annotated[str | None, typer.Option("--include-tags")] = None,
    exclude_tags: Annotated[str | None, typer.Option("--exclude-tags")] = None,
    max_prep_minutes: Annotated[int | None, typer.Option("--max-prep-minutes", min=1)] = None,
    cost_level: Annotated[str | None, typer.Option("--cost-level")] = None,
    min_balance_score: Annotated[
        int | None, typer.Option("--min-balance-score", min=0, max=100)
    ] = None,
    balanced: Annotated[bool, typer.Option("--balanced", help="Recettes équilibrées")] = False,
    max_cost_per_meal: Annotated[
        float | None,
        typer.Option(
            "--max-cost-per-meal",
            min=0.01,
            help="Exclut les recettes dont le coût connu dépasse ce montant.",
        ),
    ] = None,
    prices: Annotated[
        Path | None,
        typer.Option("--prices", help="YAML prioritaire pour les coûts: offers: [...]"),
    ] = None,
    output_format: OutputFormat = "text",
) -> None:
    if balanced and min_balance_score is None:
        min_balance_score = 70
    profile_data = load_profile(data_dir)
    recipes = apply_recipe_feedback_order(load_recipes(data_dir), profile_data)
    offers = load_offers(prices) if prices is not None else None
    cost_suffix_by_name: dict[str, str] = {}
    if max_cost_per_meal is not None:
        affordable: list[Recipe] = []
        for recipe in recipes:
            cost = compute_recipe_cost(recipe, data_dir=data_dir, prices_offers=offers)
            cost_suffix_by_name[normalize_name(recipe.name)] = _recipe_cost_suffix(cost)
            if cost.total is None or cost.total <= max_cost_per_meal:
                affordable.append(recipe)
        recipes = affordable
    selected = select_meals(
        recipes,
        profile_data,
        meals,
        include_tags=parse_csv_set(include_tags),
        exclude_tags=parse_csv_set(exclude_tags),
        max_prep_minutes=max_prep_minutes,
        cost_level=cost_level,
        min_balance_score=min_balance_score,
    )
    if normalize_output_format(output_format) == "json":
        out = []
        for r in selected:
            entry: dict = {
                "name": r.name,
                "tags": r.tags,
                "servings": r.servings,
                "prep_minutes": r.prep_minutes,
                "cost_level": r.cost_level,
                "ingredients": [
                    {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in r.ingredients
                ],
            }
            if balanced or min_balance_score is not None:
                sc = score_recipe_balance(r)
                entry["balance"] = {"score": sc.score, "verdict": sc.verdict}
            if normalize_name(r.name) in cost_suffix_by_name:
                # cost known; include total if computable
                try:
                    c = compute_recipe_cost(r, data_dir=data_dir, prices_offers=offers)
                    entry["total"] = c.total
                except Exception:
                    pass
            out.append(entry)
        echo_json({"recipes": out, "count": len(out)})
        return
    for recipe in selected:
        suffix = ""
        if balanced or min_balance_score is not None:
            score = score_recipe_balance(recipe)
            suffix = f" — équilibre {score.score}/100 ({score.verdict})"
        if normalize_name(recipe.name) in cost_suffix_by_name:
            suffix += cost_suffix_by_name[normalize_name(recipe.name)]
        typer.echo(f"- {recipe.name}{suffix}")


@app.command("plan")
def plan(
    meals: Annotated[int, typer.Option("--meals", min=1)] = 3,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    prices: Annotated[Path | None, typer.Option("--prices", help="YAML: offers: [...]")] = None,
    collect: Annotated[
        str | None,
        typer.Option("--collect", help="Drives à collecter, ex: leclerc,auchan"),
    ] = None,
    collect_output: Annotated[
        Path | None,
        typer.Option("--collect-output", help="Sauvegarder les offres collectées"),
    ] = None,
    zone: Annotated[
        str | None,
        typer.Option("--zone", help="Code postal ou ville : collecte les drives actifs du rayon"),
    ] = None,
    radius: Annotated[
        float,
        typer.Option("--radius", min=0.5, max=MAX_RADIUS_KM, help="Rayon de la zone en km"),
    ] = DEFAULT_RADIUS_KM,
    profile: Annotated[str, typer.Option("--profile", help="Profil Managed Browser")] = "courses",
    browser_command: Annotated[
        str | None,
        typer.Option("--browser-command", help="Commande wrapper Managed Browser"),
    ] = None,
    max_results: Annotated[int, typer.Option("--max-results", min=1)] = 5,
    mode: Annotated[
        PriceMode,
        typer.Option(
            "--mode",
            help="Stratégie prix : simple (prix payé), economic (prix/kg), hybrid (défaut)",
        ),
    ] = PriceMode.HYBRID,
    max_stores: Annotated[int, typer.Option("--max-stores", min=1)] = 2,
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
    use_pantry: Annotated[bool, typer.Option("--use-pantry/--no-pantry")] = True,
    include_tags: Annotated[str | None, typer.Option("--include-tags")] = None,
    exclude_tags: Annotated[str | None, typer.Option("--exclude-tags")] = None,
    max_prep_minutes: Annotated[int | None, typer.Option("--max-prep-minutes", min=1)] = None,
    cost_level: Annotated[str | None, typer.Option("--cost-level")] = None,
    min_balance_score: Annotated[
        int | None, typer.Option("--min-balance-score", min=0, max=100)
    ] = None,
    balanced: Annotated[bool, typer.Option("--balanced", help="Recettes équilibrées")] = False,
    add_to_cart: Annotated[
        bool,
        typer.Option(
            "--add-to-cart",
            help="Préparer les paniers drive avec les produits recommandés.",
        ),
    ] = False,
    remove_from_cart: Annotated[
        bool,
        typer.Option(
            "--remove-from-cart",
            help="Retirer du panier les produits recommandés déjà présents.",
        ),
    ] = False,
    cart_dry_run: Annotated[
        bool,
        typer.Option(
            "--cart-dry-run/--cart-live",
            help="Dry-run par défaut: n'ajoute rien réellement.",
        ),
    ] = True,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Forcer une collecte fraîche, ignorer le cache offres."),
    ] = False,
    cache_ttl_hours: Annotated[
        float | None,
        typer.Option(
            "--cache-ttl-hours",
            min=0.01,
            help="TTL du cache offres en heures (défaut 6, env PANIER_CACHE_TTL_HOURS).",
        ),
    ] = None,
    collect_timeout_seconds: Annotated[
        float | None,
        typer.Option(
            "--collect-timeout-seconds",
            min=0.1,
            help="Timeout global du cycle de collecte (env PANIER_COLLECT_TIMEOUT_SECONDS).",
        ),
    ] = None,
    price_history: Annotated[
        bool,
        typer.Option(
            "--price-history/--no-price-history",
            help="Bloc historique prix informatif si disponible.",
        ),
    ] = True,
    split_min_savings_eur: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-eur",
            min=0,
            help="Économie minimale (€) pour recommander deux drives (défaut foyer, sinon 8).",
        ),
    ] = None,
    split_min_savings_percent: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-percent",
            min=0,
            max=100,
            help="Économie minimale (%) pour recommander deux drives (défaut foyer, sinon 10).",
        ),
    ] = None,
    output_format: OutputFormat = "text",
) -> None:
    _json = normalize_output_format(output_format) == "json"
    _activate_store_urls(data_dir)
    split_limits = split_thresholds(
        data_dir,
        min_eur=split_min_savings_eur,
        min_percent=split_min_savings_percent,
    )
    if balanced and min_balance_score is None:
        min_balance_score = 70
    profile_data = load_profile(data_dir)
    selected = select_meals(
        apply_recipe_feedback_order(load_recipes(data_dir), profile_data),
        profile_data,
        meals,
        include_tags=parse_csv_set(include_tags),
        exclude_tags=parse_csv_set(exclude_tags),
        max_prep_minutes=max_prep_minutes,
        cost_level=cost_level,
        min_balance_score=min_balance_score,
    )
    items = consolidate_ingredients(selected)
    if use_pantry:
        pantry = load_pantry_if_exists(data_dir)
        if pantry is not None:
            items = subtract_pantry(items, pantry)

    if _json:
        # short-circuit collecte is deferred — payload below after recommendation/offers resolved
        _selected = [
            {
                "name": r.name,
                "ingredients": [
                    {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in r.ingredients
                ],
                "tags": r.tags,
            }
            for r in selected
        ]
        _items = [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items]
        if not _items:
            echo_json({"recipes": _selected, "items": [], "offers": [], "recommendation": None})
            return
        # continue to offers/recommendation branch with json flag
        pass
    if not _json:
        typer.echo("Recettes retenues:")
        for recipe in selected:
            suffix = ""
            if balanced or min_balance_score is not None:
                score = score_recipe_balance(recipe)
                suffix = f" — équilibre {score.score}/100 ({score.verdict})"
            typer.echo(f"- {recipe.name}{suffix}")
        typer.echo("\nÀ acheter:")
        if not items:
            typer.echo("- rien à acheter")
            return
        for item in items:
            typer.echo(f"- {format_item(item)}")
    elif not items:
        # handled above via _items short-circuit; shouldn't reach here
        pass

    offers: list[StoreOffer] | None = None
    collect_had_failure = False
    cache_report: dict[str, dict] = {}
    collect_drives = (
        _resolve_collect_drives(collect, zone, radius, data_dir) if collect or zone else []
    )
    if collect_drives:
        offers, collect_had_failure, cache_report = collect_offers_with_cache(
            items,
            collect_drives,
            profile=profile,
            browser_command=browser_command,
            max_results=max_results,
            catalog=load_catalog(data_dir),
            data_dir=data_dir,
            use_cache=not no_cache,
            ttl_hours=cache_ttl_hours,
            timeout_seconds=collect_timeout_seconds,
        )
        if collect_output is not None:
            payload_offers: dict[str, object] = {
                "offers": [offer.model_dump(mode="json") for offer in offers]
            }
            if not no_cache:
                payload_offers["cache"] = [
                    {"store": store, **info} for store, info in sorted(cache_report.items())
                ]
            collect_output.parent.mkdir(parents=True, exist_ok=True)
            collect_output.write_text(
                yaml.safe_dump(payload_offers, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            typer.echo(f"Offres collectées: {len(offers)} -> {collect_output}")
    elif prices is not None:
        offers = load_offers(prices)

    if offers is None:
        if _json:
            echo_json(
                {
                    "recipes": [
                        {
                            "name": r.name,
                            "ingredients": [
                                {"name": i.name, "quantity": i.quantity, "unit": i.unit}
                                for i in r.ingredients
                            ],
                            "tags": r.tags,
                        }
                        for r in selected
                    ],
                    "items": [
                        {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items
                    ],
                    "offers": [],
                    "recommendation": None,
                }
            )
        return
    if not offers and collect_had_failure:
        if _json:
            echo_json(
                {
                    "recipes": [{"name": r.name} for r in selected],
                    "items": [
                        {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items
                    ],
                    "offers": [],
                    "error": "aucune offre collectée",
                    "recommendation": None,
                }
            )
            return
        typer.echo(
            "Recommandation indisponible: aucune offre collectée; "
            "voir les avertissements Managed Browser.",
            err=True,
        )
        return

    comparison = normalize_compare_by(compare_by)
    items, offers, constraints = prepare_items_and_offers(items, offers, data_dir)
    brand_preferences = load_brand_preferences(data_dir)
    if _json:
        try:
            recommendation = recommend_basket(
                items,
                offers,
                mode=mode,
                max_stores=max_stores,
                compare_by=comparison,
                brand_preferences=brand_preferences,
                **split_limits,
            )
        except ValueError as exc:
            echo_json(
                {
                    "recipes": [{"name": r.name} for r in selected],
                    "items": [{"name": i.name} for i in items],
                    "offers": [o.model_dump(mode="json") for o in offers],
                    "recommendation": None,
                    "error": str(exc),
                }
            )
            return
        echo_json(
            {
                "recipes": [{"name": r.name} for r in selected],
                "items": [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items],
                "offers": [o.model_dump(mode="json") for o in offers],
                "recommendation": {
                    "stores": recommendation.stores,
                    "mode": recommendation.mode,
                    "total": recommendation.total,
                    "by_item": [
                        {
                            "item": _item,
                            "product": _offer.product,
                            "store": _offer.store,
                            "price": _offer.price,
                            "unit_price": _offer.unit_price,
                        }
                        for _item, _offer in recommendation.by_item.items()
                    ],
                },
            }
        )
        return
    echo_basket_options(
        items,
        offers,
        max_stores=max_stores,
        compare_by=comparison,
        brand_preferences=brand_preferences,
    )
    try:
        recommendation = recommend_basket(
            items,
            offers,
            mode=mode,
            max_stores=max_stores,
            compare_by=comparison,
            brand_preferences=brand_preferences,
            **split_limits,
        )
    except ValueError as exc:
        if collect:
            typer.echo(f"Recommandation indisponible: {exc}", err=True)
            return
        raise
    echo_recommendation(
        items=items,
        recommendation_items=recommendation.by_item,
        mode=recommendation.mode,
        stores=recommendation.stores,
        total=recommendation.total,
        savings_vs_best_single=recommendation.savings_vs_best_single,
        reason=recommendation.reason,
        compare_by=comparison,
    )
    constraint_issues = validate_recommendation_constraints(
        recommendation.total, len(recommendation.by_item), constraints
    )
    if constraint_issues:
        typer.echo("\nContraintes non satisfaites:", err=True)
        for issue in constraint_issues:
            typer.echo(f"- {issue}", err=True)
    echo_price_history_block(recommendation.by_item, data_dir, enabled=price_history)
    if collect_output is not None and price_history:
        _enrich_collect_output_with_history(collect_output, recommendation.by_item, data_dir)
    if add_to_cart and remove_from_cart:
        raise typer.BadParameter(
            "Choisis soit --add-to-cart soit --remove-from-cart, pas les deux."
        )
    if add_to_cart or remove_from_cart:
        grouped_lines = cart_lines_from_recommendation(recommendation.by_item)
        action = "remove" if remove_from_cart else "add"
        echo_cart_plan(grouped_lines, action=action)
        results: dict[str, dict] = {}
        for store, lines in grouped_lines.items():
            try:
                store_results = _run_cart_action(
                    action,
                    {store: lines},
                    profile=profile,
                    browser_command=browser_command,
                    dry_run=cart_dry_run,
                    data_dir=data_dir,
                )
            except ManagedBrowserError as exc:
                operation = "Suppression panier" if remove_from_cart else "Ajout panier"
                typer.echo(f"{operation} {store} indisponible: {exc}", err=True)
                continue
            results.update(store_results)
        run_path = _persist_cart_run(
            data_dir,
            action=action,
            dry_run=cart_dry_run,
            grouped_lines=grouped_lines,
            results=results,
        )
        typer.echo(f"Run panier sauvegardé: {run_path}")


@cart_app.command("status")
def cart_status(
    run_id: Annotated[
        str,
        typer.Option("--run", help="ID du run panier à relire, ou latest."),
    ] = "latest",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    profile: Annotated[str, typer.Option("--profile")] = "courses",
    browser_command: Annotated[str | None, typer.Option("--browser-command")] = None,
    browser: Annotated[
        bool,
        typer.Option("--browser/--no-browser", help="Lire aussi l'état réel via Managed Browser."),
    ] = False,
    output_format: OutputFormat = "text",
) -> None:
    _activate_store_urls(data_dir)
    is_json = normalize_output_format(output_format) == "json"
    try:
        run = load_cart_run(data_dir, run_id)
    except FileNotFoundError as exc:
        if is_json:
            echo_json({"error": str(exc), "run_id": run_id, "has_run": False})
            raise typer.Exit(code=0) from exc
        raise typer.BadParameter(str(exc)) from exc
    summary = _cart_run_results_summary(run)
    if is_json:
        payload: dict = {
            "id": run.id,
            "action": run.action,
            "dry_run": run.dry_run,
            "created_at": run.created_at,
            "summary": summary,
            "file": str(cart_run_path(data_dir, run.id)),
            "grouped_lines": {
                store: [_dc_asdict(line) for line in lines]
                for store, lines in run.grouped_lines.items()
            },
            "results": run.results,
        }
        if browser:
            payload["stores"] = {
                store: run_cart_status_for_store(
                    store,
                    lines,
                    profile=profile,
                    browser_command=browser_command,
                    data_dir=data_dir,
                )
                for store, lines in run.grouped_lines.items()
            }
        echo_json(payload)
        return
    typer.echo(f"Dernier run panier: {run.id}")
    typer.echo(f"  Action: {run.action}")
    typer.echo(f"  Mode: {'dry-run' if run.dry_run else 'live'}")
    typer.echo(f"  Stores: {summary['stores']}")
    typer.echo(f"  Produits trouvés/catalogue: {summary['catalog_found']}")
    label = "retirables/disponibles" if run.action == "remove" else "ajoutables/disponibles"
    done = "retirés" if run.action == "remove" else "insérés"
    typer.echo(f"  Produits {label}: {summary['available']}")
    typer.echo(f"  Produits effectivement {done}: {summary['done']}")
    typer.echo(f"  Fichier: {cart_run_path(data_dir, run.id)}")
    if not browser:
        return
    for store, lines in run.grouped_lines.items():
        status = run_cart_status_for_store(
            store,
            lines,
            profile=profile,
            browser_command=browser_command,
            data_dir=data_dir,
        )
        _echo_cart_status(store, status)


@cart_app.command("add")
def cart_add(
    run_id: Annotated[str, typer.Option("--run", help="ID du run panier à appliquer.")] = "latest",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    profile: Annotated[str, typer.Option("--profile")] = "courses",
    browser_command: Annotated[str | None, typer.Option("--browser-command")] = None,
    cart_dry_run: Annotated[bool, typer.Option("--cart-dry-run/--cart-live")] = True,
    output_format: OutputFormat = "text",
) -> None:
    _activate_store_urls(data_dir)
    _json_ca = normalize_output_format(output_format) == "json"
    try:
        run = load_cart_run(data_dir, run_id)
    except FileNotFoundError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if run.action == "remove":
        if _json_ca:
            echo_json(
                {
                    "error": "ce run est une suppression; relance cart add avec un run d'ajout",
                    "action": "add",
                    "run_id": run_id,
                    "run_action": run.action,
                }
            )
            raise typer.Exit(code=1)
        raise typer.BadParameter("ce run est une suppression; relance cart add avec un run d'ajout")
    if not _json_ca:
        echo_cart_plan(run.grouped_lines, action="add")
    results = _run_cart_action(
        "add",
        run.grouped_lines,
        profile=profile,
        browser_command=browser_command,
        dry_run=cart_dry_run,
        quiet=_json_ca,
        data_dir=data_dir,
    )
    path = _persist_cart_run(
        data_dir,
        action="add",
        dry_run=cart_dry_run,
        grouped_lines=run.grouped_lines,
        results=results,
    )
    if _json_ca:
        echo_json(
            {
                "run_id": str(path),
                "action": "add",
                "dry_run": cart_dry_run,
                "results": results,
                "grouped_lines": {
                    k: [_dc_asdict(ln) for ln in v] for k, v in run.grouped_lines.items()
                },
            }
        )
        return
    typer.echo(f"Run panier sauvegardé: {path}")


@cart_app.command("remove")
def cart_remove(
    run_id: Annotated[str, typer.Option("--run", help="ID du run panier à appliquer.")] = "latest",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    profile: Annotated[str, typer.Option("--profile")] = "courses",
    browser_command: Annotated[str | None, typer.Option("--browser-command")] = None,
    cart_dry_run: Annotated[bool, typer.Option("--cart-dry-run/--cart-live")] = True,
    output_format: OutputFormat = "text",
) -> None:
    _activate_store_urls(data_dir)
    _json_cr = normalize_output_format(output_format) == "json"
    try:
        run = load_cart_run(data_dir, run_id)
    except FileNotFoundError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if run.action == "add":
        if _json_cr:
            echo_json(
                {
                    "error": "ce run est un ajout; relance cart remove avec un run de suppression",
                    "action": "remove",
                    "run_id": run_id,
                    "run_action": run.action,
                }
            )
            raise typer.Exit(code=1)
        raise typer.BadParameter(
            "ce run est un ajout; relance cart remove avec un run de suppression"
        )
    if not _json_cr:
        echo_cart_plan(run.grouped_lines, action="remove")
    results = _run_cart_action(
        "remove",
        run.grouped_lines,
        profile=profile,
        browser_command=browser_command,
        dry_run=cart_dry_run,
        quiet=_json_cr,
        data_dir=data_dir,
    )
    path = _persist_cart_run(
        data_dir,
        action="remove",
        dry_run=cart_dry_run,
        grouped_lines=run.grouped_lines,
        results=results,
    )
    if _json_cr:
        echo_json(
            {
                "run_id": str(path),
                "action": "remove",
                "dry_run": cart_dry_run,
                "results": results,
                "grouped_lines": {
                    k: [_dc_asdict(ln) for ln in v] for k, v in run.grouped_lines.items()
                },
            }
        )
        return
    typer.echo(f"Run panier sauvegardé: {path}")


@cart_app.command("sync")
def cart_sync(
    run_id: Annotated[
        str, typer.Option("--run", help="ID du run panier à synchroniser.")
    ] = "latest",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    profile: Annotated[str, typer.Option("--profile")] = "courses",
    browser_command: Annotated[str | None, typer.Option("--browser-command")] = None,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply", help="Réservé: le sync reste dry-run tant que le diff n'est pas confirmé."
        ),
    ] = False,
    output_format: OutputFormat = "text",
) -> None:
    _activate_store_urls(data_dir)
    _json_cs = normalize_output_format(output_format) == "json"
    _sync_payload: dict[str, Any] = {"run_id": run_id, "diffs": {}}
    if apply:
        raise typer.BadParameter(
            "cart sync est en dry-run uniquement; "
            "utilise cart add/remove --cart-live après vérification."
        )
    run = load_cart_run(data_dir, run_id)
    _sync_payload["run_id"] = run.id
    for store, lines in run.grouped_lines.items():
        status = run_cart_status_for_store(
            store,
            lines,
            profile=profile,
            browser_command=browser_command,
            data_dir=data_dir,
        )
        diff = cart_sync_diff(store, lines, status)
        _sync_payload["diffs"][store] = {"status": status, "diff": diff}
        if _json_cs:
            continue
        _echo_cart_status(store, status)
        _echo_cart_sync_diff(store, diff)
    if _json_cs:
        echo_json(_sync_payload)
        return


def _json_optional_float(value: float | None) -> float | None:
    return float(value) if value is not None else None


@app.command("week")
def week(
    meals: Annotated[int, typer.Option("--meals", min=1)] = 7,
    output_format: OutputFormat = "text",
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    prices: Annotated[Path | None, typer.Option("--prices", help="YAML: offers: [...]")] = None,
    collect: Annotated[
        str | None,
        typer.Option("--collect", help="Drives à collecter, ex: leclerc,auchan"),
    ] = None,
    collect_output: Annotated[Path | None, typer.Option("--collect-output")] = None,
    zone: Annotated[
        str | None,
        typer.Option("--zone", help="Code postal ou ville : collecte les drives actifs du rayon"),
    ] = None,
    radius: Annotated[
        float,
        typer.Option("--radius", min=0.5, max=MAX_RADIUS_KM, help="Rayon de la zone en km"),
    ] = DEFAULT_RADIUS_KM,
    profile: Annotated[str, typer.Option("--profile", help="Profil Managed Browser")] = "courses",
    browser_command: Annotated[str | None, typer.Option("--browser-command")] = None,
    max_results: Annotated[int, typer.Option("--max-results", min=1)] = 5,
    mode: Annotated[
        PriceMode,
        typer.Option(
            "--mode",
            help="Stratégie prix : simple (prix payé), economic (prix/kg), hybrid (défaut)",
        ),
    ] = PriceMode.HYBRID,
    max_stores: Annotated[int, typer.Option("--max-stores", min=1)] = 2,
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
    use_pantry: Annotated[bool, typer.Option("--use-pantry/--no-pantry")] = True,
    include_tags: Annotated[str | None, typer.Option("--include-tags")] = None,
    exclude_tags: Annotated[str | None, typer.Option("--exclude-tags")] = None,
    max_prep_minutes: Annotated[int | None, typer.Option("--max-prep-minutes", min=1)] = 45,
    cost_level: Annotated[str | None, typer.Option("--cost-level")] = None,
    balanced: Annotated[bool, typer.Option("--balanced/--no-balanced")] = True,
    min_balance_score: Annotated[
        int | None, typer.Option("--min-balance-score", min=0, max=100)
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Forcer une collecte fraîche, ignorer le cache offres."),
    ] = False,
    cache_ttl_hours: Annotated[
        float | None,
        typer.Option(
            "--cache-ttl-hours",
            min=0.01,
            help="TTL du cache offres en heures (défaut 6, env PANIER_CACHE_TTL_HOURS).",
        ),
    ] = None,
    collect_timeout_seconds: Annotated[
        float | None,
        typer.Option(
            "--collect-timeout-seconds",
            min=0.1,
            help="Timeout global du cycle de collecte (env PANIER_COLLECT_TIMEOUT_SECONDS).",
        ),
    ] = None,
    price_history: Annotated[
        bool,
        typer.Option(
            "--price-history/--no-price-history",
            help="Bloc historique prix informatif si disponible.",
        ),
    ] = True,
    split_min_savings_eur: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-eur",
            min=0,
            help="Économie minimale (€) pour recommander deux drives (défaut foyer, sinon 8).",
        ),
    ] = None,
    split_min_savings_percent: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-percent",
            min=0,
            max=100,
            help="Économie minimale (%) pour recommander deux drives (défaut foyer, sinon 10).",
        ),
    ] = None,
    days: Annotated[
        int | None,
        typer.Option("--days", min=1, help="Nombre de jours du plan (avec --slots)."),
    ] = None,
    slots: Annotated[
        str | None,
        typer.Option("--slots", help="Slots par jour, ex: dej,diner"),
    ] = None,
    max_repeats_per_week: Annotated[
        int,
        typer.Option("--max-repeats-per-week", min=1, help="Répétitions max d'une recette."),
    ] = 2,
    shuffle_seed: Annotated[
        int | None,
        typer.Option(
            "--shuffle-seed",
            help="Graine explicite : seule source de variabilité du plan.",
        ),
    ] = None,
) -> None:
    _json_week = normalize_output_format(output_format) == "json"
    split_limits = split_thresholds(
        data_dir,
        min_eur=split_min_savings_eur,
        min_percent=split_min_savings_percent,
    )
    if balanced and min_balance_score is None:
        min_balance_score = 70
    try:
        slot_list = (
            canonical_week_slots([part.strip() for part in slots.split(",") if part.strip()])
            if slots
            else ["diner"]
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    meal_count = (days or 7) * len(slot_list) if (days is not None or slots is not None) else meals
    display_days = -(-meal_count // len(slot_list))
    profile_data = load_profile(data_dir)
    ranked = rank_recipes(
        apply_recipe_feedback_order(load_recipes(data_dir), profile_data),
        profile_data,
        include_tags=parse_csv_set(include_tags),
        exclude_tags=parse_csv_set(exclude_tags),
        max_prep_minutes=max_prep_minutes,
        cost_level=cost_level,
        min_balance_score=min_balance_score,
    )
    week_plan = build_week_plan(
        ranked,
        days=display_days,
        slots=slot_list,
        max_repeats_per_week=max_repeats_per_week,
        shuffle_seed=shuffle_seed,
    )
    selected = week_plan.recipes_in_order()
    unfilled = meal_count - len(selected)
    items = consolidate_ingredients(selected)
    if use_pantry:
        pantry = load_pantry_if_exists(data_dir)
        if pantry is not None:
            items = subtract_pantry(items, pantry)

    if _json_week:
        _week_assignments = [
            {"day": a.day, "slot": a.slot, "recipe": a.recipe.name, "tags": a.recipe.tags}
            for a in week_plan.assignments
        ]
        _week_items = [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items]
        _week_unfilled = unfilled
    else:
        typer.echo(f"Semaine: {len(selected)} repas")
    prices_offers = load_offers(prices) if prices is not None else None
    costs_by_name: dict[str, RecipeCost] = {}
    if _json_week:
        for assignment in week_plan.assignments:
            key = normalize_name(assignment.recipe.name)
            if key not in costs_by_name:
                costs_by_name[key] = compute_recipe_cost(
                    assignment.recipe, data_dir=data_dir, prices_offers=prices_offers
                )
    else:
        for assignment in week_plan.assignments:
            score = score_recipe_balance(assignment.recipe)
            label = WEEK_SLOT_LABELS[assignment.slot]
            key = normalize_name(assignment.recipe.name)
            if key not in costs_by_name:
                costs_by_name[key] = compute_recipe_cost(
                    assignment.recipe, data_dir=data_dir, prices_offers=prices_offers
                )
            typer.echo(
                f"Jour {assignment.day} {label}: {assignment.recipe.name}"
                f" — équilibre {score.score}/100 ({score.verdict})"
                f"{_recipe_cost_suffix(costs_by_name[key])}"
            )
        if unfilled > 0:
            typer.echo(
                f"Attention: {unfilled} slot(s) non pourvu(s) "
                "(pas assez de recettes compatibles / cap de répétition atteint).",
                err=True,
            )
    priced_totals = [cost.total for cost in costs_by_name.values() if cost.total is not None]
    repeat_sum = sum(week_plan.counts.values())
    if _json_week:
        _week_costs = {
            key: {
                "total": float(cost.total) if cost.total is not None else None,
                "per_servings": _json_optional_float(cost.per_servings()),
                "partial_total": float(cost.partial_total),
                "unpriced": cost.unpriced,
                "costs": [
                    {"name": c.name, "price": c.price, "source": c.source, "store": c.store}
                    for c in cost.costs
                ],
            }
            for key, cost in costs_by_name.items()
        }
    elif len(priced_totals) == len(costs_by_name) and costs_by_name:
        total_cost = 0.0
        for key, count in week_plan.counts.items():
            value = costs_by_name[key].total
            if value is not None:
                total_cost += value * count
        typer.echo(f"Coût hebdo estimé ({repeat_sum} cuissons): {total_cost:.2f} €")
    elif priced_totals:
        partial = 0.0
        for key, count in week_plan.counts.items():
            value = costs_by_name[key].total
            if value is not None:
                partial += value * count
        unpriced = sorted(key for key, cost in costs_by_name.items() if cost.total is None)
        typer.echo(
            f"Coût hebdo partiel: {partial:.2f} € (coût inconnu pour: {', '.join(unpriced)})"
        )
    if _json_week and not items:
        echo_json(
            {
                "week": _week_assignments,
                "items": [],
                "unfilled": _week_unfilled,
                "costs": _week_costs,
                "offers": [],
                "recommendation": None,
            }
        )
        return
    if not _json_week:
        typer.echo("\nÀ acheter:")
    if not items:
        if not _json_week:
            typer.echo("- rien à acheter")
        return
    if not _json_week:
        for item in items:
            typer.echo(f"- {format_item(item)}")

    offers: list[StoreOffer] | None = None
    collect_had_failure = False
    cache_report: dict[str, dict] = {}
    collect_drives = (
        _resolve_collect_drives(collect, zone, radius, data_dir) if collect or zone else []
    )
    if collect_drives:
        offers, collect_had_failure, cache_report = collect_offers_with_cache(
            items,
            collect_drives,
            profile=profile,
            browser_command=browser_command,
            max_results=max_results,
            catalog=load_catalog(data_dir),
            data_dir=data_dir,
            use_cache=not no_cache,
            ttl_hours=cache_ttl_hours,
            timeout_seconds=collect_timeout_seconds,
        )
        if collect_output is not None:
            payload_offers: dict[str, object] = {
                "offers": [offer.model_dump(mode="json") for offer in offers]
            }
            if not no_cache:
                payload_offers["cache"] = [
                    {"store": store, **info} for store, info in sorted(cache_report.items())
                ]
            collect_output.parent.mkdir(parents=True, exist_ok=True)
            collect_output.write_text(
                yaml.safe_dump(payload_offers, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            if not _json_week:
                typer.echo(f"Offres collectées: {len(offers)} -> {collect_output}")
    elif prices is not None:
        offers = load_offers(prices)

    if offers is None:
        if _json_week:
            echo_json(
                {
                    "week": _week_assignments,
                    "items": _week_items,
                    "unfilled": _week_unfilled,
                    "costs": _week_costs,
                    "offers": [],
                    "recommendation": None,
                }
            )
        return
    if not offers and collect_had_failure:
        if _json_week:
            echo_json(
                {
                    "week": _week_assignments,
                    "items": _week_items,
                    "unfilled": _week_unfilled,
                    "costs": _week_costs,
                    "offers": [],
                    "error": "aucune offre collectée",
                    "recommendation": None,
                }
            )
            return
        typer.echo(
            "Recommandation indisponible: aucune offre collectée; "
            "voir les avertissements Managed Browser.",
            err=True,
        )
        return
    comparison = normalize_compare_by(compare_by)
    items, offers, constraints = prepare_items_and_offers(items, offers, data_dir)
    brand_preferences = load_brand_preferences(data_dir)
    if not _json_week:
        echo_basket_options(
            items,
            offers,
            max_stores=max_stores,
            compare_by=comparison,
            brand_preferences=brand_preferences,
        )
    try:
        recommendation = recommend_basket(
            items,
            offers,
            mode=mode,
            max_stores=max_stores,
            compare_by=comparison,
            brand_preferences=brand_preferences,
            **split_limits,
        )
    except ValueError as exc:
        if _json_week:
            echo_json(
                {
                    "week": _week_assignments,
                    "items": _week_items,
                    "unfilled": _week_unfilled,
                    "costs": _week_costs,
                    "offers": [o.model_dump(mode="json") for o in offers],
                    "error": str(exc),
                    "recommendation": None,
                }
            )
            return
        if collect:
            typer.echo(f"Recommandation indisponible: {exc}", err=True)
            return
        typer.echo(f"Recommandation indisponible: {exc}", err=True)
        raise typer.Exit(1) from exc
    if _json_week:
        rec = {
            "mode": recommendation.mode,
            "stores": recommendation.stores,
            "total": float(recommendation.total),
            "reason": recommendation.reason,
            "savings_vs_best_single": float(recommendation.savings_vs_best_single)
            if recommendation.savings_vs_best_single is not None
            else None,
            "by_item": [
                {"item": _item, "store": _offer.store, "price": float(_offer.price)}
                for _item, _offer in recommendation.by_item.items()
            ],
        }  # type: ignore[attr-defined]
        issues = validate_recommendation_constraints(
            recommendation.total, len(recommendation.by_item), constraints
        )
        echo_json(
            {
                "week": _week_assignments,
                "items": _week_items,
                "unfilled": _week_unfilled,
                "costs": _week_costs,
                "offers": [o.model_dump(mode="json") for o in offers],
                "recommendation": rec,
                "constraint_issues": issues,
            }
        )
        return
    echo_recommendation(
        items=items,
        recommendation_items=recommendation.by_item,
        mode=recommendation.mode,
        stores=recommendation.stores,
        total=recommendation.total,
        savings_vs_best_single=recommendation.savings_vs_best_single,
        reason=recommendation.reason,
        compare_by=comparison,
    )
    constraint_issues = validate_recommendation_constraints(
        recommendation.total, len(recommendation.by_item), constraints
    )
    if constraint_issues:
        typer.echo("\nContraintes non satisfaites:", err=True)
        for issue in constraint_issues:
            typer.echo(f"- {issue}", err=True)
    echo_price_history_block(recommendation.by_item, data_dir, enabled=price_history)
    if collect_output is not None and price_history:
        _enrich_collect_output_with_history(collect_output, recommendation.by_item, data_dir)


@app.command("compare")
def compare(
    shopping_list: Annotated[
        str, typer.Argument(help="YAML items: [...] ou liste inline riz,thon,lait")
    ],
    prices: Annotated[Path | None, typer.Option("--prices", help="YAML: offers: [...]")] = None,
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    mode: Annotated[
        PriceMode,
        typer.Option(
            "--mode",
            help="Stratégie prix : simple (prix payé), economic (prix/kg), hybrid (défaut)",
        ),
    ] = PriceMode.HYBRID,
    max_stores: Annotated[int, typer.Option("--max-stores", min=1)] = 2,
    compare_by: Annotated[str, typer.Option("--compare-by")] = "price",
    price_history: Annotated[
        bool,
        typer.Option(
            "--price-history/--no-price-history",
            help="Afficher le bloc historique prix informatif si disponible.",
        ),
    ] = True,
    split_min_savings_eur: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-eur",
            min=0,
            help="Économie minimale (€) pour recommander deux drives (défaut foyer, sinon 8).",
        ),
    ] = None,
    split_min_savings_percent: Annotated[
        float | None,
        typer.Option(
            "--split-min-savings-percent",
            min=0,
            max=100,
            help="Économie minimale (%) pour recommander deux drives (défaut foyer, sinon 10).",
        ),
    ] = None,
    output_format: OutputFormat = "text",
) -> None:
    _json_cmp = normalize_output_format(output_format) == "json"
    split_limits = split_thresholds(
        data_dir,
        min_eur=split_min_savings_eur,
        min_percent=split_min_savings_percent,
    )
    items = read_shopping_items_arg(shopping_list)
    raw_offers = load_offers(prices) if prices is not None else load_price_cache(data_dir).offers
    comparison = normalize_compare_by(compare_by)
    items, offers, constraints = prepare_items_and_offers(items, raw_offers, data_dir)
    brand_preferences = load_brand_preferences(data_dir)
    if _json_cmp:
        try:
            recommendation = recommend_basket(
                items,
                offers,
                mode=mode,
                max_stores=max_stores,
                compare_by=comparison,
                brand_preferences=brand_preferences,
                **split_limits,
            )
        except ValueError as exc:
            echo_json(
                {
                    "items": [
                        {"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items
                    ],
                    "offers": [o.model_dump(mode="json") for o in offers],
                    "recommendation": None,
                    "error": str(exc),
                }
            )
            return
        issues = validate_recommendation_constraints(
            recommendation.total, len(recommendation.by_item), constraints
        )
        echo_json(
            {
                "items": [{"name": i.name, "quantity": i.quantity, "unit": i.unit} for i in items],
                "offers": [o.model_dump(mode="json") for o in offers],
                "recommendation": {
                    "stores": recommendation.stores,
                    "mode": recommendation.mode,
                    "total": recommendation.total,
                    "reason": recommendation.reason,
                    "savings_vs_best_single": recommendation.savings_vs_best_single,
                    "by_item": [
                        {
                            "item": _item,
                            "product": _offer.product,
                            "store": _offer.store,
                            "price": _offer.price,
                            "unit_price": _offer.unit_price,
                        }
                        for _item, _offer in recommendation.by_item.items()
                    ],
                },
                "constraint_issues": issues,
            }
        )
        return
    echo_basket_options(
        items,
        offers,
        max_stores=max_stores,
        compare_by=comparison,
        brand_preferences=brand_preferences,
    )
    recommendation = recommend_basket(
        items,
        offers,
        mode=mode,
        max_stores=max_stores,
        compare_by=comparison,
        brand_preferences=brand_preferences,
        **split_limits,
    )

    echo_recommendation(
        items=items,
        recommendation_items=recommendation.by_item,
        mode=recommendation.mode,
        stores=recommendation.stores,
        total=recommendation.total,
        savings_vs_best_single=recommendation.savings_vs_best_single,
        reason=recommendation.reason,
        compare_by=comparison,
    )
    constraint_issues = validate_recommendation_constraints(
        recommendation.total, len(recommendation.by_item), constraints
    )
    if constraint_issues:
        typer.echo("\nContraintes non satisfaites:", err=True)
        for issue in constraint_issues:
            typer.echo(f"- {issue}", err=True)
    echo_price_history_block(recommendation.by_item, data_dir, enabled=price_history)


def _lan_addresses(port: int) -> list[str]:
    """Adresses LAN probables de cette machine pour l'affichage du serveur."""
    import socket

    addresses: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            addresses.append(sock.getsockname()[0])
    except OSError:
        pass
    try:
        hostnames = {socket.gethostname(), socket.getfqdn()}
        for hostname in hostnames:
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                ip = info[4][0]
                if isinstance(ip, str) and not ip.startswith("127.") and ip not in addresses:
                    addresses.append(ip)
    except OSError:
        pass
    return [f"http://{ip}:{port}/" for ip in addresses]


def _serve_dashboard_http(*, payload_builder, host: str, port: int) -> None:
    from panier.dashboard_web import make_dashboard_server

    try:
        server = make_dashboard_server(host, port, payload_builder)
    except OSError as exc:
        typer.echo(f"Impossible d'écouter sur {host}:{port} : {exc}", err=True)
        raise typer.Exit(1) from exc
    bound_port = server.server_address[1]
    typer.echo(f"Dashboard HTTP sur http://localhost:{bound_port}/ (Ctrl+C pour arrêter)")
    if server.server_address[0] == "0.0.0.0":
        for url in _lan_addresses(bound_port):
            typer.echo(f"  accessible sur le LAN : {url}")
        typer.echo(
            "Attention: aucune authentification ; données locales exposées au réseau.",
            err=True,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("\nServeur arrêté.")
    finally:
        server.server_close()


def _dashboard_payload(data_dir: Path, promo_since: str) -> dict[str, Any]:
    """Construit le payload du dashboard (texte, JSON et mode serveur)."""
    from panier.cart import cart_run_dir
    from panier.offers_cache import list_cache_entries

    household = load_active_household(data_dir)
    profile = load_profile(data_dir)
    cutoff = _history_since(promo_since)
    history = history_stats(data_dir, since=cutoff)
    promos = promo_candidates(data_dir, since=cutoff)
    cache_entries = list_cache_entries(data_dir)

    def store_status(store: str) -> bool:
        if household is None:
            return True
        return household.stores.get(normalize_name(store), True)

    known_stores = ["auchan", "carrefour", "intermarche", "leclerc"]
    if household is not None:
        for store in household.stores:
            if store not in known_stores:
                known_stores.append(store)

    recipes_count = len(load_recipes(data_dir)) if recipes_path(data_dir).exists() else 0
    pantry = load_pantry_if_exists(data_dir)
    latest_run_id: str | None = None
    latest_file = cart_run_dir(data_dir) / "latest.txt"
    if latest_file.exists():
        latest_run_id = latest_file.read_text(encoding="utf-8").strip()

    payload: dict[str, Any] = {
        "active_household": household.name if household else None,
        "profile_source": (f"foyer:{household.name}" if household else str(profile_path(data_dir))),
        "preferences": {
            "allergies": sorted(profile.allergies),
            "forbidden": sorted(profile.forbidden),
            "dislikes": sorted(
                f"{value} ({detail.status})"
                if (detail := profile.detail_for("dislikes", value)) is not None
                else value
                for value in profile.dislikes
            ),
            "likes": sorted(profile.likes),
            "accepted_recipes": sorted(profile.accepted_recipes),
            "rejected_recipes": sorted(profile.rejected_recipes),
        },
        "household": {
            "geo_zone": household.geo_zone if household else None,
            "servings_per_meal": household.servings_per_meal if household else None,
            "budget_max_eur": household.budget_max_eur if household else None,
            "split_min_savings_eur": (household.split_min_savings_eur if household else None),
            "split_min_savings_percent": (
                household.split_min_savings_percent if household else None
            ),
            "stores_enabled": sorted(store for store in known_stores if store_status(store)),
            "stores_disabled": sorted(store for store in known_stores if not store_status(store)),
        }
        if household
        else {
            "geo_zone": None,
            "servings_per_meal": None,
            "budget_max_eur": None,
            "split_min_savings_eur": None,
            "split_min_savings_percent": None,
            "stores_enabled": sorted(known_stores),
            "stores_disabled": [],
        },
        "files": {
            "recipes_count": recipes_count,
            "pantry_items": len(pantry.items) if pantry else 0,
            "offers_cache_entries": len(cache_entries),
            "history_points": history["total_points"],
        },
        "history": history,
        "promos_since": promo_since,
        "promos": [
            {
                "canonical_name": promo.canonical_name,
                "store": promo.store,
                "product": promo.product_title,
                "last_price": promo.last_price,
                "median_price": (
                    round(promo.reference_price, 4) if promo.reference_price is not None else None
                ),
                "delta_pct": (round(promo.delta_pct, 2) if promo.delta_pct is not None else None),
                "reason": promo.reason,
                "promo_label": promo.promo_label,
                "unit_price": promo.unit_price,
            }
            for promo in promos
        ],
        "latest_cart_run": latest_run_id,
        "cache_by_store": {
            store: {
                "entries": sum(1 for e in cache_entries if e.store == store),
                "newest_age_s": min(
                    (entry_age_seconds(e) for e in cache_entries if e.store == store),
                    default=None,
                ),
            }
            for store in sorted({e.store for e in cache_entries})
        },
    }
    return payload


@app.command("dashboard")
def dashboard(
    data_dir: Annotated[Path, typer.Option("--data-dir")] = DEFAULT_DATA_DIR,
    promo_since: Annotated[
        str, typer.Option("--promo-since", help="Fenêtre promos (ex: 7d)")
    ] = "7d",
    output_format: OutputFormat = "text",
    serve: Annotated[
        bool,
        typer.Option("--serve", help="Servir le dashboard en HTTP (Ctrl+C pour arrêter)."),
    ] = False,
    host: Annotated[
        str, typer.Option("--host", help="Interface d'écoute (0.0.0.0 = LAN).")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535)] = 8420,
) -> None:
    """Vue d'ensemble : foyer, préférences, magasins, fichiers, historique, cache."""
    payload = _dashboard_payload(data_dir, promo_since)

    if serve:
        _serve_dashboard_http(
            payload_builder=lambda: _dashboard_payload(data_dir, promo_since),
            host=host,
            port=port,
        )
        return

    if normalize_output_format(output_format) == "json":
        echo_json(payload)
        return

    typer.echo("Tableau de bord Panier")
    typer.echo(f"Foyer actif: {payload['profile_source']}")
    household = load_active_household(data_dir)
    if household is not None:
        _echo_household_meta(household)

    prefs = payload["preferences"]
    typer.echo("\nPréférences:")
    typer.echo(f"  Allergènes: {', '.join(prefs['allergies']) or '—'}")
    typer.echo(f"  Interdits: {', '.join(prefs['forbidden']) or '—'}")
    typer.echo(f"  Détestés: {', '.join(prefs['dislikes']) or '—'}")
    typer.echo(f"  Préférés: {', '.join(prefs['likes']) or '—'}")
    typer.echo(f"  Recettes acceptées: {', '.join(prefs['accepted_recipes']) or '—'}")
    typer.echo(f"  Recettes rejetées: {', '.join(prefs['rejected_recipes']) or '—'}")

    meta = payload["household"]
    typer.echo("\nMagasins & budget:")
    typer.echo(f"  Activés: {', '.join(meta['stores_enabled']) or '—'}")
    typer.echo(f"  Désactivés: {', '.join(meta['stores_disabled']) or '—'}")
    typer.echo(f"  Zone géographique: {meta['geo_zone'] or '—'}")
    typer.echo(f"  Budget max: {meta['budget_max_eur'] or '—'}")
    typer.echo(
        "  Seuil panier éclaté: "
        + (
            _format_split_thresholds(
                meta.get("split_min_savings_eur"),
                meta.get("split_min_savings_percent"),
            )
            if (
                meta.get("split_min_savings_eur") is not None
                or meta.get("split_min_savings_percent") is not None
            )
            else "défaut (8 € / 10 %)"
        )
    )

    files = payload["files"]
    history = payload["history"]
    typer.echo("\nDonnées locales:")
    typer.echo(f"  Recettes: {files['recipes_count']} | Placard: {files['pantry_items']} articles")
    typer.echo(f"  Cache offres: {files['offers_cache_entries']} entrée(s)")
    typer.echo(
        f"  Historique prix: {history['total_points']} point(s), "
        f"{history['distinct_items']} ingrédient(s)"
        + (f" (dernier {history['newest']})" if history["newest"] else "")
    )

    typer.echo(f"\nPromos détectées (--since {promo_since}):")
    promos = payload["promos"]
    if not promos:
        typer.echo("  —")
    for promo in promos:
        delta_pct = promo.get("delta_pct")
        delta = f"{delta_pct:+.1f} %" if delta_pct is not None else "n/a"
        if promo.get("reason") == "badge":
            detail = promo.get("promo_label") or "badge drive"
        else:
            median = promo.get("median_price")
            detail = f"vs médiane {median:.2f} € ({delta})" if median is not None else delta
        unit_price = promo.get("unit_price")
        per_kg = f" [{unit_price:.2f} €/kg]" if unit_price is not None else ""
        typer.echo(
            f"  - {promo['canonical_name']} ({promo['store']}): "
            f"{promo.get('product') or ''}{per_kg} à {promo['last_price']:.2f} € — {detail}"
        )

    by_store = payload["cache_by_store"]
    typer.echo("\nCache offres par store:")
    if not by_store:
        typer.echo("  —")
    for store, info in sorted(by_store.items()):
        age = info["newest_age_s"]
        age_text = f"{age:.0f}s" if isinstance(age, float) else "?"
        typer.echo(f"  - {store}: {info['entries']} entrée(s), plus récente âge {age_text}")

    latest_run_id = payload["latest_cart_run"]
    typer.echo("\nDernier run panier:")
    typer.echo(f"  {latest_run_id or '—'}")
