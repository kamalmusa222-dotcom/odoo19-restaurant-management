from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestRestaurantHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.write({'resto_qr_ordering': True, 'resto_qr_auto_send': True,
                               'resto_online_ordering': True, 'resto_auto_confirm_reservation': True})
        cls.category = cls.env['resto.menu.category'].create({'name': 'Web Category'})
        cls.dish = cls.env['product.product'].create({
            'name': 'Web Falafel', 'list_price': 12.0, 'is_resto_item': True, 'sale_ok': True,
            'resto_category_id': cls.category.id,
        })
        cls.hidden = cls.env['product.product'].create({'name': 'Not On Menu', 'list_price': 1.0})
        floor = cls.env['resto.floor'].create({'name': 'Web Floor'})
        cls.table = cls.env['resto.table'].create({'name': 'W1', 'floor_id': floor.id, 'seats': 4})

    def _json(self, url, params):
        return self.make_jsonrpc_request(url, params)

    def test_pages(self):
        res = self.url_open('/restaurant')
        self.assertEqual(res.status_code, 200)
        self.assertIn('Web Falafel', res.text)
        self.assertNotIn('Not On Menu', res.text)
        res = self.url_open('/restaurant/table/%s' % self.table.access_token)
        self.assertEqual(res.status_code, 200)
        self.assertIn('W1', res.text)
        self.assertEqual(self.url_open('/restaurant/table/nope').status_code, 404)
        self.assertEqual(self.url_open('/restaurant/reserve').status_code, 200)
        self.assertEqual(self.url_open('/restaurant/image/%s' % self.dish.id).status_code, 200)
        self.assertEqual(self.url_open('/restaurant/image/%s' % self.hidden.id).status_code, 404)

    def test_qr_order_and_tracking(self):
        result = self._json('/restaurant/cart/submit', {
            'mode': 'table', 'token': self.table.access_token,
            'lines': [{'product_id': self.dish.id, 'qty': 2, 'extra_ids': [], 'note': ''}],
        })
        self.assertIn('url', result, result)
        order = self.env['resto.order'].search([('table_id', '=', self.table.id)], limit=1)
        self.assertEqual(order.source, 'qr')
        self.assertEqual(order.kitchen_state, 'waiting')
        self.assertEqual(order.line_ids.qty, 2)
        # A second QR order is added to the same open table order
        self._json('/restaurant/cart/submit', {
            'mode': 'table', 'token': self.table.access_token,
            'lines': [{'product_id': self.dish.id, 'qty': 1}],
        })
        self.assertEqual(self.env['resto.order'].search_count([('table_id', '=', self.table.id)]), 1)
        self.assertEqual(sum(order.line_ids.mapped('qty')), 3)
        page = self.url_open(result['url'])
        self.assertEqual(page.status_code, 200)
        status = self._json(result['url'] + '/status', {})
        self.assertEqual(status['step'], 'received')
        # Call waiter
        self._json('/restaurant/table/%s/call' % self.table.access_token, {'kind': 'bill'})
        self.assertEqual(self.table.call_state, 'bill')

    def test_online_order_validation(self):
        result = self._json('/restaurant/cart/submit', {
            'mode': 'online', 'lines': [{'product_id': self.dish.id, 'qty': 1}],
        })
        self.assertIn('error', result)
        result = self._json('/restaurant/cart/submit', {
            'mode': 'online', 'customer_name': 'Web Guest', 'phone': '0500',
            'lines': [{'product_id': self.hidden.id, 'qty': 1}],
        })
        self.assertIn('error', result)
        result = self._json('/restaurant/cart/submit', {
            'mode': 'online', 'customer_name': 'Web Guest', 'phone': '0500',
            'lines': [{'product_id': self.dish.id, 'qty': 1}],
        })
        self.assertIn('url', result)
        order = self.env['resto.order'].search([('customer_name', '=', 'Web Guest')])
        self.assertEqual(order.order_type, 'takeaway')
        self.assertEqual(order.source, 'website')

    def test_reservation_submit(self):
        page = self.url_open('/restaurant/reserve')
        csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        day = fields.Date.today() + timedelta(days=2)
        res = self.url_open('/restaurant/reserve/submit', data={
            'csrf_token': csrf, 'date': day.isoformat(), 'time': '19:30', 'guests': '3',
            'name': 'Web Booker', 'phone': '0555', 'email': 'booker@example.com', 'occasion': 'birthday',
        })
        self.assertEqual(res.status_code, 200)
        reservation = self.env['resto.reservation'].search([('customer_name', '=', 'Web Booker')])
        self.assertTrue(reservation)
        self.assertEqual(reservation.source, 'website')
        self.assertEqual(reservation.state, 'confirmed')
        self.assertTrue(reservation.table_id)
        # Past dates are refused
        res = self.url_open('/restaurant/reserve/submit', data={
            'csrf_token': csrf, 'date': '2020-01-01', 'time': '19:30', 'guests': '2',
            'name': 'Too Late', 'phone': '0555',
        })
        self.assertFalse(self.env['resto.reservation'].search([('customer_name', '=', 'Too Late')]))
