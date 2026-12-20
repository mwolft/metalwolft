"""Presentation-only checks for the compact paint purchasing summary."""

import unittest
from decimal import Decimal
from pathlib import Path

from jinja2 import Environment, FileSystemLoader


TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "templates"


def reference(name, deficit, bottles):
    return {
        "color_name": name,
        "brand_range": "Marca de prueba",
        "forecast": {
            "deficit": Decimal(deficit),
            "bottles": bottles,
            "package_liters": Decimal("2.500"),
        },
    }


def render(primer_needed=0, primer_refs=(), colors=()):
    environment = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True)
    return environment.get_template("admin/_paint_purchase_summary.html").render(
        paint_production={
            "primer": {"needed": Decimal(primer_needed), "references": primer_refs},
            "colors": colors,
        },
        liters=lambda value: format(Decimal(value), ".3f").rstrip("0").rstrip(".") or "0",
    )


class PaintPurchaseSummaryTests(unittest.TestCase):
    def test_empty_and_fully_covered_needs_have_no_purchase_rows(self):
        color = {"label": "Azul", "swatch": "#123456", "needed": Decimal("2"),
                 "references": [reference("Azul", "0", 0), reference("Azul alternativo", "1", 1)]}
        html = render(colors=[color])
        self.assertIn("No se necesitan compras", html)
        self.assertNotIn("admin-paint__buy-row", html)

    def test_alternatives_do_not_duplicate_the_purchase_need(self):
        color = {"label": "Azul", "swatch": "#123456", "needed": Decimal("3"),
                 "references": [reference("Azul A", "1", 1), reference("Azul B", "2", 1)]}
        html = render(colors=[color])
        self.assertEqual(html.count('class="admin-paint__buy-row"'), 1)
        self.assertIn("2 alternativas", html)
        self.assertNotIn("Azul B", html)
        self.assertNotIn("No se necesitan compras", html)

    def test_missing_reference_and_primer_are_shown_once(self):
        color = {"label": "Rojo", "swatch": "#ab1234", "needed": Decimal("1.200"),
                 "references": []}
        html = render(primer_needed="2", primer_refs=[reference("Imprimación", "0.500", 1)],
                      colors=[color])
        self.assertEqual(html.count('class="admin-paint__buy-row"'), 2)
        self.assertIn("Rojo", html)
        self.assertIn("Sin referencia · Déficit 1.2 L", html)
        self.assertIn("1 bote", html)


if __name__ == "__main__":
    unittest.main()
