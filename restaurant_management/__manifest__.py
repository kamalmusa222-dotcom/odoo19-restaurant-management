{
    'name': 'Restaurant Management',
    'summary': 'Modern restaurant suite: touch POS with floor plan, kitchen display, reservations, '
               'QR table ordering, online menu, payments and live dashboard',
    'description': """
Restaurant Management
=====================
* Menu: categories, dishes linked to products, extras/add-ons with prices, allergens,
  dietary badges (vegetarian, vegan, gluten free, spicy level), calories, preparation time,
  chef specials, sold-out switch
* Floors and tables with a visual floor plan (shape, size, position, seats), QR code per table
* Touch POS for waiters and cashiers: floor plan with live table status, dine-in, takeaway
  and delivery orders, extras and notes per item, send to kitchen, split payments
  (cash / card / online), change calculation, table transfer, printable bill and receipt
* Kitchen Display System (KDS): live tickets per kitchen station, timers with colour alerts,
  per-item and per-ticket bump, sound alert on new tickets, recall
* Reservations: calendar, automatic table assignment, overlap checks, seat guests into an order,
  no-show handling, confirmation email
* Website: responsive online menu, table reservation form, QR ordering from the table,
  online takeaway orders, call waiter / request bill, live order tracking page
* Accounting: customer invoices with taxes and service charge, payments registered per method
* Live dashboard, kitchen ticket, 80mm receipt and table QR cards, Arabic translation
    """,
    'version': '19.0.1.0.0',
    'category': 'Sales/Restaurant',
    'author': 'Kamal',
    'license': 'LGPL-3',
    'depends': ['mail', 'website', 'account', 'product'],
    'data': [
        'security/resto_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/resto_data.xml',
        'data/mail_template_data.xml',
        'data/ir_cron_data.xml',
        'data/website_data.xml',
        'views/resto_menu_views.xml',
        'views/resto_floor_views.xml',
        'views/resto_order_views.xml',
        'views/resto_reservation_views.xml',
        'views/res_config_settings_views.xml',
        'wizards/resto_payment_wizard_views.xml',
        'report/resto_reports.xml',
        'report/resto_receipt_templates.xml',
        'report/resto_table_qr_templates.xml',
        'views/resto_menus.xml',
        'views/website_templates.xml',
    ],
    'demo': [
        'demo/resto_demo.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'restaurant_management/static/src/scss/resto_backend.scss',
            'restaurant_management/static/src/pos/*',
            'restaurant_management/static/src/kds/*',
            'restaurant_management/static/src/dashboard/*',
        ],
        'web.assets_frontend': [
            'restaurant_management/static/src/website/*',
        ],
    },
    'installable': True,
    'application': True,
}
