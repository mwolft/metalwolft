import sys
import unittest
from pathlib import Path

from flask import Flask
from flask_admin import Admin, AdminIndexView, BaseView, expose


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class MenuView(BaseView):
    @expose("/")
    def index(self):
        return self.render("admin/master.html")


class InventoryMenuNavigationTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder=str(ROOT / "src" / "templates"))
        app.secret_key = "synthetic-test-key"
        admin = Admin(app, index_view=AdminIndexView(name="Resumen"), template_mode="bootstrap3")
        admin.add_view(MenuView(name="Productos", endpoint="products", category="Catálogo"))
        for endpoint, name in (
            ("paintreference", "Referencias y precios"),
            ("paintconsumptionconfig", "Consumos medios"),
            ("paintcolorlink", "Colores comerciales"),
            ("paintinventory", "Stock de pinturas"),
            ("paintwork", "Sesiones de pintura"),
            ("paintissues", "Consumos pendientes"),
        ):
            admin.add_view(MenuView(name=name, endpoint=endpoint, category="Inventario"))
        self.client = app.test_client()

    def test_inventory_order_urls_and_other_categories(self):
        html = self.client.get("/admin/paintwork/").get_data(as_text=True)
        menu = html.split('<ul class="dropdown-menu mw-inventory-menu">', 1)[1].split("</ul>", 1)[0]
        expected = (
            "Stock de pinturas", "Sesiones de pintura", "Referencias y precios",
            "Consumos pendientes", "Colores comerciales", "Consumos medios",
        )
        self.assertEqual([menu.index(name) for name in expected], sorted(menu.index(name) for name in expected))
        for endpoint in (
            "paintinventory", "paintwork", "paintreference", "paintissues",
            "paintcolorlink", "paintconsumptionconfig",
        ):
            self.assertIn(f'href="/admin/{endpoint}/"', menu)
        self.assertIn("Operativa diaria", menu)
        self.assertIn("Configuración", menu)
        self.assertIn('class="mw-inventory-menu__icon mw-inventory-menu__brush"', menu)
        self.assertNotIn("glyphicon-brush", menu)
        self.assertIn('<li class="active">\n                              <a href="/admin/paintwork/"', menu)
        self.assertIn('href="/admin/products/"', html)


if __name__ == "__main__":
    unittest.main()
