# Restaurant Management for Odoo 19

`restaurant_management` is a complete restaurant module for Odoo 19 (Community), with a full Arabic translation.

## Features

- **Touch POS**: floor plan with live table status (free / occupied / reserved) and customer-call alerts. Dine-in, takeaway and delivery orders, extras and kitchen notes per item, send to kitchen, split payments (cash / card / online) with change, table transfer and merge, printable bill and receipt.
- **Kitchen Display System (KDS)**: live tickets per kitchen station, timers that turn amber then red, per-item and per-ticket bump, sound alert on new tickets, recall, full-screen mode.
- **Menu**: dishes are products with a menu category, kitchen station, priced extras, allergens, dietary badges (vegetarian, vegan, gluten free, spicy level), calories, preparation time, chef's specials and a sold-out switch.
- **Reservations**: calendar, automatic choice of the smallest free table that fits, overlap checks, seating guests straight into an order, automatic no-show, confirmation email.
- **Website**: responsive online menu, table booking form, **QR ordering from the table** (with call-waiter and request-bill buttons), online takeaway orders, live order-tracking page.
- **Accounting**: customer invoices with taxes and service charge; payments registered in the cash or bank journal of each method.
- **Dashboard** (OWL): sales today vs yesterday, table occupancy, kitchen queue and average preparation time, 14-day and hourly charts, best sellers, upcoming reservations.
- **Reports**: 80 mm receipt, kitchen ticket, printable table QR cards.
- **Security**: Kitchen Staff, Waiter / Cashier, Manager (discounts, voids, cancellations, settings), plus multi-company rules.

Models use the `resto.*` prefix, so the module can live next to Odoo's own `pos_restaurant`.

## Installation

1. Copy `restaurant_management` into your addons path.
2. Update the apps list and install **Restaurant Management**.
   Dependencies: `mail`, `website`, `account`, `product`.
3. Set it up:
   - **Restaurant → Configuration → Floors & Tables**: create floors and tables, then print the QR cards.
   - **Restaurant → Menu**: create categories (each linked to a kitchen station) and dishes.
   - **Restaurant → Configuration → Settings**: service charge, payment journals, QR and online ordering.

## Tests

```
odoo -d <test_db> -i restaurant_management --test-tags=/restaurant_management --stop-after-init
```

## License

LGPL-3
