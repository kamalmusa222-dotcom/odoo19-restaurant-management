from odoo import api, fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    is_resto_item = fields.Boolean(string='Restaurant Menu Item', index=True)
    resto_category_id = fields.Many2one('resto.menu.category', string='Menu Category', index=True)
    resto_station_id = fields.Many2one(
        'resto.kitchen.station', string='Kitchen Station', compute='_compute_resto_station_id',
        store=True, readonly=False, help='Defaults to the station of the menu category.')
    resto_available = fields.Boolean(string='Available', default=True,
                                     help='Untick when the dish is sold out for today.')
    resto_description = fields.Text(string='Menu Description', translate=True)
    resto_prep_time = fields.Integer(string='Preparation Time (min)', default=10)
    resto_calories = fields.Integer(string='Calories (kcal)')
    resto_spicy_level = fields.Selection([
        ('0', 'Not spicy'), ('1', 'Mild'), ('2', 'Medium'), ('3', 'Hot'),
    ], string='Spicy Level', default='0')
    resto_vegetarian = fields.Boolean(string='Vegetarian')
    resto_vegan = fields.Boolean(string='Vegan')
    resto_gluten_free = fields.Boolean(string='Gluten Free')
    resto_chef_special = fields.Boolean(string="Chef's Special")
    resto_is_new = fields.Boolean(string='New')
    resto_allergen_ids = fields.Many2many('resto.allergen', string='Allergens')
    resto_extra_ids = fields.Many2many('resto.extra', string='Available Extras')
    resto_sequence = fields.Integer(string='Menu Sequence', default=10)

    @api.depends('resto_category_id.station_id')
    def _compute_resto_station_id(self):
        for product in self:
            if product.resto_category_id.station_id or not product.resto_station_id:
                product.resto_station_id = product.resto_category_id.station_id

    @api.onchange('is_resto_item')
    def _onchange_is_resto_item(self):
        if self.is_resto_item:
            self.sale_ok = True

    def action_toggle_resto_available(self):
        for product in self:
            product.resto_available = not product.resto_available
