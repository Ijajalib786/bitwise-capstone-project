"""Load and validate category definitions. A new category needs no code change."""

from pathlib import Path

import yaml

from app.categories.definition import CategoryDefinition

DEFINITIONS_DIR = Path(__file__).parent / "definitions"


def load_category(path: Path) -> CategoryDefinition:
    # safe_load: a definition file can never construct objects or run code
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    definition = CategoryDefinition.model_validate(data)
    if definition.name != path.stem:
        raise ValueError(f"{path.name}: name '{definition.name}' must match the file name")
    return definition


def load_categories(directory: Path = DEFINITIONS_DIR) -> dict[str, CategoryDefinition]:
    return {
        definition.name: definition
        for definition in (load_category(path) for path in sorted(directory.glob("*.yaml")))
    }
