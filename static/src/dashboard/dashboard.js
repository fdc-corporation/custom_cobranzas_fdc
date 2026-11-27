/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/search/action_hook";

export class CobranzaDashboard extends Component {
    static template = "custom_cobranzas_fdc.CobranzaDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, loading: false });
        useSetupAction({
            getLocalState: () => ({
                companyId: this.state.data?.company_id,
                currencyId: this.state.data?.currency_id,
            }),
        });
        const { companyId, currencyId } = this.props.state || {};
        onWillStart(() => this.load(companyId, currencyId));
    }

    async load(companyId = false, currencyId = false) {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call(
                "fdc.cobranza.dashboard", "get_dashboard_data", [companyId, currencyId]
            );
        } finally {
            this.state.loading = false;
        }
    }

    changeCompany(event) {
        return this.load(Number(event.target.value));
    }

    changeCurrency(event) {
        return this.load(this.state.data.company_id, Number(event.target.value));
    }

    refresh() {
        return this.load(this.state.data.company_id, this.state.data.currency_id);
    }

    async openReport(report) {
        const { company_id, currency_id } = this.state.data;
        const action = await this.orm.call(
            "fdc.cobranza.dashboard", "get_dashboard_report", [report, company_id, currency_id]
        );
        return this.action.doAction(action);
    }

    async openDetail(key, period = false) {
        if (this.state.loading) {
            return;
        }
        const { company_id, currency_id } = this.state.data;
        this.state.loading = true;
        try {
            const action = await this.orm.call(
                "fdc.cobranza.dashboard", "get_dashboard_detail", [key, company_id, currency_id, period]
            );
            await this.action.doAction(action);
        } finally {
            this.state.loading = false;
        }
    }

    get monthlyBars() {
        const series = this.state.data.monthly_series;
        const maximum = Math.max(0, ...series.map((month) => month.amount));
        const formatter = new Intl.DateTimeFormat("es-PE", { month: "short", timeZone: "UTC" });
        return series.map((month) => ({
            ...month,
            current: month.period === series.at(-1).period,
            label: formatter.format(new Date(month.period + "-01T00:00:00Z")),
            percentage: maximum ? Math.max(0, 100 * month.amount / maximum) : 0,
        }));
    }

    get agingRows() {
        const totals = this.state.data.totals;
        return [
            { label: "Por vencer", key: "amount_future", amount: totals.amount_future },
            { label: "1 a 30 días", key: "bucket_30", amount: totals.bucket_30 },
            { label: "31 a 60 días", key: "bucket_60", amount: totals.bucket_60 },
            { label: "61 a 90 días", key: "bucket_90", amount: totals.bucket_90 },
            { label: "91 a 120 días", key: "bucket_120", amount: totals.bucket_120 },
            { label: "Más de 120 días", key: "bucket_older", amount: totals.bucket_older },
        ];
    }

    share(amount) {
        const denominator = this.state.data.totals.amount_due;
        return denominator > 0 ? Math.max(0, Math.min(100, 100 * amount / denominator)) : 0;
    }

    money(value) {
        return this.state.data.currency_symbol + " " + this.number(value, this.state.data.currency_digits);
    }

    number(value, digits = 0) {
        return new Intl.NumberFormat("es-PE", {
            minimumFractionDigits: digits,
            maximumFractionDigits: digits,
        }).format(value);
    }
}

registry.category("actions").add("fdc_cobranza_dashboard", CobranzaDashboard);

