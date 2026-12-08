import { Interaction } from "@web/public/interaction";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";

function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
}

/**
 * Online menu: search, category highlighting, cart, extras sheet,
 * QR table ordering, online takeaway ordering and waiter calls.
 */
export class RestoMenu extends Interaction {
    static selector = ".o_rs_site[data-mode]";

    setup() {
        const data = this.el.dataset;
        this.mode = data.mode;
        this.token = data.token || "";
        this.extras = JSON.parse(data.extras || "{}");
        this.currency = JSON.parse(data.currency || '{"symbol": "", "position": "after", "digits": 2}');
        this.storageKey = `resto_cart_${this.mode}_${this.token}`;
        this.cart = this.loadCart();
        this.pending = null;
    }

    start() {
        this.addListener(this.el, "click", this.onClick.bind(this));
        const search = this.el.querySelector("[data-resto-search]");
        if (search) {
            this.addListener(search, "input", this.onSearch.bind(this));
        }
        this.renderCart();
    }

    // ------------------------------------------------------------------
    // Utils
    // ------------------------------------------------------------------
    format(amount) {
        const value = (amount || 0).toFixed(this.currency.digits);
        return this.currency.position === "before"
            ? `${this.currency.symbol} ${value}`
            : `${value} ${this.currency.symbol}`;
    }

    loadCart() {
        try {
            return JSON.parse(window.localStorage.getItem(this.storageKey) || "[]");
        } catch {
            return [];
        }
    }

    saveCart() {
        window.localStorage.setItem(this.storageKey, JSON.stringify(this.cart));
    }

    toast(message, level = "success") {
        const el = this.el.querySelector(".o_rs_toast");
        if (!el) {
            return;
        }
        el.textContent = message;
        el.className = `o_rs_toast o_rs_toast_${level}`;
        clearTimeout(this.toastTimer);
        this.toastTimer = setTimeout(() => el.classList.add("d-none"), 2600);
    }

    sheet(name) {
        return this.el.querySelector(`[data-resto-sheet="${name}"]`);
    }

    openSheet(name) {
        this.sheet(name)?.classList.remove("d-none");
        document.body.classList.add("o_rs_noscroll");
    }

    closeSheets() {
        this.el.querySelectorAll("[data-resto-sheet]").forEach((el) => el.classList.add("d-none"));
        document.body.classList.remove("o_rs_noscroll");
    }

    lineKey(line) {
        return `${line.product_id}|${[...line.extra_ids].sort().join(",")}|${line.note || ""}`;
    }

    linePrice(line) {
        const extras = line.extra_ids.reduce((sum, id) => sum + (this.extras[id]?.price || 0), 0);
        return (line.price + extras) * line.qty;
    }

    // ------------------------------------------------------------------
    // Events
    // ------------------------------------------------------------------
    onSearch(ev) {
        const term = ev.target.value.trim().toLowerCase();
        let visible = 0;
        this.el.querySelectorAll(".o_rs_dish").forEach((dish) => {
            const match = !term || dish.dataset.search.includes(term);
            dish.classList.toggle("d-none", !match);
            visible += match ? 1 : 0;
        });
        this.el.querySelectorAll(".o_rs_section").forEach((section) => {
            section.classList.toggle("d-none", !section.querySelector(".o_rs_dish:not(.d-none)"));
        });
        this.el.querySelector(".o_rs_noresult")?.classList.toggle("d-none", visible > 0);
    }

    onClick(ev) {
        const target = ev.target.closest(
            "[data-resto-add],[data-resto-call],[data-resto-open-cart],[data-resto-close],[data-resto-qty]," +
                "[data-resto-confirm-extras],[data-resto-extra],[data-resto-line],[data-resto-submit]"
        );
        if (!target) {
            return;
        }
        const d = target.dataset;
        if (d.restoAdd) {
            this.onAdd(target.closest(".o_rs_dish"));
        } else if (d.restoCall) {
            this.callWaiter(d.restoCall, target);
        } else if (d.restoOpenCart) {
            this.renderCart();
            this.openSheet("cart");
        } else if (d.restoClose) {
            this.closeSheets();
        } else if (d.restoQty) {
            this.pending.qty = Math.max(1, Math.min(30, this.pending.qty + parseInt(d.restoQty)));
            this.renderExtras();
        } else if (d.restoExtra) {
            const id = parseInt(d.restoExtra);
            const index = this.pending.extra_ids.indexOf(id);
            if (index >= 0) {
                this.pending.extra_ids.splice(index, 1);
            } else {
                this.pending.extra_ids.push(id);
            }
            this.renderExtras();
        } else if (d.restoConfirmExtras) {
            this.pending.note = this.sheet("extras").querySelector(".o_rs_extras_note").value.trim();
            this.addToCart(this.pending);
            this.pending = null;
            this.closeSheets();
        } else if (d.restoLine) {
            this.changeLine(parseInt(d.restoLine), parseInt(d.delta));
        } else if (d.restoSubmit) {
            this.submit(target);
        }
    }

    onAdd(dish) {
        const extraIds = JSON.parse(dish.dataset.extras || "[]");
        const line = {
            product_id: parseInt(dish.dataset.productId),
            name: dish.dataset.name,
            price: parseFloat(dish.dataset.price),
            qty: 1,
            extra_ids: [],
            note: "",
        };
        if (extraIds.length) {
            this.pending = { ...line, available: extraIds.filter((id) => this.extras[id]) };
            this.sheet("extras").querySelector(".o_rs_extras_note").value = "";
            this.renderExtras();
            this.openSheet("extras");
            return;
        }
        this.addToCart(line);
    }

    addToCart(line) {
        const { available, ...clean } = line;
        const key = this.lineKey(clean);
        const existing = this.cart.find((l) => this.lineKey(l) === key);
        if (existing) {
            existing.qty = Math.min(30, existing.qty + clean.qty);
        } else {
            this.cart.push(clean);
        }
        this.saveCart();
        this.renderCart();
        this.toast(_t("%s added", clean.name));
    }

    changeLine(index, delta) {
        const line = this.cart[index];
        if (!line) {
            return;
        }
        line.qty += delta;
        if (line.qty <= 0) {
            this.cart.splice(index, 1);
        }
        line.qty = Math.min(line.qty, 30);
        this.saveCart();
        this.renderCart();
        if (!this.cart.length) {
            this.closeSheets();
        }
    }

    // ------------------------------------------------------------------
    // Rendering
    // ------------------------------------------------------------------
    renderExtras() {
        const sheet = this.sheet("extras");
        const p = this.pending;
        sheet.querySelector(".o_rs_extras_title").textContent = p.name;
        sheet.querySelector(".o_rs_extras_list").innerHTML = p.available
            .map((id) => {
                const extra = this.extras[id];
                const active = p.extra_ids.includes(id) ? "active" : "";
                const price = extra.price ? `<small>+${escapeHtml(this.format(extra.price))}</small>` : "";
                return `<button type="button" class="o_rs_extra ${active}" data-resto-extra="${id}">
                    <i class="fa ${active ? "fa-check-square" : "fa-square-o"}"></i> ${escapeHtml(extra.name)} ${price}</button>`;
            })
            .join("");
        sheet.querySelector(".o_rs_qty_value").textContent = p.qty;
        sheet.querySelector(".o_rs_extras_total").textContent = this.format(this.linePrice(p));
    }

    renderCart() {
        const bar = this.el.querySelector(".o_rs_cartbar");
        if (!bar) {
            return;
        }
        const count = this.cart.reduce((sum, l) => sum + l.qty, 0);
        const total = this.cart.reduce((sum, l) => sum + this.linePrice(l), 0);
        bar.classList.toggle("d-none", !count);
        bar.querySelector(".o_rs_cartbar_count").textContent = count;
        bar.querySelector(".o_rs_cartbar_total").textContent = this.format(total);
        const sheet = this.sheet("cart");
        sheet.querySelector(".o_rs_cart_total_value").textContent = this.format(total);
        sheet.querySelector(".o_rs_cart_lines").innerHTML = this.cart
            .map((line, index) => {
                const extras = line.extra_ids
                    .map((id) => this.extras[id]?.name)
                    .filter(Boolean)
                    .join(", ");
                return `<div class="o_rs_cart_line">
                    <div class="o_rs_qty o_rs_qty_sm">
                        <button type="button" data-resto-line="${index}" data-delta="-1"><i class="fa fa-minus"></i></button>
                        <span>${line.qty}</span>
                        <button type="button" data-resto-line="${index}" data-delta="1"><i class="fa fa-plus"></i></button>
                    </div>
                    <div class="flex-grow-1">
                        <div class="fw-bold">${escapeHtml(line.name)}</div>
                        ${extras ? `<small class="d-block text-muted">+ ${escapeHtml(extras)}</small>` : ""}
                        ${line.note ? `<small class="d-block text-muted">${escapeHtml(line.note)}</small>` : ""}
                    </div>
                    <strong>${escapeHtml(this.format(this.linePrice(line)))}</strong>
                </div>`;
            })
            .join("");
    }

    // ------------------------------------------------------------------
    // Server
    // ------------------------------------------------------------------
    async callWaiter(kind, button) {
        button.disabled = true;
        try {
            await this.waitFor(rpc(`/restaurant/table/${this.token}/call`, { kind }));
            this.toast(kind === "bill" ? _t("The bill is on its way.") : _t("A waiter is coming."));
        } catch {
            this.toast(_t("Could not reach the restaurant. Please try again."), "danger");
        } finally {
            setTimeout(() => (button.disabled = false), 4000);
        }
    }

    async submit(button) {
        const sheet = this.sheet("cart");
        const error = sheet.querySelector(".o_rs_cart_error");
        error.classList.add("d-none");
        if (!this.cart.length) {
            return;
        }
        const params = {
            mode: this.mode,
            token: this.token,
            lines: this.cart.map((l) => ({
                product_id: l.product_id,
                qty: l.qty,
                extra_ids: l.extra_ids,
                note: l.note,
            })),
            note: sheet.querySelector("[name=order_note]")?.value || "",
        };
        if (this.mode === "online") {
            params.customer_name = sheet.querySelector("[name=customer_name]").value;
            params.phone = sheet.querySelector("[name=phone]").value;
        }
        button.disabled = true;
        try {
            const result = await this.waitFor(rpc("/restaurant/cart/submit", params));
            if (result.error) {
                error.textContent = result.error;
                error.classList.remove("d-none");
                return;
            }
            this.cart = [];
            this.saveCart();
            window.location.href = result.url;
        } catch {
            error.textContent = _t("Could not send your order. Please try again.");
            error.classList.remove("d-none");
        } finally {
            button.disabled = false;
        }
    }
}

/** Order tracking page: poll the status and move the progress steps. */
export class RestoTracking extends Interaction {
    static selector = ".o_rs_tracking[data-token]";

    start() {
        this.poll();
        this.timer = setInterval(() => this.poll(), 8000);
    }

    destroy() {
        clearInterval(this.timer);
    }

    async poll() {
        let status;
        try {
            status = await this.waitFor(rpc(`/restaurant/order/${this.el.dataset.token}/status`, {}));
        } catch {
            return;
        }
        const steps = this.el.querySelector(".o_rs_steps");
        if (steps) {
            const previous = parseInt(steps.dataset.step);
            steps.dataset.step = status.step_index;
            steps.querySelectorAll("li").forEach((li) => {
                li.classList.toggle("done", parseInt(li.dataset.index) <= status.step_index);
            });
            if (status.step_index > previous && status.step === "ready") {
                if (navigator.vibrate) {
                    navigator.vibrate([200, 100, 200]);
                }
            }
        }
        const total = this.el.querySelector(".o_rs_track_total");
        if (total) {
            total.textContent = status.amount_display;
        }
        if (status.step === "cancel" || status.paid) {
            clearInterval(this.timer);
        }
    }
}

registry.category("public.interactions").add("restaurant_management.menu", RestoMenu);
registry.category("public.interactions").add("restaurant_management.tracking", RestoTracking);
