import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";

const REFRESH = 5000;
const STATION_KEY = "restaurant_management.kds_stations";

export class RestoKds extends Component {
    static template = "restaurant_management.Kds";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        let saved = [];
        try {
            saved = JSON.parse(browser.localStorage.getItem(STATION_KEY) || "[]");
        } catch {
            saved = [];
        }
        this.state = useState({
            data: null,
            stations: saved,
            filter: "active",
            sound: true,
            fullscreen: false,
            offset: 0,
            now: Date.now(),
        });
        this.knownTickets = null;
        onWillStart(() => this.load());
        onMounted(() => {
            this.refreshTimer = setInterval(() => this.load(), REFRESH);
            this.clockTimer = setInterval(() => (this.state.now = Date.now()), 1000);
        });
        onWillUnmount(() => {
            clearInterval(this.refreshTimer);
            clearInterval(this.clockTimer);
        });
    }

    async load() {
        let data;
        try {
            data = await this.orm.call("resto.order", "kds_load", [this.state.stations]);
        } catch {
            return;
        }
        const loadedAt = Date.now();
        for (const ticket of data.tickets) {
            ticket.loadedAt = loadedAt;
        }
        const ids = new Set(data.tickets.map((t) => t.id));
        if (this.knownTickets && this.state.sound) {
            const fresh = [...ids].some((id) => !this.knownTickets.has(id));
            if (fresh) {
                this.beep();
            }
        }
        this.knownTickets = ids;
        this.state.data = data;
    }

    beep() {
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            [0, 0.18].forEach((delay) => {
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.type = "sine";
                osc.frequency.value = 880;
                gain.gain.setValueAtTime(0.25, ctx.currentTime + delay);
                gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.15);
                osc.connect(gain).connect(ctx.destination);
                osc.start(ctx.currentTime + delay);
                osc.stop(ctx.currentTime + delay + 0.16);
            });
        } catch {
            // Audio not available (no user gesture yet).
        }
    }

    get tickets() {
        if (!this.state.data) {
            return [];
        }
        const tickets = this.state.data.tickets;
        if (this.state.filter === "ready") {
            return tickets.filter((t) => t.all_ready);
        }
        if (this.state.filter === "active") {
            return tickets.filter((t) => !t.all_ready);
        }
        return tickets;
    }

    get counts() {
        const tickets = this.state.data?.tickets || [];
        return {
            active: tickets.filter((t) => !t.all_ready).length,
            ready: tickets.filter((t) => t.all_ready).length,
            all: tickets.length,
        };
    }

    elapsed(ticket) {
        return ticket.elapsed + Math.floor((this.state.now - ticket.loadedAt) / 1000);
    }

    elapsedLabel(ticket) {
        const seconds = Math.max(this.elapsed(ticket), 0);
        const m = Math.floor(seconds / 60);
        const s = seconds % 60;
        return `${m}:${String(s).padStart(2, "0")}`;
    }

    timerClass(ticket) {
        if (ticket.all_ready) {
            return "o_ok";
        }
        const seconds = this.elapsed(ticket);
        if (seconds >= this.state.data.late) {
            return "o_late";
        }
        if (seconds >= this.state.data.warning) {
            return "o_warn";
        }
        return "o_ok";
    }

    typeLabel(type) {
        return { dine_in: _t("Dine In"), takeaway: _t("Takeaway"), delivery: _t("Delivery") }[type] || type;
    }

    stateLabel(state) {
        return { waiting: _t("Waiting"), preparing: _t("Preparing"), ready: _t("Ready") }[state] || state;
    }

    toggleStation(stationId) {
        const index = this.state.stations.indexOf(stationId);
        if (index >= 0) {
            this.state.stations.splice(index, 1);
        } else {
            this.state.stations.push(stationId);
        }
        browser.localStorage.setItem(STATION_KEY, JSON.stringify(this.state.stations));
        this.load();
    }

    allStations() {
        this.state.stations.splice(0);
        browser.localStorage.setItem(STATION_KEY, "[]");
        this.load();
    }

    setFilter(filter) {
        this.state.filter = filter;
    }

    async setLineState(lineIds, state) {
        try {
            await this.orm.call("resto.order.line", "kds_set_state", [lineIds, state]);
        } catch (error) {
            this.notification.add(error.data?.message || _t("Could not update the ticket."), { type: "danger" });
        }
        await this.load();
    }

    clickLine(line) {
        const next = { waiting: "preparing", preparing: "ready", ready: "waiting" }[line.state];
        this.setLineState([line.id], next);
    }

    hasWaiting(ticket) {
        return ticket.lines.some((l) => l.state === "waiting");
    }

    startTicket(ticket) {
        const ids = ticket.lines.filter((l) => l.state === "waiting").map((l) => l.id);
        if (ids.length) {
            this.setLineState(ids, "preparing");
        }
    }

    readyTicket(ticket) {
        this.setLineState(ticket.lines.map((l) => l.id), "ready");
    }

    bumpTicket(ticket) {
        this.setLineState(ticket.lines.map((l) => l.id), "served");
    }

    async recall() {
        const done = await this.orm.call("resto.order", "kds_recall", [this.state.stations]);
        if (!done) {
            this.notification.add(_t("Nothing to recall."), { type: "info" });
        }
        await this.load();
    }

    toggleSound() {
        this.state.sound = !this.state.sound;
        if (this.state.sound) {
            this.beep();
        }
    }

    toggleFullscreen() {
        if (!document.fullscreenElement) {
            document.documentElement.requestFullscreen?.();
            this.state.fullscreen = true;
        } else {
            document.exitFullscreen?.();
            this.state.fullscreen = false;
        }
    }

    get clock() {
        return new Date(this.state.now).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
}

registry.category("actions").add("restaurant_management.kds", RestoKds);
