/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class CobranzaDashboard extends Component {
    static template = "custom_cobranzas_fdc.CobranzaDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, loading: false });
        onWillStart(() => this.load());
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

