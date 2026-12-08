from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    resto_service_charge = fields.Float(string='Service Charge (%)', default=0.0)
    resto_reservation_duration = fields.Float(string='Default Reservation Duration (hours)', default=2.0)
    resto_auto_confirm_reservation = fields.Boolean(string='Auto-confirm Website Reservations', default=True)
    resto_qr_ordering = fields.Boolean(string='QR Table Ordering', default=True)
    resto_qr_auto_send = fields.Boolean(string='Send QR Orders to Kitchen Directly', default=True)
    resto_online_ordering = fields.Boolean(string='Online Takeaway Orders', default=True)
    resto_no_show_delay = fields.Integer(string='No-show After (minutes)', default=30)
    resto_kds_warning = fields.Integer(string='KDS Warning After (minutes)', default=10)
    resto_kds_late = fields.Integer(string='KDS Late After (minutes)', default=20)
    resto_cash_journal_id = fields.Many2one(
        'account.journal', string='Cash Journal', domain="[('type', '=', 'cash'), ('company_id', '=', id)]")
    resto_bank_journal_id = fields.Many2one(
        'account.journal', string='Card / Online Journal', domain="[('type', '=', 'bank'), ('company_id', '=', id)]")
    resto_auto_invoice = fields.Boolean(string='Invoice Paid Orders Automatically')
