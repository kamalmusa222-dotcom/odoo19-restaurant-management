from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRestaurant(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.resto_service_charge = 0.0
        cls.tax = cls.env['account.tax'].create({
            'name': 'Resto VAT 15%', 'amount': 15.0, 'amount_type': 'percent', 'type_tax_use': 'sale',
            'company_id': cls.company.id,
        })
        cls.station = cls.env['resto.kitchen.station'].create({'name': 'Test Grill'})
        cls.category = cls.env['resto.menu.category'].create({'name': 'Test Mains', 'station_id': cls.station.id})
        cls.extra = cls.env['resto.extra'].create({'name': 'Test Cheese', 'price': 5.0})
        cls.burger = cls.env['product.product'].create({
            'name': 'Test Burger', 'list_price': 100.0, 'is_resto_item': True, 'sale_ok': True,
            'resto_category_id': cls.category.id, 'taxes_id': [(6, 0, cls.tax.ids)],
            'resto_extra_ids': [(6, 0, cls.extra.ids)],
        })
        cls.water = cls.env['product.product'].create({
            'name': 'Test Water', 'list_price': 10.0, 'is_resto_item': True, 'sale_ok': True,
            'resto_category_id': cls.category.id, 'taxes_id': [(5, 0, 0)],
        })
        cls.env['resto.table'].search([]).action_archive()
        cls.floor = cls.env['resto.floor'].create({'name': 'Test Floor'})
        cls.table = cls.env['resto.table'].create({'name': 'X1', 'floor_id': cls.floor.id, 'seats': 4})
        cls.table2 = cls.env['resto.table'].create({'name': 'X2', 'floor_id': cls.floor.id, 'seats': 2})
        cls.waiter = new_test_user(cls.env, login='resto_waiter', groups='restaurant_management.group_resto_user')
        cls.cook = new_test_user(cls.env, login='resto_cook', groups='restaurant_management.group_resto_kitchen')
        cls.manager = new_test_user(cls.env, login='resto_manager', groups='restaurant_management.group_resto_manager')

    def _waiter_order(self):
        Order = self.env['resto.order'].with_user(self.waiter)
        data = Order.pos_open_table(self.table.id)
        return Order.browse(data['id'])

    def test_station_and_price(self):
        self.assertEqual(self.burger.resto_station_id, self.station)
        order = self._waiter_order()
        order.pos_add_product(self.burger.id, 2, [self.extra.id], 'no onions')
        line = order.line_ids
        self.assertEqual(line.price_unit, 105.0)
        self.assertEqual(line.station_id, self.station)
        self.assertAlmostEqual(order.amount_untaxed, 210.0)
        self.assertAlmostEqual(order.amount_tax, 31.5)
        self.assertAlmostEqual(order.amount_total, 241.5)

    def test_same_product_merges(self):
        order = self._waiter_order()
        order.pos_add_product(self.water.id)
        order.pos_add_product(self.water.id)
        self.assertEqual(len(order.line_ids), 1)
        self.assertEqual(order.line_ids.qty, 2)
        order.pos_add_product(self.water.id, 1, [], 'cold')
        self.assertEqual(len(order.line_ids), 2)

    def test_table_state_and_kitchen_flow(self):
        self.assertEqual(self.table.state, 'free')
        order = self._waiter_order()
        self.table.invalidate_recordset(['state'])
        self.assertEqual(self.table.state, 'occupied')
        # Reopening the table returns the same order
        again = self.env['resto.order'].with_user(self.waiter).pos_open_table(self.table.id)
        self.assertEqual(again['id'], order.id)
        order.pos_add_product(self.burger.id)
        self.assertEqual(order.kitchen_state, 'none')
        order.pos_send_to_kitchen()
        self.assertEqual(order.state, 'confirmed')
        self.assertEqual(order.kitchen_state, 'waiting')
        # The kitchen sees the ticket and works on it
        Kds = self.env['resto.order'].with_user(self.cook)
        data = Kds.kds_load([self.station.id])
        ticket = next(t for t in data['tickets'] if t['id'] == order.id)
        line_ids = [l['id'] for l in ticket['lines']]
        self.env['resto.order.line'].with_user(self.cook).browse(line_ids).kds_set_state('preparing')
        self.assertEqual(order.kitchen_state, 'preparing')
        self.env['resto.order.line'].with_user(self.cook).browse(line_ids).kds_set_state('ready')
        self.assertEqual(order.kitchen_state, 'ready')
        self.assertTrue(order.line_ids.ready_date)
        self.env['resto.order.line'].with_user(self.cook).browse(line_ids).kds_set_state('served')
        self.assertEqual(order.kitchen_state, 'served')
        self.assertFalse(any(t['id'] == order.id for t in Kds.kds_load()['tickets']))
        self.assertTrue(Kds.kds_recall())
        self.assertEqual(order.kitchen_state, 'ready')

    def test_sent_line_cannot_change_qty(self):
        order = self._waiter_order()
        order.pos_add_product(self.burger.id)
        order.pos_send_to_kitchen()
        line = order.line_ids
        with self.assertRaises(UserError):
            order.pos_set_line_qty(line.id, 3)
        order.pos_void_line(line.id)
        self.assertEqual(line.kitchen_state, 'cancel')
        self.assertEqual(order.amount_total, 0.0)

    def test_split_payment_and_change(self):
        order = self._waiter_order()
        order.pos_add_product(self.water.id, 5)  # 50, no tax
        result = order.pos_pay([{'method': 'card', 'amount': 20}])
        self.assertFalse(result['paid'])
        self.assertEqual(order.amount_due, 30.0)
        with self.assertRaises(UserError):
            order.pos_pay([{'method': 'card', 'amount': 31}])
        result = order.pos_pay([{'method': 'cash', 'amount': 50}])
        self.assertTrue(result['paid'])
        self.assertEqual(result['change'], 20.0)
        self.assertEqual(order.state, 'paid')
        self.assertEqual(order.amount_paid, 50.0)
        self.table.invalidate_recordset(['state'])
        self.assertEqual(self.table.state, 'free')
        with self.assertRaises(UserError):
            order.pos_add_product(self.water.id)

    def test_service_charge_and_discount(self):
        self.company.resto_service_charge = 10.0
        order = self._waiter_order()
        order.pos_add_product(self.water.id, 10)  # 100
        self.assertAlmostEqual(order.amount_service, 10.0)
        self.assertAlmostEqual(order.amount_total, 110.0)
        with self.assertRaises(AccessError):
            order.pos_update_order({'discount_rate': 10})
        order.with_user(self.manager).pos_update_order({'discount_rate': 10})
        self.assertAlmostEqual(order.amount_untaxed, 90.0)
        self.assertAlmostEqual(order.amount_total, 99.0)

    def test_transfer_and_merge(self):
        order = self._waiter_order()
        order.pos_add_product(self.water.id)
        data = order.pos_transfer(self.table2.id)
        self.assertEqual(order.table_id, self.table2)
        self.assertEqual(data['id'], order.id)
        other = self.env['resto.order'].with_user(self.waiter).browse(
            self.env['resto.order'].with_user(self.waiter).pos_open_table(self.table.id)['id'])
        other.pos_add_product(self.burger.id)
        merged = other.pos_transfer(self.table2.id)
        self.assertEqual(merged['id'], order.id)
        self.assertEqual(other.state, 'cancel')
        self.assertEqual(len(order.line_ids), 2)

    def test_cancel_rights(self):
        order = self._waiter_order()
        order.pos_add_product(self.burger.id)
        order.pos_send_to_kitchen()
        with self.assertRaises(AccessError):
            order.pos_cancel()
        order.with_user(self.manager).pos_cancel()
        self.assertEqual(order.state, 'cancel')

    def test_sold_out(self):
        self.water.resto_available = False
        order = self._waiter_order()
        with self.assertRaises(UserError):
            order.pos_add_product(self.water.id)

    def test_takeaway_no_table(self):
        data = self.env['resto.order'].with_user(self.waiter).pos_new_order('takeaway')
        order = self.env['resto.order'].browse(data['id'])
        self.assertFalse(order.table_id)
        self.assertTrue(order.ticket_number)
        with self.assertRaises(ValidationError):
            order.table_id = self.table

    def test_invoice(self):
        if not self.env['account.journal'].search([('type', '=', 'sale'), ('company_id', '=', self.company.id)], limit=1):
            self.skipTest('No chart of accounts installed')
        order = self._waiter_order()
        order.pos_add_product(self.burger.id)
        order.pos_pay([{'method': 'card', 'amount': order.amount_total}])
        order.sudo()._create_invoice()
        move = order.invoice_id
        self.assertEqual(move.state, 'posted')
        self.assertAlmostEqual(move.amount_total, order.amount_total)
        self.assertIn(move.payment_state, ('paid', 'in_payment'))

    def test_reservation_flow(self):
        start = fields.Datetime.now() + timedelta(hours=1)
        Reservation = self.env['resto.reservation'].with_user(self.waiter)
        r1 = Reservation.create({'customer_name': 'A', 'phone': '1', 'guests': 2, 'date_start': start})
        r1.action_confirm()
        self.assertEqual(r1.state, 'confirmed')
        self.assertEqual(r1.table_id, self.table2, 'The smallest free table that fits is chosen')
        r2 = Reservation.create({'customer_name': 'B', 'phone': '2', 'guests': 2, 'date_start': start,
                                 'table_id': self.table2.id})
        with self.assertRaises(ValidationError):
            r2.action_confirm()
        r2.table_id = False
        r2.action_confirm()
        self.assertEqual(r2.table_id, self.table)
        self.table2.invalidate_recordset(['state'])
        self.assertEqual(self.table2.state, 'reserved')
        # Opening the reserved table seats the guests
        data = self.env['resto.order'].with_user(self.waiter).pos_open_table(self.table2.id)
        self.assertEqual(r1.state, 'seated')
        order = self.env['resto.order'].browse(data['id'])
        self.assertEqual(order.reservation_id, r1)
        order.pos_add_product(self.water.id)
        order.pos_pay([{'method': 'cash', 'amount': 10}])
        self.assertEqual(r1.state, 'done')

    def test_no_show_cron(self):
        r = self.env['resto.reservation'].create({
            'customer_name': 'Late', 'phone': '3', 'guests': 2,
            'date_start': fields.Datetime.now() - timedelta(hours=2), 'state': 'confirmed',
        })
        self.env['resto.reservation']._cron_mark_no_show()
        self.assertEqual(r.state, 'no_show')

    def test_dashboard_and_floor(self):
        order = self._waiter_order()
        order.pos_add_product(self.water.id, 3)
        order.pos_pay([{'method': 'cash', 'amount': 30}])
        data = self.env['resto.order'].with_user(self.waiter).get_resto_dashboard()
        self.assertGreaterEqual(data['kpis']['sales_today'], 30.0)
        self.assertEqual(len(data['days']), 14)
        status = self.env['resto.order'].with_user(self.waiter).pos_load_data()
        self.assertTrue(any(f['id'] == self.floor.id for f in status['floors']))
        with self.assertRaises(AccessError):
            self.env['resto.order'].with_user(self.cook).pos_load_data()

    def test_reports_render(self):
        order = self._waiter_order()
        order.pos_add_product(self.burger.id, 1, [self.extra.id])
        order.pos_send_to_kitchen()
        for xmlid, records in (
            ('restaurant_management.action_report_resto_receipt', order),
            ('restaurant_management.action_report_resto_kitchen_ticket', order),
            ('restaurant_management.action_report_resto_table_qr', self.table),
        ):
            html, _fmt = self.env['ir.actions.report']._render_qweb_html(xmlid, records.ids)
            self.assertTrue(html)
