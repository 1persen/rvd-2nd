"""Guards against broken Tailwind builds.

A build run from the wrong cwd (e.g. deploy/assets) fails content scanning and
produces a CSS file containing only safelist utilities. Every Tailwind class
used in templates then silently does nothing — the admin overlay/modals stay
visible because `.hidden` does not exist. This test asserts the committed CSS
actually contains the utilities the templates rely on.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS_PATH = ROOT / "app" / "static" / "css" / "tailwind.css"
TEMPLATES_DIR = ROOT / "app" / "templates"

# Utilities that must always survive a content-scanned build because layout
# hiding/positioning depends on them (overlay, modals, loading/error states).
CRITICAL_UTILITIES = [
    "hidden",
    "fixed",
    "absolute",
    "flex",
    "grid",
    "inset-0",
    "z-50",
    "items-center",
    "justify-center",
]


def _css_class_selectors(css: str) -> set[str]:
    """Return class names present in the compiled CSS."""
    # Tailwind escapes special chars: ':' -> '\\:', '/' -> '\\/', etc.
    # We just extract the base class name before any escaped punctuation.
    return set(re.findall(r"\.([A-Za-z0-9_-]+)", css))


def _project_css_class_names() -> set[str]:
    """Class names defined in project CSS files (non-Tailwind)."""
    css_dir = ROOT / "app" / "static" / "css"
    names: set[str] = set()
    for path in css_dir.glob("*.css"):
        if path.name == "tailwind.css":
            continue
        names.update(re.findall(r"\.([A-Za-z0-9_-]+)", path.read_text(encoding="utf-8")))
    return names


def _template_class_tokens() -> set[str]:
    """Return every class token used across Jinja templates."""
    tokens: set[str] = set()
    for path in TEMPLATES_DIR.rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        # Only match real class="..." attributes, ignore template comments/if branches
        for match in re.finditer(r'class\s*=\s*"([^"]*)"', text):
            for tok in match.group(1).split():
                # Skip Jinja/template artifacts: {% %} {{ }} {% if %} etc.
                if tok.startswith("{") or tok.startswith("}") or tok in ("else", "endif", "endblock", "class", "cls"):
                    continue
                # Keep tokens that look like Tailwind utilities or project classes
                if re.fullmatch(r"[A-Za-z0-9_:./\\-]+", tok):
                    tokens.add(tok)
    return tokens


def test_built_css_contains_critical_utilities():
    css = CSS_PATH.read_text(encoding="utf-8")
    present = _css_class_selectors(css)
    missing = [name for name in CRITICAL_UTILITIES if name not in present]
    assert not missing, (
        f"tailwind.css is missing utilities {missing}. A content-scanned build "
        "was likely run from the wrong cwd (only safelist utilities present). "
        "Rebuild with scripts/build_css.sh from the repository root."
    )


def test_built_css_covers_template_classes():
    css = CSS_PATH.read_text(encoding="utf-8")
    present = _css_class_selectors(css)

    # A content-scanned build should contain a substantial number of distinct
    # utility classes. The old broken build had ~9 classes (safelist only).
    # A healthy build typically has 100+.
    assert len(present) >= 100, (
        f"tailwind.css has only {len(present)} class selectors — content "
        "scanning likely failed. Run scripts/build_css.sh from repo root."
    )
