# Panier

CLI de planification repas et courses optimisées multi-drive avec préférences, allergies et budget.

Objectif : transformer des préférences alimentaires, allergies, recettes et listes de courses en paniers comparables entre drives, avec une recommandation simple : tout commander au même endroit ou séparer uniquement si l'économie vaut la friction.

## MVP

- Profil alimentaire : allergies, interdits, aliments non aimés, aliments aimés.
- Recettes locales : ingrédients + exclusions automatiques selon profil.
- Plan repas : choisir N recettes compatibles.
- Liste consolidée : fusionner les ingrédients nécessaires.
- Stock local : soustraire, consommer et surveiller ce qui est déjà dans le placard (`pantry.yaml`).
- Comparaison panier : comparer des prix fournis en YAML/JSON, en mode `simple`, `economic` ou `hybrid`.

## Installation dev

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

## Exemples

```bash
panier init
panier doctor status
panier doctor status --format json
python -m panier --help
panier profile init
panier profile dislike add oignons
panier profile allergy add arachides
panier llm status
PANIER_NO_LLM=1 panier llm status
panier --no-llm explain item "Tomates concassées bio 400g"
panier pantry init
panier pantry add riz --quantity 150 --unit g --min 300g
panier pantry list
panier pantry need examples/chili.yaml
panier pantry consume examples/chili.yaml
panier shopping from-recipe examples/chili.yaml
panier recipe add examples/gratin-emmental.yaml
panier recipe list --tag budget
panier recipe list --balanced
panier recipe score "bowl quinoa thon légumes"
panier recipe show "gratin pâtes emmental"
panier recipe shopping "gratin pâtes emmental"
panier plan --meals 3 --include-tags budget,rapide --max-prep-minutes 20
panier plan --meals 3 --balanced
panier plan --meals 3 --use-pantry --prices examples/prices.yaml --max-stores 2
panier plan --meals 3 --collect leclerc,auchan --compare-by unit-price
panier plan --meals 3 --collect leclerc,auchan --split-min-savings-eur 1.5 --split-min-savings-percent 8
panier drive plan examples/shopping-list.yaml --drive leclerc
panier drive open examples/shopping-list.yaml --drive leclerc --profile courses
panier drive collect examples/shopping-list.yaml --drive auchan --output offers.yaml
panier drive pick examples/shopping-list.yaml examples/prices.yaml
panier drive zone 83440 --radius 20 --format json   # drives géolocalisés autour d'une zone
panier drive basket --items riz,thon,courgettes --since 90d --max-stores 2
panier compare examples/emmental-rape.yaml --prices examples/prices-emmental-rape-leclerc-auchan.yaml --compare-by unit-price --max-stores 2
mkdir -p ~/.panier
cp examples/recipes.yaml ~/.panier/recipes.yaml
panier recipe list --balanced
panier recipe suggest --meals 3
panier week
panier compare examples/shopping-list.yaml --prices examples/prices.yaml --max-stores 2
```

### Onboarding / diagnostic

```bash
panier init                         # crée profil, recettes starter, stock et contraintes si absents
panier doctor status                # résumé humain de la config locale
panier doctor status --format json  # sortie stable pour scripts/CI
panier doctor determinism           # vue compat sur le chemin déterministe critique
```

`panier init` est idempotent : il ne réécrit pas les fichiers existants sans `--force`.
Le package expose aussi `python -m panier`, utile pour les smoke tests en environnement `src/` ou editable install.

### Drive / produits

Les repos de référence Leclerc montrent deux briques utiles intégrées côté CLI :

```bash
panier drive plan examples/shopping-list.yaml --drive leclerc   # requêtes à lancer sur le drive
panier drive pick examples/shopping-list.yaml examples/prices.yaml
```

`drive open` ouvre ces recherches via le Managed Browser local au lieu de scraper directement le site :

```bash
panier drive open examples/shopping-list.yaml --drive leclerc --profile panier
```

`drive plan` et `drive open` acceptent aussi `--items riz,thon` (alternative au
fichier YAML), comme `drive collect` et `drive basket`. Sans `--drive`, ils
prennent le premier drive actif du foyer (`leclerc` si aucun foyer n'est actif).

`drive zone` résout un code postal ou une ville via l'API géo publique, interroge
Overpass pour les drives du rayon, puis présélectionne les enseignes collectables
les plus proches (`--enable/--disable` pour ajuster). Par défaut, il n'affiche
que les magasins du panier : `--all` liste aussi les commerces hors panier.
`drive basket` compare ensuite une liste de courses **sur les prix déjà
collectés** de l'historique local, restreint aux enseignes actives du foyer : il
renvoie la couverture de chaque drive et la meilleure combinaison. Aucun réseau
pour cette étape.

```bash
panier drive zone 83440 --radius 20 --format json
panier drive basket --items riz,thon,courgettes --since 90d --max-stores 2 --format json
```

Par défaut, Panier passe par le shim `panier-managed-browser` qui traduit le contrat CLI historique vers le **daemon Managed Browser v2** (HTTP, `http://127.0.0.1:9377` par défaut) :

```bash
python -m panier.managed_browser_shim navigate --url ... --profile courses --site leclerc --json
```

- Base URL surchargeable : `PANIER_MANAGED_BROWSER_URL` (ex. `http://127.0.0.1:9388` pour un daemon secondaire).
- Commande entièrement surchargeable : `PANIER_MANAGED_BROWSER_COMMAND` ou `--browser-command`.
- Chaque drive exige son profil déclaré côté daemon (`courses`, `courses-auchan`, `courses-carrefour`, `courses-intermarche`, `courses-superu`, …), sinon erreur HTTP 500/404 de policy ; le CLI rappelle alors le correctif (`POST /managed/profiles/ensure` ou `--profile`).
- `drive pick` choisit ensuite le meilleur produit parmi des offres collectées : correspondance du type demandé d’abord, puis prix.

État de la validation live (daemon v2) : shim et chaîne navigate/console-eval validés sur le daemon réel ; Leclerc, Carrefour et Super U collectent avec prix au kilo ; Auchan répond sans anti-bot mais exige la sélection du magasin sur un profil neuf (sinon toutes les cartes sont `outOfStock`) ; Intermarché collecte aussi (profil `courses-intermarche`, ~5 s pour 2 articles, 63 produits sur « riz », aucun challenge DataDome mesuré le 2026-11-30) et son panier est lisible/ajoutable via le drawer `#mini-cart-id` (ajout validé : 1 article ajouté, relu, puis retiré).

### Recettes comme source primaire

Les recettes sont stockées par défaut dans `~/.panier/recipes.yaml`. Une base d'exemples plus complète est disponible dans `examples/recipes.yaml` : recettes simples, consolidables, avec tags utiles (`budget`, `rapide`, `equilibre`, `vegetarien`, `batch`, etc.). Le format YAML reste volontairement simple, avec `prep_minutes` et `cost_level` optionnels :

```yaml
- name: gratin pâtes emmental
  servings: 2
  prep_minutes: 20
  cost_level: budget
  tags: [rapide, four, budget]
  ingredients:
    - name: pâtes
      quantity: 250
      unit: g
    - name: emmental râpé
      quantity: 150
      unit: g
```

Commandes utiles :

```bash
panier recipe add examples/gratin-emmental.yaml
panier recipe list --tag budget
panier recipe show "gratin pâtes emmental"
panier recipe shopping "gratin pâtes emmental" "pâtes thon tomate"
panier recipe remove "gratin pâtes emmental"
```

`recipe shopping` et `plan` consolident les quantités avant achat : si deux recettes demandent `emmental râpé 100 g` et `emmental râpé 300 g`, la liste affiche `emmental râpé 400 g`. Les unités compatibles (`g/kg`, `ml/cl/l`) sont converties avant addition.

Option équilibre : Panier peut noter une recette avec un score simple et explicable, non médical, basé sur la présence de légumes, protéine, féculent, et sur des pénalités pour ingrédients très riches ou ultra-transformés.

```bash
panier recipe score "bowl quinoa thon légumes"
panier recipe list --balanced              # équivalent à --min-balance-score 70
panier recipe suggest --meals 3 --balanced
panier plan --meals 3 --balanced
panier plan --meals 3 --min-balance-score 60
```

Le flux principal devient :

```bash
panier plan --meals 3 \
  --include-tags budget,rapide \
  --exclude-tags four \
  --max-prep-minutes 20 \
  --use-pantry \
  --prices examples/prices.yaml \
  --compare-by unit-price
```

Et pour collecter directement les drives :

```bash
panier plan --meals 3 \
  --collect leclerc,auchan \
  --compare-by unit-price \
  --collect-output offers.yaml
```

Flux interne : recettes retenues → ingrédients consolidés → soustraction du stock → collecte drive optionnelle → comparaison → recommandation panier.

### Stock / pantry

Commandes dédiées :

```bash
panier pantry init
panier pantry add riz --quantity 500 --unit g --min 300g
panier pantry need examples/chili.yaml      # affiche ce qu’il manque pour la recette
panier pantry consume examples/chili.yaml   # décrémente le stock, signale les manques
panier shopping from-recipe examples/chili.yaml
```

Les unités compatibles sont normalisées pour les bases courantes : `g/kg` et `ml/cl/l`.
Les unités métier (`boîte`, `pièce`, etc.) restent comparées telles quelles.
Les seuils `--min` déclenchent une alerte de réachat quand le stock passe dessous.

## Architecture déterministe d'abord

Panier privilégie un cœur déterministe : à entrées identiques (profil, recettes, stock, prix YAML/JSON et options CLI), la sélection de recettes, la liste consolidée, les requêtes drive et la recommandation panier doivent produire la même sortie à chaque exécution.

Concrètement :

- les recettes sont filtrées puis scorées par règles locales explicites, avec tri stable ;
- les quantités sont consolidées puis triées par nom et unité normalisés ;
- les requêtes drive sont générées par règles explicites (`build_drive_search_plan`) : nom canonique, marque commune, marque distributeur uniquement sur le drive compatible, sinon requête générique ;
- la comparaison panier trie les magasins et choisit une solution stable en cas d'égalité (un seul drive avant un split équivalent, puis noms de drives triés) ;
- sans `--collect`, Panier ne doit pas ouvrir de navigateur, appeler le réseau ou dépendre d'un LLM : les prix fournis localement sont la seule source d'offres.

### Panier éclaté : seuils configurables

En mode `hybrid` (défaut), Panier ne recommande deux drives que si **les deux**
seuils sont atteints. Les valeurs par défaut sont **8 € et 10 %**.

Par ordre de priorité : options CLI > foyer actif > défaut.

```bash
# ponctuel
panier plan --collect leclerc,auchan --split-min-savings-eur 1.5 --split-min-savings-percent 8

# persistant sur le foyer actif
panier profile set --split-min-savings-eur 1.5 --split-min-savings-percent 8
panier profile show          # affiche « Seuil panier éclaté: 1.50 € et 8.0 % »
panier profile set --clear-split   # retour aux seuils par défaut
```

`--split-min-savings-percent` est borné à 100, `--split-min-savings-eur` à ≥ 0.
Un seuil non renseigné garde sa valeur par défaut, indépendamment de l'autre.

### Runs panier / cart

Quand `plan` prépare une action panier, le run est sauvegardé sous `~/.panier/runs/` avec `latest.txt` :

```bash
panier plan --prices offers.yaml --add-to-cart --cart-dry-run
panier cart status
panier cart status --format json
panier cart status --no-browser      # relit seulement le dernier run persistant
panier cart sync                     # compare en lecture seule; `sync` réel reste dry-run
panier cart add --run latest         # dry-run par défaut
panier cart add --run latest --cart-live
panier cart remove --run latest --cart-dry-run
```

### Créneaux de retrait

`panier drive slots` lit les créneaux d'un drive, en **lecture seule** par défaut.
La réservation n'est faite qu'avec `--confirm` **et** `--date`/`--time` :

```bash
panier drive slots --store carrefour
panier drive slots --store leclerc --format json
panier drive slots --store carrefour --date "Mer. 2 Déc." --time "11h30" --confirm
```

| Enseigne | Lecteur | Validé en live |
|---|---|---|
| Carrefour | sélecteur dédié (« Pré-réserver un créneau », jours, plages horaires) | ✅ |
| Leclerc, Super U, Auchan, Intermarché | générique (bouton d'ouverture, jours, plages horaires) | ⚠️ non validé |

Le lecteur générique ne clique rien en lecture seule et rend une note explicite
quand aucun sélecteur n'est trouvé (session non connectée, ou enseigne sans
créneaux en ligne) plutôt qu'un faux « 0 créneau ». Les créneaux dépendent du
magasin déclaré dans le foyer (`store_urls`) ; sans ancre magasin, Leclerc retombe
sur l'URL par défaut du code, qui peut être une page d'erreur — renseigner
`panier profile edit --store-url leclerc=https://fd7-courses.leclercdrive.fr/magasin-…`.

La séparation est volontaire : `plan` décide le panier cible, `cart status` relit l'audit, `cart sync` compare en lecture seule, puis `cart add/remove --cart-live` est l'étape explicite à effet réel.

## Collecte : cache offres TTL et parallélisation

- La collecte multi-drives (`plan/week --collect`) exécute **un worker par store en parallèle**, avec timeout global du cycle (défaut 300 s, `PANIER_COLLECT_TIMEOUT_SECONDS` / `--collect-timeout-seconds`). L'échec ou le timeout d'un store n'affecte jamais les autres.
- Chaque collecte réussie écrit un cache par store et liste d'articles dans `~/.panier/cache/offers/<store>-<hash>.yaml`, TTL 6 h (`--cache-ttl-hours` / `PANIER_CACHE_TTL_HOURS`). Un hit frais = zéro navigateur ; une entrée périmée sert de repli si la recollecte échoue. `--no-cache` force le frais.
- Les payloads `--collect-output` exposent `cache` (source, age_s, stale) et, après recommandation, un bloc informatif `price_history`.

## Historique prix et promos

Chaque collecte fraîche alimente `~/.panier/history.sqlite3` (append-only) :

```bash
panier history show "emmental râpé" [--store leclerc] [--since 30d]
panier history trend "emmental râpé"      # min/moyenne/médiane/dernier, variation %
panier history promos --since 7d          # badge du drive ou baisse ≥ 10 %
```

Deux sources de vérité, dans cet ordre :

1. **Badge promo lu dans le DOM du drive** (`-15% Mardi PASS`, `ICI PRIX MINI`, `10 % cagnottés`). C'est la seule source fiable : le drive sait qu'il applique une offre, la collecte ne voit qu'un instantané.
2. **Baisse ≥ 10 % sur un MÊME produit** par rapport à sa propre médiane historique. Le regroupement se fait sur `(ingrédient, magasin, libellé, prix au kilo)` : comparer deux références du même ingrédient (« Pâtes Eco+ 1 kg » à 0,88 € vs « Penne Turini 500 g » à 0,55 €) ne mesure pas une promotion mais un changement de produit, et le prix au kilo est indispensable puisque les drives réutilisent un même libellé pour plusieurs formats (Carrefour : « Haricots rouges » à 1,45 € et 0,69 €).

Leclerc n'expose aucun badge promo exploitable dans son DOM : seule la détection par baisse de prix fonctionne. Intermarché expose `[data-testid=custom-banner-promotion-id]` : un libellé chiffré (« 5 % en avantage carte », « -80 % sur le 2ème ») est lu comme badge ; les opérations sans pourcentage (« contre la vie chère ») sont ignorées et retombent sur la baisse de prix.

Les drives réutilisent un même libellé pour plusieurs références (Carrefour : « Morceaux de Thon au Naturel SIMPL » à 0,99 € et 1,95 €). L'identité d'un produit est donc sa **référence de fiche lue dans l'URL** — EAN chez Carrefour (`/p/courgettes-3276558381121`), id de fiche chez Super U (`/459339.html`) — et seulement à défaut le couple `libellé + prix au kilo`. Leclerc ne met dans son URL que des numéros de magasin : il reste sur le repli libellé + €/kg.

Le libellé du badge est filtré : Super U place « Afficher le prix 3,46 € /pers » dans le même bloc que ses vrais badges, ce n'est pas une promo.

Chaque collecte stocke aussi `promo` et `promo_label` sur l'offre ; une migration additive (`ALTER TABLE`) ajoute la colonne aux bases existantes sans perdre l'historique.

Le bloc « Historique prix » affiché par `compare/plan/week` est strictement informatif (`--no-price-history` pour le taire) : il ne change jamais la recommandation.

## Coût par recette

```bash
panier recipe cost "Gratin pâtes thon" [--prices offers.yaml]
panier recipe list --sort-cost            # non pricées en dernier
panier recipe suggest --meals 3 --max-cost-per-meal 6
```

Priorité des sources : YAML `--prices` (déterministe) puis historique local ; un ingrédient sans source est listé `unpriced` explicitement (total partiel, jamais d'estimation silencieuse).

## Semaine étendue

```bash
panier week --days 7 --slots dej,diner \
  --max-repeats-per-week 2 [--shuffle-seed 42]
```

Grille jour/slot déterministe : recettes distinctes d'abord, réutilisation prioritaire pour les recettes taguées `batch` dans la limite du cap de répétition. `--shuffle-seed` est la seule source de variabilité. Coût hebdo estimé quand toutes les recettes sont pricées.

## Foyers nommés

Un foyer regroupe allergènes, préférences, magasins activés/désactivés, zone géographique, portions et budget :

```bash
panier profile create famille --from-base --geo-zone 74350 \
  --enable-store leclerc --disable-store intermarche \
  --servings 4 --budget-max-eur 80
panier profile use famille        # active le foyer (profile.yaml reste intouché)
panier profile list | show | set | remove | unuse
```

Tant que le fichier `profiles/active.txt` désigne un foyer, toutes les commandes `profile *` lisent/écrivent ses préférences (`profiles/<nom>.yaml`) et les stores désactivés filtrent les recommandations. Sans foyer actif, comportement historique sur `profile.yaml`. Le schéma accepte entrées simples (`allergies: [crevette]`) et détaillées :

```yaml
dislikes:
  - value: chou fleur
    status: temporary-context   # pénalise le tri au lieu de filtrer
    reason: régime passager
    confidence: medium
```

Confiances (`confirmed > strong > medium > low`) pondèrent le score de suggestion uniquement — l'invariant testé : allergènes et interdits sont rejetés absolument, quel que soit statut ou confiance.

## Tableau de bord

```bash
panier dashboard                 # vue complète texte
panier dashboard --format json   # même payload en JSON
```

Foyer actif, préférences, magasins/budget, état des fichiers locaux, statistiques d'historique, promos détectées (badge drive ou baisse ≥ 10 %) et dernier run panier.

### Dashboard web (LAN)

```bash
panier dashboard --serve                          # http://localhost:8420 (local uniquement)
panier dashboard --serve --host 0.0.0.0 --port 8420   # accessible depuis le réseau LAN
```

- Serveur HTTP stdlib, zéro dépendance ; routes `/` (HTML auto-refresh 60 s) et `/json`.
- Le payload est recalculé à chaque requête : les données suivent les fichiers sans redémarrage.
- `--host` par défaut `127.0.0.1`. Avec `0.0.0.0`, les URLs LAN détectées sont affichées au démarrage.
- **Aucune authentification** : le mode `0.0.0.0` expose vos données locales (préférences, historique) à tout le réseau — à réserver à un LAN de confiance, ou à protéger par pare-feu/reverse-proxy.

## CI et typage progressif

GitHub Actions (Python 3.11/3.12) exécute `ruff check`, `pytest` et `python scripts/check_mypy.py` : les erreurs mypy listées dans `mypy-baseline.txt` sont tolérées, toute nouvelle erreur échoue. Résorption fichier par fichier bienvenue.

## Support drives

| Store | Recherche | Collecte | Panier dry-run | Panier live |
|---|---|---|---|---|
| Leclerc | ✅ (tri=2/4) | ✅ validée | ✅ | ⚠️ anti-bot variable |
| Auchan | ✅ | ✅ validée (profil `courses-auchan`, magasin Viuz En Sallaz + checkpoint, 7/7 articles) | ✅ | ✅ validée |
| Carrefour | ✅ (`/s?q=`) | ✅ validée (profil `courses-carrefour`, 15 offres) | ✅ drawer + libellés `Supprimer … du panier` | ✅ ajout/retrait validés (session connectée) |
| Super U | ✅ (`/recherche?q=`) | ✅ validée (profil `courses-superu`) | ✅ `/panier` + libellés `Retirer une quantité de …` | ✅ ajout/retrait validés (session connectée, identifiants `pass` déclarés) |
| Intermarché | ✅ (`/recherche/`) | ✅ validée (profil `courses-intermarche`, 63 produits sur « riz ») | ✅ drawer `#mini-cart-id` | ✅ ajout validé (PDP « Ajouter au panier ») |

Chaque drive exige son profil déclaré côté Managed Browser (`courses`, `courses-auchan`, `courses-carrefour`, `courses-intermarche`, `courses-superu`) : un profil manquant provoque une erreur HTTP 500 de politique. Le profil est résolu automatiquement par `managed_browser_profile_for_drive`.

## Déterminisme et garde-fou LLM

Panier fonctionne aujourd'hui en déterministe local-first : les commandes de planification, scoring, comparaison et explication n'appellent pas de LLM. Le garde-fou `PANIER_NO_LLM` est disponible pour verrouiller ce comportement avant d'éventuelles intégrations futures :

```bash
panier llm status
PANIER_NO_LLM=1 panier llm status
panier --no-llm llm status
```

`panier llm status` affiche le mode courant, la source du garde-fou et le fait qu'aucun appel LLM n'est implémenté. La variable accepte les valeurs usuelles (`1`, `true`, `yes`, `on` pour activer ; `0`, `false`, `no`, `off` pour désactiver).

Les surfaces d'explication sont également déterministes et sans réseau :

```bash
panier explain item "Tomates concassées bio 400g"
```

Cette commande montre l'entrée, le nom canonique, la requête de recherche locale et une confiance explicite basée sur de simples règles de normalisation. Le module reste minimal pour pouvoir être remplacé/complété par un catalogue produit local.

### Politique d'escalade LLM / réseau

Le flux normal doit rester explicable et rejouable. Une escalade non déterministe n'est acceptable que si l'utilisateur la demande explicitement ou si une commande dédiée la documente clairement :

1. utiliser les règles locales et les fichiers fournis ;
2. afficher les correspondances faibles ou manquantes au lieu de les inventer ;
3. collecter via Managed Browser uniquement avec `drive collect`, `drive open`, `plan --collect` ou `week --collect` ;
4. réserver un éventuel LLM à une étape assistée, auditable et optionnelle (ex. proposition de synonymes ou substitution), jamais à la décision silencieuse du panier final.

Cette approche facilite les tests snapshot/régression, évite les appels externes surprises et garde les recommandations justifiables.

### Second avis JEV (opt-in, consultatif, jamais décisionnel)

`src/panier/jev_advice.py` interroge l'évaluateur structuré SystemOne (`POST {JEV_BASE_URL}/v1/systemone`, défaut `http://192.168.31.59:4000`, modèle `jev-1.13-free`) au point central `_strict_sorted_offers` (`drive.py`). Gate `PANIER_JEV_CALIB=1` (défaut OFF = byte-identical, aucun appel réseau), avec coupe-circuit `PANIER_NO_LLM` qui prime (NO_LLM actif → désactivé même si opt-in). JEV n'est pas un LLM de chat : réponse `choice` top-2 proche en prix (≤ 10 %) et confiance ≥ 0.7 → swap + motif `[jev:pick]`, sinon baseline prix conservée. Timeout court (10 s), cache 300 s/128, validation locale anti-422, fail-open total. Tests : `tests/test_jev_advice.py` (12 verts).

## Philosophie

Panier n'est pas juste un comparateur de drives. Le flux cible est :

```text
profil + allergies + stock + recettes
=> liste de courses consolidée
=> correspondances produits par drive
=> comparaison prix / simplicité
=> recommandation panier
```

Règles importantes :

- jamais d'allergène ou d'ingrédient interdit dans une recommandation ;
- ne pas séparer entre plusieurs drives pour une économie ridicule ;
- afficher les substitutions incertaines plutôt que les valider silencieusement ;
- apprendre progressivement depuis les retours utilisateur, sans questionnaire géant au démarrage.
