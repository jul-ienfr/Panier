import pytest
import typer

from panier.cli import read_shopping_items_arg


def test_inline_list_parses_names():
    items = read_shopping_items_arg("riz, thon ,lait")
    assert [item.name for item in items] == ["riz", "thon", "lait"]
    assert all(item.quantity is None and item.unit is None for item in items)


def test_yaml_file_still_wins(tmp_path):
    path = tmp_path / "list.yaml"
    path.write_text("items:\n  - name: riz\n    quantity: 2\n", encoding="utf-8")
    items = read_shopping_items_arg(str(path))
    assert items[0].name == "riz"
    assert items[0].quantity == 2


def test_empty_value_is_rejected():
    with pytest.raises(typer.BadParameter):
        read_shopping_items_arg("  ,  ")
