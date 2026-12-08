import uuid
from urllib.parse import quote
from datetime import timedelta

from odoo import api, fields, models


class RestoFloor(models.Model):
    _name = 'resto.floor'
    _description = 'Restaurant Floor'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    background_color = fields.Char(default='#f4f1ea')
    table_ids = fields.One2many('resto.table', 'floor_id', string='Tables')
    table_count = fields.Integer(compute='_compute_table_count')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)

    @api.depends('table_ids')
    def _compute_table_count(self):
        for floor in self:
            floor.table_count = len(floor.table_ids)


class RestoTable(models.Model):
    _name = 'resto.table'
    _description = 'Restaurant Table'
    _order = 'floor_id, sequence, name'

    name = fields.Char(string='Table', required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    floor_id = fields.Many2one('resto.floor', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='floor_id.company_id', store=True)
    seats = fields.Integer(default=4, required=True)
    shape = fields.Selection([('square', 'Square'), ('round', 'Round')], default='square', required=True)
    position_x = fields.Integer(string='Left (px)', default=40)
    position_y = fields.Integer(string='Top (px)', default=40)
    width = fields.Integer(default=110)
    height = fields.Integer(default=110)
    access_token = fields.Char(copy=False, index=True, readonly=True,
                               default=lambda self: uuid.uuid4().hex)
    qr_url = fields.Char(string='QR Ordering URL', compute='_compute_qr_url')
    qr_code_src = fields.Char(compute='_compute_qr_url')
    call_state = fields.Selection([
        ('none', 'None'), ('waiter', 'Waiter Called'), ('bill', 'Bill Requested'),
    ], default='none', string='Customer Request')
    call_date = fields.Datetime()
    state = fields.Selection([
        ('free', 'Free'), ('occupied', 'Occupied'), ('reserved', 'Reserved'),
    ], compute='_compute_state')
    current_order_id = fields.Many2one('resto.order', compute='_compute_state')

    _seats_positive = models.Constraint('CHECK(seats > 0)', 'A table needs at least one seat.')
    _token_uniq = models.Constraint('UNIQUE(access_token)', 'The table QR token must be unique.')

    def _compute_qr_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        for table in self:
            table.qr_url = '%s/restaurant/table/%s' % (base_url, table.access_token)
            table.qr_code_src = '/report/barcode/?barcode_type=QR&value=%s&width=360&height=360' % quote(
                table.qr_url, safe='')

    def _compute_state(self):
        orders = self.env['resto.order'].search([
            ('table_id', 'in', self.ids), ('state', 'in', ('draft', 'confirmed')),
        ], order='id desc')
        order_by_table = {}
        for order in orders:
            order_by_table.setdefault(order.table_id.id, order)
        reserved = self._get_reserved_tables()
        for table in self:
            order = order_by_table.get(table.id, self.env['resto.order'])
            table.current_order_id = order
            if order:
                table.state = 'occupied'
            elif table in reserved:
                table.state = 'reserved'
            else:
                table.state = 'free'

    def _get_open_order(self):
        """Fresh lookup of the open order of one table (current_order_id is not stored)."""
        self.ensure_one()
        return self.env['resto.order'].search([
            ('table_id', '=', self.id), ('state', 'in', ('draft', 'confirmed')),
        ], order='id desc', limit=1)

    def _get_reserved_tables(self, window_minutes=60):
        now = fields.Datetime.now()
        reservations = self.env['resto.reservation'].search([
            ('table_id', 'in', self.ids), ('state', '=', 'confirmed'),
            ('date_start', '<=', now + timedelta(minutes=window_minutes)),
            ('date_end', '>=', now),
        ])
        return reservations.table_id

    def action_regenerate_token(self):
        for table in self:
            table.access_token = uuid.uuid4().hex

    def action_clear_call(self):
        self.write({'call_state': 'none', 'call_date': False})

    def action_print_qr(self):
        return self.env.ref('restaurant_management.action_report_resto_table_qr').report_action(self)
