from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class RestoReservation(models.Model):
    _name = 'resto.reservation'
    _description = 'Table Reservation'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_start desc, id desc'

    name = fields.Char(string='Reference', default='/', copy=False, readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer', tracking=True)
    customer_name = fields.Char(required=True, tracking=True)
    phone = fields.Char(required=True)
    email = fields.Char()
    date_start = fields.Datetime(string='Date & Time', required=True, tracking=True, index=True)
    duration = fields.Float(default=lambda self: self.env.company.resto_reservation_duration or 2.0,
                            string='Duration (hours)')
    date_end = fields.Datetime(compute='_compute_date_end', store=True, index=True)
    guests = fields.Integer(required=True, default=2, tracking=True)
    table_id = fields.Many2one('resto.table', tracking=True, index=True)
    floor_id = fields.Many2one(related='table_id.floor_id', store=True)
    occasion = fields.Selection([
        ('none', 'None'), ('birthday', 'Birthday'), ('anniversary', 'Anniversary'),
        ('business', 'Business'), ('family', 'Family Gathering'), ('other', 'Other'),
    ], default='none')
    note = fields.Text(string='Special Requests')
    source = fields.Selection([('backend', 'Staff'), ('phone', 'Phone'), ('website', 'Website')],
                              default='backend', required=True)
    state = fields.Selection([
        ('draft', 'Request'),
        ('confirmed', 'Confirmed'),
        ('seated', 'Seated'),
        ('done', 'Completed'),
        ('no_show', 'No Show'),
        ('cancel', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False, index=True)
    order_ids = fields.One2many('resto.order', 'reservation_id', string='Orders')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)
    access_token = fields.Char(copy=False)
    color = fields.Integer(compute='_compute_color')

    _guests_positive = models.Constraint('CHECK(guests > 0)', 'A reservation needs at least one guest.')

    @api.depends('date_start', 'duration')
    def _compute_date_end(self):
        for reservation in self:
            reservation.date_end = reservation.date_start and \
                reservation.date_start + timedelta(hours=reservation.duration or 2.0)

    def _compute_color(self):
        colors = {'draft': 3, 'confirmed': 10, 'seated': 4, 'done': 0, 'no_show': 1, 'cancel': 1}
        for reservation in self:
            reservation.color = colors.get(reservation.state, 0)

    @api.depends('name', 'customer_name', 'guests')
    def _compute_display_name(self):
        for reservation in self:
            reservation.display_name = '%s - %s (%s)' % (
                reservation.name or '', reservation.customer_name or '', reservation.guests)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('resto.reservation') or '/'
            if vals.get('partner_id') and not vals.get('customer_name'):
                partner = self.env['res.partner'].browse(vals['partner_id'])
                vals.setdefault('customer_name', partner.name)
                vals.setdefault('phone', partner.phone)
                vals.setdefault('email', partner.email)
        return super().create(vals_list)

    @api.onchange('partner_id')
    def _onchange_partner_id(self):
        if self.partner_id:
            self.customer_name = self.partner_id.name
            self.phone = self.partner_id.phone or self.phone
            self.email = self.partner_id.email or self.email

    @api.constrains('table_id', 'date_start', 'date_end', 'state', 'guests')
    def _check_table_overlap(self):
        for reservation in self.filtered(lambda r: r.table_id and r.state in ('confirmed', 'seated')):
            overlap = self.search([
                ('id', '!=', reservation.id), ('table_id', '=', reservation.table_id.id),
                ('state', 'in', ('confirmed', 'seated')),
                ('date_start', '<', reservation.date_end), ('date_end', '>', reservation.date_start),
            ], limit=1)
            if overlap:
                raise ValidationError(self.env._(
                    'Table %(table)s is already booked by %(other)s at that time.',
                    table=reservation.table_id.name, other=overlap.display_name))

    def _find_free_tables(self):
        """Free tables that seat the party, smallest first."""
        self.ensure_one()
        busy = self.search([
            ('id', '!=', self.id), ('table_id', '!=', False), ('state', 'in', ('confirmed', 'seated')),
            ('date_start', '<', self.date_end), ('date_end', '>', self.date_start),
        ]).table_id
        tables = self.env['resto.table'].search([
            ('seats', '>=', self.guests), ('company_id', '=', self.company_id.id),
        ], order='seats, sequence, id')
        return tables - busy

    def action_assign_table(self):
        for reservation in self:
            tables = reservation._find_free_tables()
            if not tables:
                raise UserError(self.env._('No free table seats %(guests)s guests on %(date)s.',
                                           guests=reservation.guests, date=reservation.date_start))
            reservation.table_id = tables[0]
        return True

    def action_confirm(self):
        for reservation in self:
            if reservation.state not in ('draft', 'cancel', 'no_show'):
                continue
            if not reservation.table_id:
                tables = reservation._find_free_tables()
                if tables:
                    reservation.table_id = tables[0]
            reservation.state = 'confirmed'
            reservation._send_confirmation()
        return True

    def _send_confirmation(self):
        template = self.env.ref('restaurant_management.mail_template_reservation_confirmed', raise_if_not_found=False)
        for reservation in self.filtered('email'):
            if template:
                reservation.message_post_with_source(template, subtype_xmlid='mail.mt_comment')

    def _seat(self):
        self.ensure_one()
        if self.state not in ('draft', 'confirmed'):
            raise UserError(self.env._('Only booked reservations can be seated.'))
        if not self.table_id:
            self.action_assign_table()
        current = self.table_id._get_open_order()
        if current:
            raise UserError(self.env._('Table %s is still occupied.', self.table_id.name))
        order = self.env['resto.order'].create({
            'order_type': 'dine_in', 'table_id': self.table_id.id, 'guests': self.guests,
            'partner_id': self.partner_id.id, 'customer_name': self.customer_name,
            'customer_phone': self.phone, 'reservation_id': self.id, 'source': 'pos',
            'note': self.note,
        })
        self.state = 'seated'
        return order

    def action_seat(self):
        self.ensure_one()
        order = self._seat()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'resto.order',
            'res_id': order.id,
            'views': [(False, 'form')],
        }

    def action_done(self):
        self.filtered(lambda r: r.state == 'seated').write({'state': 'done'})
        return True

    def action_no_show(self):
        self.filtered(lambda r: r.state in ('draft', 'confirmed')).write({'state': 'no_show'})
        return True

    def action_cancel(self):
        if any(r.state in ('seated', 'done') for r in self):
            raise UserError(self.env._('Seated or completed reservations cannot be cancelled.'))
        self.write({'state': 'cancel'})
        return True

    def action_reset_draft(self):
        self.filtered(lambda r: r.state in ('cancel', 'no_show')).write({'state': 'draft'})
        return True

    def action_view_orders(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('restaurant_management.action_resto_order')
        action['domain'] = [('reservation_id', '=', self.id)]
        return action

    @api.model
    def _cron_mark_no_show(self):
        for company in self.env['res.company'].search([]):
            limit = fields.Datetime.now() - timedelta(minutes=company.resto_no_show_delay or 30)
            self.search([
                ('company_id', '=', company.id), ('state', '=', 'confirmed'), ('date_start', '<', limit),
            ]).write({'state': 'no_show'})
