from importlib import import_module

import pytest

MODULES = (
    "slidefind",
    "slidefind.models",
    "slidefind.analysis",
    "slidefind.api",
    "slidefind.api.schemas",
    "slidefind.index",
    "slidefind.indexing",
    "slidefind.parsing",
    "slidefind.ranking",
    "slidefind.search",
    "slidefind.web",
)


@pytest.mark.parametrize("module_name", MODULES)
def test_package_module_imports(module_name: str) -> None:
    assert import_module(module_name).__name__ == module_name
