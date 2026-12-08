import json
from datetime import datetime, timedelta

import pytz
from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request

MAX_LINES = 40
MAX_QTY = 30


class RestaurantWebsite(http.Controller):

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _company(self):
        return request.website.company_id or request.env.company

    def _tz(self):
        company = self._company().sudo()
        return pytz.timezone(company.partner_id.tz or request.env.user.tz or 'UTC')

    def _menu_values(self, mode, table=None):
        company = self._company()
        Category = request.env['resto.menu.category'].sudo()
        categories = Category.search([('website_published', '=', True)])
        products = request.env['resto.order'].sudo().with_company(company)._resto_menu_products().filtered(
            lambda p: not p.resto_category_id or p.resto_category_id.website_published)
        by_category = []
        for category in categories:
            items = products.filtered(lambda p: p.resto_category_id == category)
            if items:
                by_category.append((category, items))
        others = products.filtered(lambda p: not p.resto_category_id)
        extras = request.env['resto.extra'].sudo().search([])
        currency = company.currency_id
        return {
            'resto_mode': mode,
            'resto_table': table,
            'resto_company': company,
            'resto_currency': currency,
            'resto_sections': by_category,
            'resto_others': others,
            'resto_specials': products.filtered('resto_chef_special')[:4],
            'resto_extras_json': json.dumps({e.id: {'name': e.name, 'price': e.price} for e in extras}),
            'resto_currency_json': json.dumps({
                'symbol': currency.symbol, 'position': currency.position,
                'digits': currency.decimal_places,
            }),
            'resto_extras_by_product': {p.id: p.resto_extra_ids.ids for p in products},
            'json': json,
        }

    def _get_table(self, token):
        if not token:
            raise NotFound()
        table = request.env['resto.table'].sudo().search([('access_token', '=', token)], limit=1)
        if not table:
            raise NotFound()
        return table

    def _get_order(self, token):
        if not token:
            raise NotFound()
        order = request.env['resto.order'].sudo().search([('access_token', '=', token)], limit=1)
        if not order:
            raise NotFound()
        return order

    # ------------------------------------------------------------------
    # Menu pages
    # ------------------------------------------------------------------
    @http.route('/restaurant', type='http', auth='public', website=True, sitemap=True)
    def restaurant_menu(self, **kwargs):
        company = self._company()
        mode = 'online' if company.resto_online_ordering else 'view'
        return request.render('restaurant_management.menu_page', self._menu_values(mode))

    @http.route('/restaurant/table/<string:token>', type='http', auth='public', website=True, sitemap=False)
    def restaurant_table(self, token, **kwargs):
        table = self._get_table(token)
        mode = 'table' if table.company_id.resto_qr_ordering else 'view'
        return request.render('restaurant_management.menu_page', self._menu_values(mode, table))

    @http.route('/restaurant/image/<int:product_id>', type='http', auth='public', website=True, sitemap=False)
    def restaurant_image(self, product_id, size=512, **kwargs):
        product = request.env['product.product'].sudo().browse(product_id).exists()
        if not product or not product.is_resto_item:
            raise NotFound()
        field = 'image_1024' if int(size) > 512 else 'image_512' if int(size) > 256 else 'image_256'
        stream = request.env['ir.binary']._get_image_stream_from(product, field)
        return stream.get_response(max_age=86400)

    # ------------------------------------------------------------------
    # Ordering (QR table and online takeaway)
    # ------------------------------------------------------------------
    @http.route('/restaurant/cart/submit', type='jsonrpc', auth='public', website=True)
    def cart_submit(self, mode, lines, token=None, customer_name=None, phone=None, note=None, **kwargs):
        company = self._company()
        if mode == 'table':
            table = self._get_table(token)
            company = table.company_id
            if not company.resto_qr_ordering:
                return {'error': request.env._('Ordering from the table is disabled.')}
        elif mode == 'online':
            table = None
            if not company.resto_online_ordering:
                return {'error': request.env._('Online ordering is disabled.')}
            if not (customer_name or '').strip() or not (phone or '').strip():
                return {'error': request.env._('Please enter your name and phone number.')}
        else:
            return {'error': request.env._('Unknown ordering mode.')}
        if not isinstance(lines, list) or not lines or len(lines) > MAX_LINES:
            return {'error': request.env._('Your cart is empty.')}

        Product = request.env['product.product'].sudo()
        clean = []
        for line in lines:
            try:
                product = Product.browse(int(line.get('product_id'))).exists()
                qty = int(line.get('qty') or 0)
            except (TypeError, ValueError):
                return {'error': request.env._('Invalid cart.')}
            if not product or not product.is_resto_item or not product.sale_ok:
                return {'error': request.env._('A dish in your cart is no longer on the menu.')}
            if not product.resto_available:
                return {'error': request.env._('%s is sold out, please remove it.', product.display_name)}
            if qty < 1 or qty > MAX_QTY:
                return {'error': request.env._('Invalid quantity.')}
            extra_ids = [int(e) for e in (line.get('extra_ids') or []) if str(e).isdigit()]
            clean.append((product, qty, extra_ids, (line.get('note') or '')[:120]))

        Order = request.env['resto.order'].sudo().with_company(company)
        if table:
            order = table._get_open_order()
            if not order:
                order = Order.create({
                    'order_type': 'dine_in', 'table_id': table.id, 'source': 'qr', 'company_id': company.id,
                    'user_id': False, 'guests': 1,
                })
            elif order.state in ('paid', 'cancel'):
                return {'error': request.env._('This table is closed. Please ask a waiter.')}
        else:
            order = Order.create({
                'order_type': 'takeaway', 'source': 'website', 'company_id': company.id, 'user_id': False,
                'customer_name': customer_name.strip()[:80], 'customer_phone': phone.strip()[:30],
            })
        if note:
            order.note = ('%s\n%s' % (order.note or '', note[:200])).strip()
        if not request.env.user._is_public() and not order.partner_id:
            order.partner_id = request.env.user.partner_id
        for product, qty, extra_ids, line_note in clean:
            order._add_product(product, qty, extra_ids, line_note)
        if company.resto_qr_auto_send or mode == 'online':
            order.action_send_to_kitchen()
        order.message_post(body=request.env._('Order placed from the %s.',
                                              request.env._('table QR code') if table else request.env._('website')))
        return {'url': order.get_tracking_url(), 'name': order.name}

    @http.route('/restaurant/table/<string:token>/call', type='jsonrpc', auth='public', website=True)
    def table_call(self, token, kind='waiter', **kwargs):
        table = self._get_table(token)
        if kind not in ('waiter', 'bill'):
            kind = 'waiter'
        table.write({'call_state': kind, 'call_date': fields.Datetime.now()})
        return {'ok': True}

    # ------------------------------------------------------------------
    # Order tracking
    # ------------------------------------------------------------------
    @http.route('/restaurant/order/<string:token>', type='http', auth='public', website=True, sitemap=False)
    def order_tracking(self, token, **kwargs):
        order = self._get_order(token)
        return request.render('restaurant_management.order_tracking_page', {
            'order': order,
            'status': order._website_status(),
            'table_token': order.table_id.access_token if order.table_id else False,
        })

    @http.route('/restaurant/order/<string:token>/status', type='jsonrpc', auth='public', website=True)
    def order_status(self, token, **kwargs):
        return self._get_order(token)._website_status()

    # ------------------------------------------------------------------
    # Reservations
    # ------------------------------------------------------------------
    def _time_slots(self):
        slots = []
        for hour in range(12, 24):
            for minute in (0, 30):
                slots.append('%02d:%02d' % (hour, minute))
        return slots

    @http.route('/restaurant/reserve', type='http', auth='public', website=True, sitemap=True)
    def reservation_form(self, **kwargs):
        user = request.env.user
        partner = user.partner_id if not user._is_public() else request.env['res.partner']
        today = datetime.now(self._tz()).date()
        return request.render('restaurant_management.reservation_page', {
            'slots': self._time_slots(),
            'resto_company': self._company().sudo(),
            'min_date': today.isoformat(),
            'max_date': (today + timedelta(days=90)).isoformat(),
            'values': {
                'date': kwargs.get('date') or today.isoformat(),
                'time': kwargs.get('time') or '19:00',
                'guests': kwargs.get('guests') or '2',
                'name': kwargs.get('name') or partner.name or '',
                'phone': kwargs.get('phone') or partner.phone or '',
                'email': kwargs.get('email') or partner.email or '',
                'occasion': kwargs.get('occasion') or 'none',
                'note': kwargs.get('note') or '',
            },
            'error': kwargs.get('error_message'),
        })

    @http.route('/restaurant/reserve/submit', type='http', auth='public', website=True, methods=['POST'], sitemap=False)
    def reservation_submit(self, **post):
        def fail(message):
            return self.reservation_form(error_message=message, **post)

        name = (post.get('name') or '').strip()
        phone = (post.get('phone') or '').strip()
        email = (post.get('email') or '').strip()
        if not name or not phone:
            return fail(request.env._('Please enter your name and phone number.'))
        try:
            local = datetime.strptime('%s %s' % (post.get('date'), post.get('time')), '%Y-%m-%d %H:%M')
            guests = int(post.get('guests') or 0)
        except (TypeError, ValueError):
            return fail(request.env._('Please choose a valid date and time.'))
        if guests < 1 or guests > 30:
            return fail(request.env._('Please choose the number of guests.'))
        start = self._tz().localize(local).astimezone(pytz.UTC).replace(tzinfo=None)
        if start < fields.Datetime.now() + timedelta(minutes=15):
            return fail(request.env._('Please choose a time in the future.'))
        if start > fields.Datetime.now() + timedelta(days=91):
            return fail(request.env._('Reservations open 90 days in advance.'))
        occasion = post.get('occasion') if post.get('occasion') in (
            'none', 'birthday', 'anniversary', 'business', 'family', 'other') else 'none'

        company = self._company()
        user = request.env.user
        Reservation = request.env['resto.reservation'].sudo().with_company(company)
        reservation = Reservation.create({
            'customer_name': name[:80], 'phone': phone[:30], 'email': email[:120] or False,
            'partner_id': user.partner_id.id if not user._is_public() else False,
            'date_start': start, 'guests': guests, 'occasion': occasion,
            'note': (post.get('note') or '')[:500], 'source': 'website', 'company_id': company.id,
        })
        if company.resto_auto_confirm_reservation and reservation._find_free_tables():
            try:
                reservation.action_confirm()
            except (UserError, ValidationError):
                reservation.state = 'draft'
        return request.render('restaurant_management.reservation_thanks_page', {'reservation': reservation})
