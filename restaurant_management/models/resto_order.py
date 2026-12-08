import uuid
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

ORDER_TYPES = [('dine_in', 'Dine In'), ('takeaway', 'Takeaway'), ('delivery', 'Delivery')]
KITCHEN_STATES = [
    ('draft', 'Not Sent'),
    ('waiting', 'Waiting'),
    ('preparing', 'Preparing'),
    ('ready', 'Ready'),
    ('served', 'Served'),
    ('cancel', 'Cancelled'),
]
PAYMENT_METHODS = [('cash', 'Cash'), ('card', 'Card'), ('online', 'Online')]
POS_EDITABLE_FIELDS = {
    'guests', 'customer_name', 'customer_phone', 'partner_id', 'note', 'discount_rate',
    'delivery_address', 'order_type',
}


class RestoOrder(models.Model):
    _name = 'resto.order'
    _description = 'Restaurant Order'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_order desc, id desc'

    name = fields.Char(string='Order', default='/', copy=False, readonly=True, index=True)
    ticket_number = fields.Integer(string='Ticket #', copy=False, readonly=True,
                                   help='Short daily number called out to customers.')
    access_token = fields.Char(copy=False, index=True, default=lambda self: uuid.uuid4().hex)
    date_order = fields.Datetime(string='Date', default=fields.Datetime.now, required=True, index=True)
    order_type = fields.Selection(ORDER_TYPES, string='Type', default='dine_in', required=True, tracking=True)
    source = fields.Selection([
        ('pos', 'POS'), ('qr', 'QR Table'), ('website', 'Website'), ('backend', 'Back Office'),
    ], default='backend', required=True, readonly=True)
    table_id = fields.Many2one('resto.table', index=True, tracking=True)
    floor_id = fields.Many2one(related='table_id.floor_id', store=True)
    guests = fields.Integer(default=1)
    partner_id = fields.Many2one('res.partner', string='Customer', tracking=True)
    customer_name = fields.Char()
    customer_phone = fields.Char(string='Phone')
    delivery_address = fields.Text()
    user_id = fields.Many2one('res.users', string='Waiter', default=lambda self: self.env.user, tracking=True)
    reservation_id = fields.Many2one('resto.reservation', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)
    currency_id = fields.Many2one(related='company_id.currency_id', store=True)
    line_ids = fields.One2many('resto.order.line', 'order_id', string='Order Lines', copy=True)
    payment_ids = fields.One2many('resto.order.payment', 'order_id', string='Payments', copy=False)
    note = fields.Text(string='Kitchen Note')
    state = fields.Selection([
        ('draft', 'Open'),
        ('confirmed', 'In Progress'),
        ('paid', 'Paid'),
        ('cancel', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False, index=True)
    kitchen_state = fields.Selection([
        ('none', 'Not Sent'), ('waiting', 'Waiting'), ('preparing', 'Preparing'),
        ('ready', 'Ready'), ('served', 'Served'),
    ], compute='_compute_kitchen_state', store=True, string='Kitchen Status')
    discount_rate = fields.Float(string='Discount (%)')
    service_charge_rate = fields.Float(string='Service Charge (%)',
                                       default=lambda self: self.env.company.resto_service_charge)
    amount_untaxed = fields.Monetary(compute='_compute_amounts', store=True, string='Untaxed Amount')
    amount_tax = fields.Monetary(compute='_compute_amounts', store=True, string='Taxes')
    amount_service = fields.Monetary(compute='_compute_amounts', store=True, string='Service Charge')
    amount_total = fields.Monetary(compute='_compute_amounts', store=True, string='Total', tracking=True)
    amount_paid = fields.Monetary(compute='_compute_amount_paid', store=True, string='Paid')
    amount_due = fields.Monetary(compute='_compute_amount_paid', store=True, string='Amount Due')
    paid_date = fields.Datetime(readonly=True, copy=False, index=True)
    invoice_id = fields.Many2one('account.move', readonly=True, copy=False)
    item_count = fields.Float(compute='_compute_amounts', store=True, string='Items')

    _discount_range = models.Constraint('CHECK(discount_rate >= 0 AND discount_rate <= 100)',
                                        'The discount must be between 0 and 100%.')

    # ------------------------------------------------------------------
    # Computes & ORM
    # ------------------------------------------------------------------
    @api.depends('line_ids.kitchen_state')
    def _compute_kitchen_state(self):
        for order in self:
            states = set(order.line_ids.mapped('kitchen_state')) - {'draft', 'cancel'}
            if not states:
                order.kitchen_state = 'none'
            elif states == {'served'}:
                order.kitchen_state = 'served'
            elif states <= {'ready', 'served'}:
                order.kitchen_state = 'ready'
            elif states & {'preparing', 'ready', 'served'}:
                order.kitchen_state = 'preparing'
            else:
                order.kitchen_state = 'waiting'

    @api.depends('line_ids.price_subtotal', 'line_ids.price_total', 'line_ids.qty', 'line_ids.kitchen_state',
                 'service_charge_rate')
    def _compute_amounts(self):
        for order in self:
            lines = order.line_ids.filtered(lambda l: l.kitchen_state != 'cancel')
            untaxed = sum(lines.mapped('price_subtotal'))
            total = sum(lines.mapped('price_total'))
            service = order.currency_id.round(untaxed * order.service_charge_rate / 100.0) \
                if order.currency_id else untaxed * order.service_charge_rate / 100.0
            order.amount_untaxed = untaxed
            order.amount_tax = total - untaxed
            order.amount_service = service
            order.amount_total = total + service
            order.item_count = sum(lines.mapped('qty'))

    @api.depends('payment_ids.amount', 'amount_total')
    def _compute_amount_paid(self):
        for order in self:
            order.amount_paid = sum(order.payment_ids.mapped('amount'))
            order.amount_due = max(order.amount_total - order.amount_paid, 0.0)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('resto.order') or '/'
            if not vals.get('ticket_number'):
                vals['ticket_number'] = self._next_ticket_number()
        return super().create(vals_list)

    def _next_ticket_number(self):
        start, _end = self._today_bounds()
        last = self.sudo().search([('date_order', '>=', start)], order='ticket_number desc', limit=1)
        return (last.ticket_number or 0) + 1

    @api.model
    def _today_bounds(self, day=None):
        """UTC bounds of a day in the user's timezone."""
        tz = pytz.timezone(self.env.user.tz or self.env.context.get('tz') or 'UTC')
        day = day or fields.Date.context_today(self)
        start = tz.localize(datetime.combine(day, time.min)).astimezone(pytz.UTC).replace(tzinfo=None)
        return start, start + timedelta(days=1)

    @api.depends('name', 'table_id', 'ticket_number')
    def _compute_display_name(self):
        for order in self:
            label = order.name or ''
            if order.table_id:
                label = '%s - %s' % (label, order.table_id.name)
            order.display_name = label

    @api.constrains('order_type', 'table_id')
    def _check_table(self):
        for order in self:
            if order.order_type != 'dine_in' and order.table_id:
                raise ValidationError(self.env._('Only dine-in orders can be linked to a table.'))

    def unlink(self):
        if any(order.state == 'paid' for order in self):
            raise UserError(self.env._('Paid orders cannot be deleted. Cancel them through a credit note instead.'))
        return super().unlink()

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_send_to_kitchen(self):
        for order in self:
            if order.state in ('paid', 'cancel') and order.kitchen_state == 'none':
                continue
            if order.state == 'cancel':
                raise UserError(self.env._('A cancelled order cannot be sent to the kitchen.'))
            lines = order.line_ids.filtered(lambda l: l.kitchen_state == 'draft')
            if not lines:
                continue
            lines.write({'kitchen_state': 'waiting', 'sent_date': fields.Datetime.now()})
            if order.state == 'draft':
                order.state = 'confirmed'
        return True

    def action_mark_served(self):
        self.line_ids.filtered(lambda l: l.kitchen_state in ('waiting', 'preparing', 'ready')).write({
            'kitchen_state': 'served', 'served_date': fields.Datetime.now(),
        })
        return True

    def action_cancel(self):
        for order in self:
            if order.state == 'paid':
                raise UserError(self.env._('A paid order cannot be cancelled.'))
            sent = order.line_ids.filtered(lambda l: l.kitchen_state not in ('draft', 'cancel'))
            if sent and not self.env.user.has_group('restaurant_management.group_resto_manager'):
                raise AccessError(self.env._('Only a restaurant manager can cancel an order already sent to the kitchen.'))
            order.line_ids.write({'kitchen_state': 'cancel'})
            order.state = 'cancel'
        return True

    def action_reset_draft(self):
        self.filtered(lambda o: o.state == 'cancel').write({'state': 'draft'})
        return True

    def action_open_payment(self):
        self.ensure_one()
        return {
            'name': self.env._('Register Payment'),
            'type': 'ir.actions.act_window',
            'res_model': 'resto.payment.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id},
        }

    def _register_payments(self, payments):
        """payments: list of {'method': 'cash'|'card'|'online', 'amount': float}.
        Returns the change to give back (cash overpayment)."""
        self.ensure_one()
        if self.state == 'cancel':
            raise UserError(self.env._('A cancelled order cannot be paid.'))
        if self.state == 'paid':
            raise UserError(self.env._('This order is already paid.'))
        if not self.line_ids.filtered(lambda l: l.kitchen_state != 'cancel'):
            raise UserError(self.env._('Add at least one item before paying.'))
        rounding = self.currency_id.rounding
        due = self.amount_due
        change = 0.0
        vals_list = []
        for payment in payments:
            method = payment.get('method')
            amount = float(payment.get('amount') or 0.0)
            if method not in dict(PAYMENT_METHODS):
                raise UserError(self.env._('Unknown payment method: %s', method))
            if float_compare(amount, 0.0, precision_rounding=rounding) <= 0:
                continue
            if float_compare(amount, due, precision_rounding=rounding) > 0:
                if method != 'cash':
                    raise UserError(self.env._('Only cash payments may exceed the amount due.'))
                change += amount - due
                amount = due
            if float_is_zero(amount, precision_rounding=rounding):
                continue
            vals_list.append({'order_id': self.id, 'method': method, 'amount': amount})
            due -= amount
        if not vals_list:
            raise UserError(self.env._('Enter a payment amount.'))
        self.env['resto.order.payment'].create(vals_list)
        if float_is_zero(self.amount_due, precision_rounding=rounding):
            self._action_paid()
        return self.currency_id.round(change)

    def _action_paid(self):
        for order in self:
            if order.line_ids.filtered(lambda l: l.kitchen_state == 'draft'):
                order.action_send_to_kitchen()
            order.write({'state': 'paid', 'paid_date': fields.Datetime.now()})
            if order.table_id:
                order.table_id.sudo().action_clear_call()
            if order.reservation_id and order.reservation_id.state == 'seated':
                order.reservation_id.state = 'done'
            if order.company_id.resto_auto_invoice and not order.invoice_id:
                order._create_invoice()

    # ------------------------------------------------------------------
    # Accounting
    # ------------------------------------------------------------------
    def _get_walkin_partner(self):
        return self.env.ref('restaurant_management.partner_walkin_customer', raise_if_not_found=False) \
            or self.env.company.partner_id

    def _prepare_invoice_vals(self):
        self.ensure_one()
        lines = []
        for line in self.line_ids.filtered(lambda l: l.kitchen_state != 'cancel'):
            lines.append(Command.create({
                'product_id': line.product_id.id,
                'name': line._get_full_name(),
                'quantity': line.qty,
                'price_unit': line.price_unit,
                'discount': line._get_effective_discount(),
                'tax_ids': [Command.set(line.tax_ids.ids)],
            }))
        if not self.currency_id.is_zero(self.amount_service):
            lines.append(Command.create({
                'name': self.env._('Service charge (%s%%)', self.service_charge_rate),
                'quantity': 1,
                'price_unit': self.amount_service,
                'tax_ids': [Command.clear()],
            }))
        return {
            'move_type': 'out_invoice',
            'partner_id': (self.partner_id or self._get_walkin_partner()).id,
            'company_id': self.company_id.id,
            'invoice_origin': self.name,
            'ref': self.name,
            'invoice_line_ids': lines,
        }

    def _get_payment_journal(self, method):
        company = self.company_id
        Journal = self.env['account.journal']
        if method == 'cash':
            journal = company.resto_cash_journal_id or Journal.search(
                [('type', '=', 'cash'), ('company_id', '=', company.id)], limit=1)
        else:
            journal = company.resto_bank_journal_id or Journal.search(
                [('type', '=', 'bank'), ('company_id', '=', company.id)], limit=1)
        return journal or Journal.search([('type', 'in', ('cash', 'bank')), ('company_id', '=', company.id)], limit=1)

    def _create_invoice(self):
        moves = self.env['account.move']
        for order in self:
            if order.invoice_id:
                moves |= order.invoice_id
                continue
            if order.state != 'paid':
                raise UserError(self.env._('Only paid orders can be invoiced (%s).', order.name))
            move = self.env['account.move'].sudo().create(order._prepare_invoice_vals())
            move.action_post()
            order.invoice_id = move
            # Register the payments, one per journal.
            amounts = defaultdict(float)
            for payment in order.payment_ids:
                journal = order._get_payment_journal(payment.method)
                if journal:
                    amounts[journal] += payment.amount
            for journal, amount in amounts.items():
                register = self.env['account.payment.register'].sudo().with_context(
                    active_model='account.move', active_ids=move.ids,
                ).create({
                    'journal_id': journal.id,
                    'amount': min(amount, move.amount_residual),
                    'payment_date': fields.Date.context_today(order),
                    'communication': order.name,
                })
                register._create_payments()
            moves |= move
        return moves

    def action_create_invoice(self):
        moves = self._create_invoice()
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_move_out_invoice_type')
        if len(moves) == 1:
            action.update(views=[(False, 'form')], res_id=moves.id)
        else:
            action['domain'] = [('id', 'in', moves.ids)]
        return action

    def action_view_invoice(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.invoice_id.id,
            'views': [(False, 'form')],
        }

    def action_print_receipt(self):
        return self.env.ref('restaurant_management.action_report_resto_receipt').report_action(self)

    def action_print_kitchen_ticket(self):
        return self.env.ref('restaurant_management.action_report_resto_kitchen_ticket').report_action(self)

    def get_tracking_url(self):
        self.ensure_one()
        return '/restaurant/order/%s' % self.access_token

    # ------------------------------------------------------------------
    # Touch POS API (called from the OWL client action)
    # ------------------------------------------------------------------
    def _check_pos_access(self):
        if not self.env.user.has_group('restaurant_management.group_resto_user'):
            raise AccessError(self.env._('You need the restaurant Waiter / Cashier access to use the POS.'))

    @api.model
    def _pos_product_data(self, products):
        data = []
        for product in products:
            tmpl = product.product_tmpl_id
            data.append({
                'id': product.id,
                'name': product.display_name,
                'price': product.lst_price,
                'category_id': tmpl.resto_category_id.id,
                'has_image': bool(tmpl.image_128),
                'available': tmpl.resto_available,
                'extra_ids': tmpl.resto_extra_ids.ids,
                'description': tmpl.resto_description or '',
                'prep_time': tmpl.resto_prep_time,
                'vegetarian': tmpl.resto_vegetarian,
                'vegan': tmpl.resto_vegan,
                'gluten_free': tmpl.resto_gluten_free,
                'spicy': int(tmpl.resto_spicy_level or 0),
                'special': tmpl.resto_chef_special,
                'is_new': tmpl.resto_is_new,
                'calories': tmpl.resto_calories,
            })
        return data

    @api.model
    def _resto_menu_products(self):
        return self.env['product.product'].search([
            ('is_resto_item', '=', True), ('sale_ok', '=', True),
            '|', ('company_id', '=', False), ('company_id', '=', self.env.company.id),
        ], order='resto_sequence, name')

    @api.model
    def pos_load_data(self):
        self._check_pos_access()
        company = self.env.company
        categories = self.env['resto.menu.category'].search([])
        extras = self.env['resto.extra'].search([])
        return {
            'company': {'name': company.name, 'currency_id': company.currency_id.id},
            'user': {'id': self.env.user.id, 'name': self.env.user.name,
                     'is_manager': self.env.user.has_group('restaurant_management.group_resto_manager')},
            'categories': [{'id': c.id, 'name': c.name, 'icon': c.icon or 'fa-cutlery', 'color': c.color}
                           for c in categories],
            'products': self._pos_product_data(self._resto_menu_products()),
            'extras': [{'id': e.id, 'name': e.name, 'price': e.price} for e in extras],
            'service_charge_rate': company.resto_service_charge,
            'kds_warning': company.resto_kds_warning,
            'kds_late': company.resto_kds_late,
            **self.pos_floor_status(),
        }

    @api.model
    def pos_floor_status(self):
        self._check_pos_access()
        floors = self.env['resto.floor'].search([])
        tables = floors.table_ids
        now = fields.Datetime.now()
        floor_data = []
        for floor in floors:
            table_data = []
            for table in floor.table_ids:
                order = table.current_order_id
                table_data.append({
                    'id': table.id, 'name': table.name, 'seats': table.seats, 'shape': table.shape,
                    'x': table.position_x, 'y': table.position_y, 'width': table.width, 'height': table.height,
                    'state': table.state, 'call_state': table.call_state,
                    'order_id': order.id or False,
                    'order_total': order.amount_total if order else 0.0,
                    'guests': order.guests if order else 0,
                    'kitchen_state': order.kitchen_state if order else False,
                    'minutes': int((now - order.date_order).total_seconds() // 60) if order else 0,
                })
            floor_data.append({'id': floor.id, 'name': floor.name, 'background': floor.background_color,
                               'tables': table_data})
        open_orders = self.search([
            ('state', 'in', ('draft', 'confirmed', 'paid')), ('table_id', '=', False),
            ('order_type', 'in', ('takeaway', 'delivery')), ('kitchen_state', '!=', 'served'),
            ('date_order', '>=', now - timedelta(hours=24)),
        ], limit=60)
        open_orders = open_orders.filtered(lambda o: o.state != 'paid' or o.kitchen_state != 'none')
        return {
            'floors': floor_data,
            'open_orders': [order._pos_summary() for order in open_orders],
            'calls': len(tables.filtered(lambda t: t.call_state != 'none')),
        }

    def _pos_summary(self):
        self.ensure_one()
        return {
            'id': self.id, 'name': self.name, 'ticket_number': self.ticket_number,
            'order_type': self.order_type, 'state': self.state, 'kitchen_state': self.kitchen_state,
            'customer_name': self.customer_name or self.partner_id.name or '',
            'amount_total': self.amount_total, 'source': self.source,
        }

    def _pos_data(self):
        self.ensure_one()
        return {
            'id': self.id,
            'name': self.name,
            'ticket_number': self.ticket_number,
            'order_type': self.order_type,
            'source': self.source,
            'state': self.state,
            'kitchen_state': self.kitchen_state,
            'table_id': self.table_id.id or False,
            'table_name': self.table_id.name or '',
            'call_state': self.table_id.call_state if self.table_id else 'none',
            'guests': self.guests,
            'partner_id': self.partner_id.id or False,
            'customer_name': self.customer_name or self.partner_id.name or '',
            'customer_phone': self.customer_phone or '',
            'delivery_address': self.delivery_address or '',
            'note': self.note or '',
            'discount_rate': self.discount_rate,
            'service_charge_rate': self.service_charge_rate,
            'amount_untaxed': self.amount_untaxed,
            'amount_tax': self.amount_tax,
            'amount_service': self.amount_service,
            'amount_total': self.amount_total,
            'amount_paid': self.amount_paid,
            'amount_due': self.amount_due,
            'invoice_id': self.invoice_id.id or False,
            'lines': [{
                'id': line.id,
                'product_id': line.product_id.id,
                'name': line.product_id.display_name,
                'extras': ', '.join(line.extra_ids.mapped('name')),
                'note': line.note or '',
                'qty': line.qty,
                'price_unit': line.price_unit,
                'discount': line.discount,
                'price_total': line.price_total,
                'kitchen_state': line.kitchen_state,
            } for line in self.line_ids],
            'payments': [{'id': p.id, 'method': p.method, 'amount': p.amount} for p in self.payment_ids],
        }

    @api.model
    def pos_open_table(self, table_id):
        self._check_pos_access()
        table = self.env['resto.table'].browse(table_id).exists()
        if not table:
            raise UserError(self.env._('This table no longer exists.'))
        order = table._get_open_order()
        if not order:
            reservation = self.env['resto.reservation'].search([
                ('table_id', '=', table.id), ('state', '=', 'confirmed'),
                ('date_start', '<=', fields.Datetime.now() + timedelta(minutes=60)),
                ('date_end', '>=', fields.Datetime.now()),
            ], limit=1)
            if reservation:
                order = reservation._seat()
            else:
                order = self.create({'order_type': 'dine_in', 'table_id': table.id, 'source': 'pos',
                                     'guests': min(table.seats, 2)})
        return order._pos_data()

    @api.model
    def pos_new_order(self, order_type):
        self._check_pos_access()
        if order_type not in ('takeaway', 'delivery'):
            raise UserError(self.env._('Use a table for dine-in orders.'))
        return self.create({'order_type': order_type, 'source': 'pos'})._pos_data()

    def pos_get_order(self):
        self._check_pos_access()
        return self._pos_data()

    def _check_pos_editable(self):
        if self.state in ('paid', 'cancel'):
            raise UserError(self.env._('Order %s is closed and cannot be changed.', self.name))

    def pos_add_product(self, product_id, qty=1, extra_ids=None, note=''):
        self.ensure_one()
        self._check_pos_access()
        self._check_pos_editable()
        product = self.env['product.product'].browse(product_id).exists()
        if not product or not product.is_resto_item:
            raise UserError(self.env._('This product is not on the menu.'))
        if not product.resto_available:
            raise UserError(self.env._('%s is sold out.', product.display_name))
        self._add_product(product, qty, extra_ids or [], note or '')
        return self._pos_data()

    def _add_product(self, product, qty, extra_ids, note):
        extras = self.env['resto.extra'].browse(extra_ids).exists()
        allowed = product.product_tmpl_id.resto_extra_ids
        extras = extras & allowed if allowed else self.env['resto.extra']
        same = self.line_ids.filtered(
            lambda l: l.product_id == product and l.kitchen_state == 'draft'
            and l.extra_ids == extras and (l.note or '') == note)[:1]
        if same:
            same.qty += qty
            return same
        return self.env['resto.order.line'].create({
            'order_id': self.id, 'product_id': product.id, 'qty': qty,
            'extra_ids': [Command.set(extras.ids)], 'note': note,
        })

    def pos_set_line_qty(self, line_id, qty):
        self.ensure_one()
        self._check_pos_access()
        self._check_pos_editable()
        line = self.line_ids.filtered(lambda l: l.id == line_id)
        if not line:
            raise UserError(self.env._('This line no longer exists.'))
        if line.kitchen_state != 'draft':
            raise UserError(self.env._('This item was already sent to the kitchen: void it instead.'))
        if qty <= 0:
            line.unlink()
        else:
            line.qty = qty
        return self._pos_data()

    def pos_set_line_note(self, line_id, note):
        self.ensure_one()
        self._check_pos_access()
        self._check_pos_editable()
        line = self.line_ids.filtered(lambda l: l.id == line_id and l.kitchen_state == 'draft')
        line.note = note or False
        return self._pos_data()

    def pos_void_line(self, line_id):
        self.ensure_one()
        self._check_pos_access()
        self._check_pos_editable()
        line = self.line_ids.filtered(lambda l: l.id == line_id)
        if line.kitchen_state == 'draft':
            line.unlink()
        elif line.kitchen_state != 'cancel':
            if line.kitchen_state in ('ready', 'served') and \
                    not self.env.user.has_group('restaurant_management.group_resto_manager'):
                raise AccessError(self.env._('Only a manager can void an item that is already prepared.'))
            line.kitchen_state = 'cancel'
            self.message_post(body=self.env._('Item voided: %(qty)s x %(product)s',
                                              qty=line.qty, product=line.product_id.display_name))
        return self._pos_data()

    def pos_update_order(self, vals):
        self.ensure_one()
        self._check_pos_access()
        self._check_pos_editable()
        vals = {key: value for key, value in vals.items() if key in POS_EDITABLE_FIELDS}
        if 'discount_rate' in vals and vals['discount_rate'] and \
                not self.env.user.has_group('restaurant_management.group_resto_manager'):
            raise AccessError(self.env._('Only a manager can give discounts.'))
        if vals.get('order_type') and vals['order_type'] != 'dine_in':
            vals['table_id'] = False
        self.write(vals)
        return self._pos_data()

    def pos_send_to_kitchen(self):
        self.ensure_one()
        self._check_pos_access()
        if not self.line_ids.filtered(lambda l: l.kitchen_state == 'draft'):
            raise UserError(self.env._('There are no new items to send.'))
        self.action_send_to_kitchen()
        return self._pos_data()

    def pos_mark_served(self):
        self.ensure_one()
        self._check_pos_access()
        self.action_mark_served()
        return self._pos_data()

    def pos_pay(self, payments):
        self.ensure_one()
        self._check_pos_access()
        change = self._register_payments(payments)
        return {'order': self._pos_data(), 'change': change, 'paid': self.state == 'paid'}

    def pos_transfer(self, table_id):
        self.ensure_one()
        self._check_pos_access()
        self._check_pos_editable()
        table = self.env['resto.table'].browse(table_id).exists()
        if not table or table == self.table_id:
            raise UserError(self.env._('Choose another table.'))
        target = table._get_open_order()
        if target:
            self.line_ids.write({'order_id': target.id})
            target.guests += self.guests
            self.message_post(body=self.env._('Merged into %s.', target.name))
            self.state = 'cancel'
            return target._pos_data()
        self.write({'table_id': table.id, 'order_type': 'dine_in'})
        return self._pos_data()

    def pos_cancel(self):
        self.ensure_one()
        self._check_pos_access()
        self.action_cancel()
        return True

    @api.model
    def pos_clear_call(self, table_id):
        self._check_pos_access()
        self.env['resto.table'].browse(table_id).action_clear_call()
        return True

    @api.model
    def pos_search_partner(self, term):
        self._check_pos_access()
        partners = self.env['res.partner'].search_read(
            ['|', '|', ('name', 'ilike', term), ('phone', 'ilike', term), ('email', 'ilike', term)],
            ['name', 'phone'], limit=8)
        return partners

    # ------------------------------------------------------------------
    # Kitchen Display API
    # ------------------------------------------------------------------
    @api.model
    def kds_load(self, station_ids=None):
        if not self.env.user.has_group('restaurant_management.group_resto_kitchen'):
            raise AccessError(self.env._('You need the restaurant kitchen access to use the kitchen display.'))
        stations = self.env['resto.kitchen.station'].search([])
        domain = [('kitchen_state', 'in', ('waiting', 'preparing', 'ready')), ('order_id.state', '!=', 'cancel')]
        if station_ids:
            domain.append(('station_id', 'in', station_ids))
        lines = self.env['resto.order.line'].search(domain, order='sent_date, id')
        now = fields.Datetime.now()
        tickets = []
        for order, order_lines in lines.grouped('order_id').items():
            sent = min(order_lines.mapped('sent_date') or [now])
            tickets.append({
                'id': order.id,
                'name': order.name,
                'ticket_number': order.ticket_number,
                'order_type': order.order_type,
                'source': order.source,
                'table': order.table_id.name or '',
                'customer': order.customer_name or order.partner_id.name or '',
                'waiter': order.user_id.name or '',
                'guests': order.guests,
                'note': order.note or '',
                'sent_date': fields.Datetime.to_string(sent),
                'elapsed': int((now - sent).total_seconds()),
                'all_ready': all(l.kitchen_state == 'ready' for l in order_lines),
                'lines': [{
                    'id': line.id,
                    'name': line.product_id.display_name,
                    'qty': line.qty,
                    'extras': ', '.join(line.extra_ids.mapped('name')),
                    'note': line.note or '',
                    'state': line.kitchen_state,
                    'station': line.station_id.name or '',
                    'station_color': line.station_id.color or 0,
                } for line in order_lines],
            })
        counts = dict(self.env['resto.order.line']._read_group(
            [('kitchen_state', 'in', ('waiting', 'preparing'))], ['station_id'], ['__count']))
        return {
            'stations': [{'id': s.id, 'name': s.name, 'color': s.color, 'count': counts.get(s, 0)} for s in stations],
            'tickets': tickets,
            'server_time': fields.Datetime.to_string(now),
            'warning': self.env.company.resto_kds_warning * 60,
            'late': self.env.company.resto_kds_late * 60,
        }

    @api.model
    def kds_recall(self, station_ids=None):
        """Bring back the last served ticket."""
        domain = [('kitchen_state', '=', 'served'), ('served_date', '>=', fields.Datetime.now() - timedelta(hours=2))]
        if station_ids:
            domain.append(('station_id', 'in', station_ids))
        last = self.env['resto.order.line'].search(domain, order='served_date desc', limit=1)
        if not last:
            return False
        lines = last.order_id.line_ids.filtered(
            lambda l: l.kitchen_state == 'served' and l.served_date == last.served_date)
        lines.write({'kitchen_state': 'ready', 'served_date': False})
        return True

    # ------------------------------------------------------------------
    # Website helpers
    # ------------------------------------------------------------------
    def _website_status(self):
        self.ensure_one()
        steps = ['received', 'preparing', 'ready', 'served']
        if self.state == 'cancel':
            step = 'cancel'
        elif self.kitchen_state == 'served':
            step = 'served'
        elif self.kitchen_state == 'ready':
            step = 'ready'
        elif self.kitchen_state == 'preparing':
            step = 'preparing'
        else:
            step = 'received'
        return {
            'step': step,
            'step_index': steps.index(step) if step in steps else -1,
            'state': self.state,
            'kitchen_state': self.kitchen_state,
            'amount_total': self.amount_total,
            'amount_display': self.currency_id.format(self.amount_total),
            'paid': self.state == 'paid',
        }

    # ------------------------------------------------------------------
    # Demo data
    # ------------------------------------------------------------------
    @api.model
    def _load_demo_orders(self):
        """Two weeks of history plus live tables, so the dashboard, POS and KDS show something."""
        import random
        rnd = random.Random(42)
        products = self._resto_menu_products()
        tables = self.env['resto.table'].search([])
        if not products or not tables:
            return
        now = fields.Datetime.now()
        methods = ['cash', 'card', 'card', 'online']
        for day in range(14, 0, -1):
            for _i in range(rnd.randint(6, 14)):
                moment = now - timedelta(days=day) + timedelta(hours=rnd.randint(-6, 4), minutes=rnd.randint(0, 59))
                order_type = rnd.choice(['dine_in', 'dine_in', 'dine_in', 'takeaway', 'delivery'])
                order = self.create({
                    'order_type': order_type, 'source': 'pos', 'guests': rnd.randint(1, 6),
                    'table_id': rnd.choice(tables).id if order_type == 'dine_in' else False,
                    'customer_name': False if order_type == 'dine_in' else rnd.choice(['Ali', 'Noura', 'Hassan', 'Reem']),
                })
                for product in rnd.sample(list(products), rnd.randint(2, 5)):
                    order._add_product(product, rnd.randint(1, 3), [], '')
                order.action_send_to_kitchen()
                order.action_mark_served()
                order._register_payments([{'method': rnd.choice(methods), 'amount': order.amount_total}])
                prep = timedelta(minutes=rnd.randint(6, 22))
                order.line_ids.write({'sent_date': moment, 'ready_date': moment + prep,
                                      'served_date': moment + prep + timedelta(minutes=3)})
                order.payment_ids.write({'date': moment + timedelta(minutes=50)})
                order.write({'date_order': moment, 'paid_date': moment + timedelta(minutes=50)})
        # Live service
        live = [('T1', 'waiting'), ('T3', 'preparing'), ('T6', 'ready'), ('P2', 'draft')]
        for name, state in live:
            table = tables.filtered(lambda t: t.name == name)[:1]
            if not table:
                continue
            order = self.create({'order_type': 'dine_in', 'table_id': table.id, 'source': 'pos', 'guests': 3,
                                 'date_order': now - timedelta(minutes=rnd.randint(8, 35))})
            for product in rnd.sample(list(products), 3):
                order._add_product(product, rnd.randint(1, 2), [], '')
            if state != 'draft':
                order.action_send_to_kitchen()
                order.line_ids.write({'kitchen_state': state, 'sent_date': now - timedelta(minutes=rnd.randint(3, 25))})
        takeaway = self.create({'order_type': 'takeaway', 'source': 'website', 'customer_name': 'Maha',
                                'customer_phone': '+966500000009', 'user_id': False})
        for product in rnd.sample(list(products), 2):
            takeaway._add_product(product, 1, [], '')
        takeaway.action_send_to_kitchen()
        tables.filtered(lambda t: t.name == 'T6')[:1].write({'call_state': 'bill', 'call_date': now})

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @api.model
    def get_resto_dashboard(self):
        if not self.env.user.has_group('restaurant_management.group_resto_user'):
            raise AccessError(self.env._('Restaurant access required.'))
        company = self.env.company
        currency = company.currency_id
        start, end = self._today_bounds()
        paid_domain = [('state', '=', 'paid'), ('company_id', '=', company.id)]
        today_orders = self.search(paid_domain + [('paid_date', '>=', start), ('paid_date', '<', end)])
        sales_today = sum(today_orders.mapped('amount_total'))
        y_start, y_end = start - timedelta(days=1), start
        sales_yesterday = sum(self.search(
            paid_domain + [('paid_date', '>=', y_start), ('paid_date', '<', y_end)]).mapped('amount_total'))
        tables = self.env['resto.table'].search([('company_id', '=', company.id)])
        occupied = len(tables.filtered(lambda t: t.state == 'occupied'))
        Line = self.env['resto.order.line']
        queue = Line.search_count([('kitchen_state', 'in', ('waiting', 'preparing'))])
        ready_lines = Line.search([('ready_date', '>=', start), ('sent_date', '!=', False)])
        prep_minutes = [(l.ready_date - l.sent_date).total_seconds() / 60 for l in ready_lines if l.ready_date >= l.sent_date]
        reservations = self.env['resto.reservation'].search([
            ('date_start', '>=', start), ('date_start', '<', end), ('state', 'not in', ('cancel',)),
        ])
        upcoming = self.env['resto.reservation'].search([
            ('date_start', '>=', fields.Datetime.now() - timedelta(minutes=30)),
            ('state', 'in', ('draft', 'confirmed')),
        ], order='date_start', limit=6)

        # Last 14 days
        days = []
        today = fields.Date.context_today(self)
        for offset in range(13, -1, -1):
            day = today - timedelta(days=offset)
            d_start, d_end = self._today_bounds(day)
            amount = sum(self.search(paid_domain + [('paid_date', '>=', d_start), ('paid_date', '<', d_end)])
                         .mapped('amount_total'))
            days.append({'label': day.strftime('%d/%m'), 'amount': currency.round(amount)})

        # Hours of today (user tz)
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        hours = defaultdict(float)
        for order in today_orders:
            local = pytz.UTC.localize(order.paid_date).astimezone(tz)
            hours[local.hour] += order.amount_total
        first_hour = min([8] + list(hours))
        hourly = [{'label': '%02d' % h, 'amount': currency.round(hours.get(h, 0.0))} for h in range(first_hour, 24)]

        # Last 30 days breakdowns
        month_domain = paid_domain + [('paid_date', '>=', start - timedelta(days=29))]
        month_orders = self.search(month_domain)
        top = Line._read_group(
            [('order_id', 'in', month_orders.ids), ('kitchen_state', '!=', 'cancel')],
            ['product_id'], ['qty:sum', 'price_total:sum'], order='qty:sum desc', limit=8)
        by_type = defaultdict(float)
        for order in month_orders:
            by_type[order.order_type] += order.amount_total
        type_labels = dict(ORDER_TYPES)
        by_method = self.env['resto.order.payment']._read_group(
            [('order_id', 'in', month_orders.ids)], ['method'], ['amount:sum'])
        method_labels = dict(PAYMENT_METHODS)

        return {
            'currency_id': currency.id,
            'kpis': {
                'sales_today': sales_today,
                'sales_yesterday': sales_yesterday,
                'orders_today': len(today_orders),
                'avg_ticket': sales_today / len(today_orders) if today_orders else 0.0,
                'guests_today': sum(today_orders.filtered(lambda o: o.order_type == 'dine_in').mapped('guests')),
                'open_orders': self.search_count([('state', 'in', ('draft', 'confirmed'))]),
                'tables_total': len(tables),
                'tables_occupied': occupied,
                'kitchen_queue': queue,
                'avg_prep': round(sum(prep_minutes) / len(prep_minutes), 1) if prep_minutes else 0,
                'reservations_today': len(reservations),
                'covers_today': sum(reservations.mapped('guests')),
                'calls': len(tables.filtered(lambda t: t.call_state != 'none')),
            },
            'days': days,
            'hourly': hourly,
            'top_products': [{'name': p.display_name, 'qty': qty, 'amount': amount} for p, qty, amount in top],
            'by_type': [{'key': k, 'label': type_labels[k], 'amount': by_type.get(k, 0.0)} for k in type_labels],
            'by_method': [{'label': method_labels.get(m, m), 'amount': a} for m, a in by_method],
            'upcoming': [{
                'id': r.id, 'name': r.customer_name, 'guests': r.guests,
                'time': fields.Datetime.context_timestamp(self, r.date_start).strftime('%d/%m %H:%M'),
                'table': r.table_id.name or '', 'state': r.state,
            } for r in upcoming],
        }


class RestoOrderLine(models.Model):
    _name = 'resto.order.line'
    _description = 'Restaurant Order Line'
    _order = 'order_id, sequence, id'

    order_id = fields.Many2one('resto.order', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    currency_id = fields.Many2one(related='order_id.currency_id', store=True)
    product_id = fields.Many2one('product.product', string='Dish', required=True,
                                 domain=[('is_resto_item', '=', True)])
    station_id = fields.Many2one('resto.kitchen.station', compute='_compute_station_id', store=True,
                                 readonly=False, index=True)
    extra_ids = fields.Many2many('resto.extra', string='Extras')
    note = fields.Char()
    qty = fields.Float(string='Quantity', default=1.0, required=True, digits='Product Unit')
    price_unit = fields.Monetary(string='Unit Price', compute='_compute_price_unit', store=True, readonly=False)
    discount = fields.Float(string='Discount (%)')
    tax_ids = fields.Many2many('account.tax', string='Taxes', compute='_compute_tax_ids', store=True,
                               readonly=False, domain=[('type_tax_use', '=', 'sale')])
    price_subtotal = fields.Monetary(compute='_compute_amount', store=True, string='Subtotal')
    price_total = fields.Monetary(compute='_compute_amount', store=True, string='Total')
    kitchen_state = fields.Selection(KITCHEN_STATES, default='draft', required=True, index=True,
                                     string='Kitchen Status')
    sent_date = fields.Datetime(readonly=True)
    ready_date = fields.Datetime(readonly=True)
    served_date = fields.Datetime(readonly=True)

    _qty_positive = models.Constraint('CHECK(qty > 0)', 'The quantity must be positive.')

    @api.depends('product_id')
    def _compute_station_id(self):
        for line in self:
            line.station_id = line.product_id.resto_station_id

    @api.depends('product_id', 'extra_ids')
    def _compute_price_unit(self):
        for line in self:
            line.price_unit = line.product_id.lst_price + sum(line.extra_ids.mapped('price'))

    @api.depends('product_id', 'company_id')
    def _compute_tax_ids(self):
        for line in self:
            company = line.company_id or self.env.company
            line.tax_ids = line.product_id.taxes_id.filtered(lambda t: t.company_id in company.parent_ids)

    def _get_effective_discount(self):
        self.ensure_one()
        order_discount = self.order_id.discount_rate or 0.0
        return 100.0 - (100.0 - self.discount) * (100.0 - order_discount) / 100.0

    @api.depends('qty', 'price_unit', 'discount', 'tax_ids', 'order_id.discount_rate', 'order_id.partner_id')
    def _compute_amount(self):
        for line in self:
            price = line.price_unit * (1 - line._get_effective_discount() / 100.0)
            currency = line.currency_id or self.env.company.currency_id
            if line.tax_ids:
                taxes = line.tax_ids.compute_all(price, currency, line.qty, product=line.product_id,
                                                 partner=line.order_id.partner_id)
                line.price_subtotal = taxes['total_excluded']
                line.price_total = taxes['total_included']
            else:
                line.price_subtotal = line.price_total = currency.round(price * line.qty)

    def _get_full_name(self):
        self.ensure_one()
        name = self.product_id.display_name
        if self.extra_ids:
            name += ' (+ %s)' % ', '.join(self.extra_ids.mapped('name'))
        if self.note:
            name += ' - %s' % self.note
        return name

    def write(self, vals):
        if 'kitchen_state' in vals:
            now = fields.Datetime.now()
            if vals['kitchen_state'] == 'ready':
                vals.setdefault('ready_date', now)
            elif vals['kitchen_state'] == 'served':
                vals.setdefault('served_date', now)
                for line in self.filtered(lambda l: not l.ready_date):
                    super(RestoOrderLine, line).write({'ready_date': now})
            elif vals['kitchen_state'] in ('waiting', 'preparing'):
                vals.setdefault('ready_date', False)
        return super().write(vals)

    def kds_set_state(self, state):
        if not self.env.user.has_group('restaurant_management.group_resto_kitchen'):
            raise AccessError(self.env._('Kitchen access required.'))
        if state not in ('waiting', 'preparing', 'ready', 'served'):
            raise UserError(self.env._('Invalid kitchen status.'))
        self.filtered(lambda l: l.kitchen_state not in ('draft', 'cancel')).write({'kitchen_state': state})
        return True


class RestoOrderPayment(models.Model):
    _name = 'resto.order.payment'
    _description = 'Restaurant Order Payment'
    _order = 'id'

    order_id = fields.Many2one('resto.order', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    currency_id = fields.Many2one(related='order_id.currency_id', store=True)
    method = fields.Selection(PAYMENT_METHODS, required=True, default='cash')
    amount = fields.Monetary(required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    user_id = fields.Many2one('res.users', default=lambda self: self.env.user, string='Cashier')

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'A payment must be positive.')
