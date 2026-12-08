from odoo import api, fields, models

from ..models.resto_order import PAYMENT_METHODS


class RestoPaymentWizard(models.TransientModel):
    _name = 'resto.payment.wizard'
    _description = 'Restaurant Payment'

    order_id = fields.Many2one('resto.order', required=True, readonly=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    amount_due = fields.Monetary(related='order_id.amount_due')
    method = fields.Selection(PAYMENT_METHODS, required=True, default='cash')
    amount = fields.Monetary(string='Amount Received')
    change = fields.Monetary(compute='_compute_change')
    create_invoice = fields.Boolean(string='Create Invoice')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        order = self.env['resto.order'].browse(res.get('order_id'))
        if order:
            res.setdefault('amount', order.amount_due)
        return res

    @api.depends('amount', 'amount_due', 'method')
    def _compute_change(self):
        for wizard in self:
            wizard.change = max(wizard.amount - wizard.amount_due, 0.0) if wizard.method == 'cash' else 0.0

    def action_confirm(self):
        self.ensure_one()
        self.order_id._register_payments([{'method': self.method, 'amount': self.amount}])
        if self.create_invoice and self.order_id.state == 'paid' and not self.order_id.invoice_id:
            return self.order_id.action_create_invoice()
        return {'type': 'ir.actions.act_window_close'}
