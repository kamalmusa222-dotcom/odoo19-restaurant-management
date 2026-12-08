from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    resto_service_charge = fields.Float(related='company_id.resto_service_charge', readonly=False)
    resto_reservation_duration = fields.Float(related='company_id.resto_reservation_duration', readonly=False)
    resto_auto_confirm_reservation = fields.Boolean(
        related='company_id.resto_auto_confirm_reservation', readonly=False)
    resto_qr_ordering = fields.Boolean(related='company_id.resto_qr_ordering', readonly=False)
    resto_qr_auto_send = fields.Boolean(related='company_id.resto_qr_auto_send', readonly=False)
    resto_online_ordering = fields.Boolean(related='company_id.resto_online_ordering', readonly=False)
    resto_no_show_delay = fields.Integer(related='company_id.resto_no_show_delay', readonly=False)
    resto_kds_warning = fields.Integer(related='company_id.resto_kds_warning', readonly=False)
    resto_kds_late = fields.Integer(related='company_id.resto_kds_late', readonly=False)
    resto_cash_journal_id = fields.Many2one(related='company_id.resto_cash_journal_id', readonly=False)
    resto_bank_journal_id = fields.Many2one(related='company_id.resto_bank_journal_id', readonly=False)
    resto_auto_invoice = fields.Boolean(related='company_id.resto_auto_invoice', readonly=False)
