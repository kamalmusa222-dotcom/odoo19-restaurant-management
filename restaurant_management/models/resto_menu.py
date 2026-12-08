from odoo import api, fields, models


class RestoKitchenStation(models.Model):
    _name = 'resto.kitchen.station'
    _description = 'Kitchen Station'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    active = fields.Boolean(default=True)
    category_ids = fields.One2many('resto.menu.category', 'station_id', string='Menu Categories')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)


class RestoMenuCategory(models.Model):
    _name = 'resto.menu.category'
    _description = 'Menu Category'
    _inherit = ['image.mixin']
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    description = fields.Char(translate=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    icon = fields.Char(default='fa-cutlery', help='Font Awesome icon class, e.g. fa-coffee')
    active = fields.Boolean(default=True)
    station_id = fields.Many2one('resto.kitchen.station', string='Kitchen Station',
                                 help='Kitchen station that prepares the dishes of this category.')
    product_ids = fields.One2many('product.template', 'resto_category_id', string='Dishes')
    product_count = fields.Integer(compute='_compute_product_count')
    website_published = fields.Boolean(string='Show on Website', default=True)

    @api.depends('product_ids')
    def _compute_product_count(self):
        counts = dict(self.env['product.template']._read_group(
            [('resto_category_id', 'in', self.ids)], ['resto_category_id'], ['__count']))
        for category in self:
            category.product_count = counts.get(category, 0)

    def action_view_products(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('restaurant_management.action_resto_menu_item')
        action['domain'] = [('resto_category_id', '=', self.id)]
        action['context'] = {'default_resto_category_id': self.id, 'default_is_resto_item': True}
        return action


class RestoAllergen(models.Model):
    _name = 'resto.allergen'
    _description = 'Allergen'
    _order = 'name'

    name = fields.Char(required=True, translate=True)
    icon = fields.Char(default='fa-exclamation-circle')

    _name_uniq = models.Constraint('UNIQUE(name)', 'This allergen already exists.')


class RestoExtra(models.Model):
    _name = 'resto.extra'
    _description = 'Extra / Add-on'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    price = fields.Monetary(currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id, required=True)
    active = fields.Boolean(default=True)

    @api.depends('name', 'price')
    def _compute_display_name(self):
        for extra in self:
            extra.display_name = '%s (+%s)' % (extra.name, extra.currency_id.format(extra.price)) \
                if extra.price else extra.name
