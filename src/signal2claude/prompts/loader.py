"""Load prompt templates bundled with the package.

Templates are plain ``.txt`` files stored next to this module so they are
versioned with the code and available regardless of the working directory.
"""

from __future__ import annotations

from importlib import resources

_PACKAGE = "signal2claude.prompts"


def load_prompt(name: str) -> str:
    """Return the text of the prompt template ``name``.

    Args:
        name: Template name without extension (e.g. ``"default"``).

    Returns:
        The template contents.

    Raises:
        FileNotFoundError: if the template does not exist.
    """
    resource = resources.files(_PACKAGE).joinpath(f"{name}.txt")
    if not resource.is_file():
        raise FileNotFoundError(f"Prompt template not found: {name}")
    return resource.read_text(encoding="utf-8")
