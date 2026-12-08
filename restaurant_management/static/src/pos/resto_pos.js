import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatCurrency } from "@web/core/currency";
import { _t } from "@web/core/l10n/translation";

const FLOOR_REFRESH = 8000;
const ORDER_REFRESH = 10000;

export class RestoPos extends Component {
    static template = "restaurant_management.Pos";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            data: null,
            screen: "floor",
            floorId: null,
            order: null,
            categoryId: null,
            search: "",
            busy: false,
            modal: null,
            payment: null,
            done: null,
            now: new Date(),
        });
        onWillStart(() => this.load());
        onMounted(() => {
            this.timer = setInterval(() => this.tick(), 1000);
        });
        onWillUnmount(() => clearInterval(this.timer));
        this.lastFloorRefresh = Date.now();
        this.lastOrderRefresh = Date.now();
    }

    // ------------------------------------------------------------------
    // Data
    // ------------------------------------------------------------------
    async load() {
        const data = await this.orm.call("resto.order", "pos_load_data", []);
        this.state.data = data;
        this.productsById = Object.fromEntries(data.products.map((p) => [p.id, p]));
        this.extrasById = Object.fromEntries(data.extras.map((e) => [e.id, e]));
        if (!this.state.floorId || !data.floors.find((f) => f.id === this.state.floorId)) {
            this.state.floorId = data.floors.length ? data.floors[0].id : null;
        }
        this.state.loading = false;
    }

    async tick() {
        this.state.now = new Date();
        if (this.state.busy || this.state.modal || this.state.payment) {
            return;
        }
        const now = Date.now();
        if (this.state.screen === "floor" && now - this.lastFloorRefresh > FLOOR_REFRESH) {
            this.lastFloorRefresh = now;
            await this.refreshFloor();
        } else if (this.state.screen === "order" && this.state.order && now - this.lastOrderRefresh > ORDER_REFRESH) {
            this.lastOrderRefresh = now;
            try {
                this.state.order = await this.orm.call("resto.order", "pos_get_order", [[this.state.order.id]]);
            } catch {
                // The order may have been closed elsewhere: ignore, next action will report it.
            }
        }
    }

    async refreshFloor() {
        try {
            const status = await this.orm.call("resto.order", "pos_floor_status", []);
            Object.assign(this.state.data, status);
        } catch {
            // Network hiccup: try again on the next tick.
        }
    }

    async call(method, args, { silent = false } = {}) {
        this.state.busy = true;
        try {
            return await this.orm.call("resto.order", method, args);
        } catch (error) {
            if (!silent) {
                const message = error.data?.message || error.message || _t("Something went wrong.");
                this.notification.add(message, { type: "danger" });
            }
            return undefined;
        } finally {
            this.state.busy = false;
        }
    }

    async orderCall(method, ...args) {
        const result = await this.call(method, [[this.state.order.id], ...args]);
        if (result && result.lines) {
            this.state.order = result;
        }
        return result;
    }

    // ------------------------------------------------------------------
    // Getters
    // ------------------------------------------------------------------
    get currentFloor() {
        return this.state.data.floors.find((f) => f.id === this.state.floorId);
    }

    get floorStats() {
        const tables = this.state.data.floors.flatMap((f) => f.tables);
        return {
            free: tables.filter((t) => t.state === "free").length,
            occupied: tables.filter((t) => t.state === "occupied").length,
            reserved: tables.filter((t) => t.state === "reserved").length,
        };
    }

    get visibleProducts() {
        const search = this.state.search.trim().toLowerCase();
        return this.state.data.products.filter((p) => {
            if (search) {
                return p.name.toLowerCase().includes(search);
            }
            return !this.state.categoryId || p.category_id === this.state.categoryId;
        });
    }

    get hasDraftLines() {
        return this.state.order?.lines.some((l) => l.kitchen_state === "draft");
    }

    get hasReadyLines() {
        return this.state.order?.lines.some((l) => l.kitchen_state === "ready");
    }

    get clock() {
        return this.state.now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }

    format(amount) {
        return formatCurrency(amount || 0, this.state.data.company.currency_id);
    }

    productImage(product) {
        return `/web/image/product.product/${product.id}/image_256`;
    }

    initials(name) {
        return name
            .split(/\s+/)
            .slice(0, 2)
            .map((w) => w[0])
            .join("")
            .toUpperCase();
    }

    tableStyle(table) {
        return `left:${table.x}px; top:${table.y}px; width:${table.width}px; height:${table.height}px;`;
    }

    kitchenLabel(state) {
        return {
            draft: _t("New"),
            waiting: _t("Waiting"),
            preparing: _t("Preparing"),
            ready: _t("Ready"),
            served: _t("Served"),
            cancel: _t("Void"),
            none: _t("Not sent"),
        }[state] || state;
    }

    typeLabel(type) {
        return { dine_in: _t("Dine In"), takeaway: _t("Takeaway"), delivery: _t("Delivery") }[type] || type;
    }

    methodLabel(method) {
        return { cash: _t("Cash"), card: _t("Card"), online: _t("Online") }[method] || method;
    }

    // ------------------------------------------------------------------
    // Floor
    // ------------------------------------------------------------------
    selectFloor(floorId) {
        this.state.floorId = floorId;
    }

    async openTable(table) {
        if (table.call_state !== "none") {
            await this.call("pos_clear_call", [table.id], { silent: true });
        }
        const order = await this.call("pos_open_table", [table.id]);
        if (order) {
            this.showOrder(order);
        }
    }

    async newOrder(type) {
        const order = await this.call("pos_new_order", [type]);
        if (order) {
            this.showOrder(order);
        }
    }

    async openOrder(orderId) {
        const order = await this.call("pos_get_order", [[orderId]]);
        if (order) {
            this.showOrder(order);
        }
    }

    showOrder(order) {
        this.state.order = order;
        this.state.screen = "order";
        this.state.search = "";
        this.state.categoryId = null;
        this.lastOrderRefresh = Date.now();
    }

    async backToFloor() {
        this.state.screen = "floor";
        this.state.order = null;
        this.state.payment = null;
        this.state.done = null;
        await this.refreshFloor();
    }

    // ------------------------------------------------------------------
    // Order editing
    // ------------------------------------------------------------------
    selectCategory(categoryId) {
        this.state.categoryId = categoryId;
        this.state.search = "";
    }

    onSearch(ev) {
        this.state.search = ev.target.value;
    }

    async clickProduct(product) {
        if (!product.available) {
            this.notification.add(_t("%s is sold out.", product.name), { type: "warning" });
            return;
        }
        if (product.extra_ids.length) {
            this.state.modal = {
                type: "extras",
                product,
                extras: [],
                note: "",
                qty: 1,
            };
            return;
        }
        await this.orderCall("pos_add_product", product.id, 1, [], "");
    }

    toggleExtra(extraId) {
        const extras = this.state.modal.extras;
        const index = extras.indexOf(extraId);
        if (index >= 0) {
            extras.splice(index, 1);
        } else {
            extras.push(extraId);
        }
    }

    get modalPrice() {
        const modal = this.state.modal;
        const extras = modal.extras.reduce((sum, id) => sum + (this.extrasById[id]?.price || 0), 0);
        return (modal.product.price + extras) * modal.qty;
    }

    async confirmExtras() {
        const modal = this.state.modal;
        this.state.modal = null;
        await this.orderCall("pos_add_product", modal.product.id, modal.qty, modal.extras, modal.note);
    }

    async changeQty(line, delta) {
        await this.orderCall("pos_set_line_qty", line.id, line.qty + delta);
    }

    async voidLine(line) {
        await this.orderCall("pos_void_line", line.id);
    }

    editNote(line) {
        this.state.modal = { type: "note", line, note: line.note };
    }

    async confirmNote() {
        const modal = this.state.modal;
        this.state.modal = null;
        await this.orderCall("pos_set_line_note", modal.line.id, modal.note);
    }

    editOrderInfo() {
        const o = this.state.order;
        this.state.modal = {
            type: "info",
            guests: o.guests,
            customer_name: o.customer_name,
            customer_phone: o.customer_phone,
            delivery_address: o.delivery_address,
            note: o.note,
            discount_rate: o.discount_rate,
        };
    }

    async confirmInfo() {
        const m = this.state.modal;
        const vals = {
            guests: parseInt(m.guests) || 1,
            customer_name: m.customer_name,
            customer_phone: m.customer_phone,
            delivery_address: m.delivery_address,
            note: m.note,
        };
        if (this.state.data.user.is_manager) {
            vals.discount_rate = parseFloat(m.discount_rate) || 0;
        }
        this.state.modal = null;
        await this.orderCall("pos_update_order", vals);
    }

    changeGuests(delta) {
        this.state.modal.guests = Math.max(1, (parseInt(this.state.modal.guests) || 1) + delta);
    }

    async sendToKitchen() {
        const result = await this.orderCall("pos_send_to_kitchen");
        if (result) {
            this.notification.add(_t("Sent to the kitchen"), { type: "success" });
        }
    }

    async markServed() {
        await this.orderCall("pos_mark_served");
    }

    openTransfer() {
        this.state.modal = { type: "transfer" };
    }

    async transferTo(table) {
        this.state.modal = null;
        const result = await this.orderCall("pos_transfer", table.id);
        if (result) {
            this.notification.add(_t("Order moved to table %s", table.name), { type: "success" });
        }
    }

    async cancelOrder() {
        this.state.modal = null;
        const result = await this.call("pos_cancel", [[this.state.order.id]]);
        if (result) {
            await this.backToFloor();
        }
    }

    async printBill() {
        const action = await this.call("action_print_receipt", [[this.state.order.id]]);
        if (action) {
            await this.action.doAction(action);
        }
    }

    async printKitchen() {
        const action = await this.call("action_print_kitchen_ticket", [[this.state.order.id]]);
        if (action) {
            await this.action.doAction(action);
        }
    }

    // ------------------------------------------------------------------
    // Payment
    // ------------------------------------------------------------------
    openPayment() {
        if (!this.state.order.lines.some((l) => l.kitchen_state !== "cancel")) {
            this.notification.add(_t("Add items before paying."), { type: "warning" });
            return;
        }
        this.state.payment = { method: "cash", input: "", lines: [] };
    }

    get paymentTotal() {
        return this.state.payment.lines.reduce((sum, l) => sum + l.amount, 0);
    }

    get paymentRemaining() {
        return Math.max(this.state.order.amount_due - this.paymentTotal, 0);
    }

    get paymentChange() {
        return Math.max(this.paymentTotal - this.state.order.amount_due, 0);
    }

    get quickAmounts() {
        const due = this.paymentRemaining;
        if (!due) {
            return [];
        }
        const values = new Set([due]);
        for (const step of [5, 10, 50, 100]) {
            const value = Math.ceil(due / step) * step;
            if (value > due) {
                values.add(value);
            }
        }
        return [...values].slice(0, 4);
    }

    setMethod(method) {
        this.state.payment.method = method;
    }

    pressKey(key) {
        const p = this.state.payment;
        if (key === "C") {
            p.input = "";
        } else if (key === "<") {
            p.input = p.input.slice(0, -1);
        } else if (key === "." && p.input.includes(".")) {
            return;
        } else {
            p.input += key;
        }
    }

    addPayment(amount = null) {
        const p = this.state.payment;
        const value = amount !== null ? amount : parseFloat(p.input) || this.paymentRemaining;
        if (!value || value <= 0) {
            return;
        }
        if (p.method !== "cash" && value > this.paymentRemaining + 0.0001) {
            this.notification.add(_t("Card and online payments cannot exceed the amount due."), {
                type: "warning",
            });
            return;
        }
        p.lines.push({ method: p.method, amount: value });
        p.input = "";
    }

    removePayment(index) {
        this.state.payment.lines.splice(index, 1);
    }

    async validatePayment() {
        const p = this.state.payment;
        if (!p.lines.length && p.input) {
            this.addPayment();
        }
        if (!p.lines.length) {
            this.addPayment(this.paymentRemaining);
        }
        const result = await this.call("pos_pay", [[this.state.order.id], p.lines]);
        if (!result) {
            return;
        }
        this.state.order = result.order;
        this.state.payment = null;
        if (result.paid) {
            this.state.done = { change: result.change };
        } else {
            this.notification.add(_t("Partial payment registered."), { type: "info" });
        }
    }

    closePayment() {
        this.state.payment = null;
    }

    openModal(type) {
        this.state.modal = { type };
    }

    modalQty(delta) {
        this.state.modal.qty = Math.max(1, this.state.modal.qty + delta);
    }

    addNoteChip(chip) {
        const note = this.state.modal.note;
        this.state.modal.note = note ? `${note}, ${chip}` : chip;
    }

    range(n) {
        return Array.from({ length: n }, (_, i) => i);
    }

    moreAction(name) {
        this.state.modal = null;
        if (name === "info") {
            this.editOrderInfo();
        } else if (name === "kitchen") {
            this.printKitchen();
        } else if (name === "backend") {
            this.openBackend();
        }
    }

    closeModal() {
        this.state.modal = null;
    }

    openKds() {
        this.action.doAction("restaurant_management.action_resto_kds");
    }

    openBackend() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "resto.order",
            res_id: this.state.order.id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("restaurant_management.pos", RestoPos);
