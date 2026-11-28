import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from flask import Flask  # noqa: E402

from api import admin as admin_module  # noqa: E402
from api.models import Categories, Products, Subcategories, db  # noqa: E402


class ProductPriceAdminTest(unittest.TestCase):
    def setUp(self):
        self.original_credentials = (admin_module.ADMIN_USER, admin_module.ADMIN_PW)
        admin_module.ADMIN_USER = "price-admin"
        admin_module.ADMIN_PW = "test-secret"
        self.app = Flask(__name__, template_folder=str(ROOT / "src" / "templates"),
                         static_folder=str(ROOT / "src" / "static"))
        self.app.config.update(TESTING=True, SECRET_KEY="test",
                               SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                               SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        admin_module.setup_admin(self.app)
        with self.app.app_context():
            db.create_all()
            first = Categories(nombre="Rejas", descripcion="Test", slug="rejas-test")
            second = Categories(nombre="Otros", descripcion="Test", slug="otros-test")
            subcategory = Subcategories(nombre="Fijas", categoria=first)
            db.session.add_all([first, second, subcategory])
            db.session.flush()
            db.session.add_all([
                Products(nombre="Albany", slug="albany-test", descripcion="Test", categoria=first,
                         subcategoria=subcategory, sort_order=1, precio=100, precio_rebajado=80),
                Products(nombre="Dakota", slug="dakota-test", descripcion="Test", categoria=first,
                         subcategoria=subcategory, sort_order=2, precio=120),
                Products(nombre="Otro", slug="otro-test", descripcion="Test", categoria=second,
                         sort_order=3, precio=90, published=False, available_for_sale=False),
            ])
            db.session.commit()
            self.ids = {item.nombre: item.id for item in db.session.execute(db.select(Products)).scalars()}
            self.category_id = first.id
            self.subcategory_id = subcategory.id
        self.client = self.app.test_client()

    def tearDown(self):
        admin_module.ADMIN_USER, admin_module.ADMIN_PW = self.original_credentials
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def auth(self):
        token = base64.b64encode(b"price-admin:test-secret").decode()
        return {"Authorization": f"Basic {token}"}

    def csrf(self):
        self.client.get('/admin/productprices/', headers=self.auth())
        with self.client.session_transaction() as browser_session:
            return browser_session['product_price_csrf']

    def post(self, changes, token=None):
        return self.client.post('/admin/productprices/', json={'changes': changes},
                                headers={**self.auth(), 'X-CSRF-Token': token or self.csrf()})

    def test_authentication_filters_and_compact_columns(self):
        self.assertEqual(self.client.get('/admin/productprices/').status_code, 401)
        response = self.client.get('/admin/productprices/', headers=self.auth())
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertLess(html.index('Albany'), html.index('Dakota'))
        self.assertIn('Precio habitual · €/m²', html)
        self.assertIn('Rebaja activa: 80.00 €/m²', html)
        self.assertNotIn('<th>Precio rebajado</th>', html)
        filtered = self.client.get(f'/admin/productprices/?category_id={self.category_id}'
                                   f'&subcategory_id={self.subcategory_id}&published=1', headers=self.auth())
        self.assertIn('Albany', filtered.get_data(as_text=True))
        self.assertNotIn('Otro</td>', filtered.get_data(as_text=True))
        self.assertEqual(self.client.get('/admin/productprices/?published=0',
                                         headers=self.auth()).status_code, 200)

    def test_single_and_bulk_save_are_atomic_and_notify_after_commit(self):
        token = self.csrf()
        self.assertEqual(self.post([{'id': self.ids['Albany'], 'original': '100', 'price': '110.00'}],
                                   token='invalid').status_code, 400)
        with patch('api.admin.revalidate_product_prices_cache', return_value=True) as notify:
            response = self.post([
                {'id': self.ids['Albany'], 'original': '100', 'price': '110.00'},
                {'id': self.ids['Dakota'], 'original': '120', 'price': '125.50'},
            ], token=token)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()['saved'], 2)
            notify.assert_called_once()
        with self.app.app_context():
            self.assertEqual(Products.query.get(self.ids['Albany']).precio, 110)
            self.assertEqual(Products.query.get(self.ids['Dakota']).precio, 125.5)
            self.assertEqual(Products.query.get(self.ids['Albany']).precio_rebajado, 80)

    def test_invalid_batch_and_stale_price_leave_all_rows_unchanged(self):
        token = self.csrf()
        malformed = self.client.post('/admin/productprices/', json=['invalid'], headers={
            **self.auth(), 'X-CSRF-Token': token})
        self.assertEqual(malformed.status_code, 400)
        valid = {'id': self.ids['Dakota'], 'original': '120', 'price': '130.00'}
        for invalid in (
            {'id': self.ids['Albany'], 'original': '100', 'price': '0'},
            {'id': self.ids['Albany'], 'original': '100', 'price': '99.999'},
            {'id': self.ids['Albany'], 'original': '100', 'price': '70'},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.post([valid, invalid], token=token).status_code, 400)
        self.assertEqual(self.post([valid, {'id': self.ids['Albany'], 'original': '99',
                                            'price': '110'}], token=token).status_code, 409)
        with self.app.app_context():
            self.assertEqual(Products.query.get(self.ids['Dakota']).precio, 120)
            self.assertEqual(Products.query.get(self.ids['Albany']).precio, 100)

    def test_failed_cache_notification_does_not_undo_committed_price(self):
        with patch('api.admin.revalidate_product_prices_cache', return_value=False):
            response = self.post([{'id': self.ids['Dakota'], 'original': '120',
                                   'price': '121'}])
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()['cache_revalidated'])
        with self.app.app_context():
            self.assertEqual(Products.query.get(self.ids['Dakota']).precio, 121)


if __name__ == '__main__':
    unittest.main()
