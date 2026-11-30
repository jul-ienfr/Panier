import pytest
import typer

from panier.cli import resolve_recipe_arg


def _write_recipes(tmp_path):
    (tmp_path / "recipes.yaml").write_text(
        """- name: Chili sin carne
  ingredients:
    - name: haricots rouges
      quantity: 1
      unit: boîte
- name: Omelette oignons
  ingredients:
    - name: oeufs
      quantity: 3
      unit: pièce
""",
        encoding="utf-8",
    )


def test_resolves_by_exact_name(tmp_path):
    _write_recipes(tmp_path)
    recipe = resolve_recipe_arg("Omelette oignons", tmp_path)
    assert recipe.name == "Omelette oignons"


def test_resolves_by_unique_partial(tmp_path):
    _write_recipes(tmp_path)
    recipe = resolve_recipe_arg("chili", tmp_path)
    assert recipe.name == "Chili sin carne"


def test_unknown_name_lists_available(tmp_path):
    _write_recipes(tmp_path)
    with pytest.raises(typer.BadParameter) as exc:
        resolve_recipe_arg("pizza", tmp_path)
    assert "Chili sin carne" in str(exc.value)


def test_file_path_still_wins(tmp_path):
    _write_recipes(tmp_path)
    single = tmp_path / "one.yaml"
    single.write_text(
        "name: Recette isolée\ningredients:\n  - name: riz\n    quantity: 1\n    unit: kg\n",
        encoding="utf-8",
    )
    recipe = resolve_recipe_arg(str(single), tmp_path)
    assert recipe.name == "Recette isolée"
