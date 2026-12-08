import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatCurrency } from "@web/core/currency";
import { Layout } from "@web/search/layout";

export class RestoDashboard extends Component {
    static template = "restaurant_management.Dashboard";
    static components = { Layout };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null });
        onWillStart(() => this.load());
        onMounted(() => (this.timer = setInterval(() => this.load(), 60000)));
        onWillUnmount(() => clearInterval(this.timer));
    }

    async load() {
        this.state.data = await this.orm.call("resto.order", "get_resto_dashboard", []);
    }

    format(amount) {
        return formatCurrency(amount || 0, this.state.data.currency_id);
    }

    compact(amount) {
        if (Math.abs(amount) >= 1000000) {
            return `${(amount / 1000000).toFixed(1)}M`;
        }
        if (Math.abs(amount) >= 1000) {
            return `${(amount / 1000).toFixed(1)}k`;
        }
        return `${Math.round(amount)}`;
    }

    barHeight(value, list) {
        const max = Math.max(1, ...list.map((x) => x.amount));
        return `height: ${Math.max(2, Math.round((value / max) * 100))}%`;
    }

    share(value, list) {
        const total = list.reduce((sum, x) => sum + x.amount, 0);
        return total ? Math.round((value / total) * 100) : 0;
    }

    get trend() {
        const k = this.state.data.kpis;
        if (!k.sales_yesterday) {
            return null;
        }
        return Math.round(((k.sales_today - k.sales_yesterday) / k.sales_yesterday) * 100);
    }

    get occupancy() {
        const k = this.state.data.kpis;
        return k.tables_total ? Math.round((k.tables_occupied / k.tables_total) * 100) : 0;
    }

    get maxTop() {
        return Math.max(1, ...this.state.data.top_products.map((p) => p.qty));
    }

    open(xmlId) {
        this.action.doAction(xmlId);
    }

    openReservation(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "resto.reservation",
            res_id: id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("restaurant_management.dashboard", RestoDashboard);
