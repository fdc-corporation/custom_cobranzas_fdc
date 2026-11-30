from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError


class CobranzaDashboard(models.TransientModel):
    _name = "fdc.cobranza.dashboard"
    _description = "Panel de cobranzas"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, string="Compañía")
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self._dashboard_default_currency(self.env.company), string="Moneda")
    amount_due = fields.Monetary(compute="_compute_totals", string="Saldo por cobrar")
    amount_overdue = fields.Monetary(compute="_compute_totals", string="Deuda vencida")
    amount_future = fields.Monetary(compute="_compute_totals", string="Deuda por vencer")
    amount_collected = fields.Monetary(compute="_compute_totals", string="Cobrado este mes")
    bucket_30 = fields.Monetary(compute="_compute_totals", string="1 a 30 días")
    bucket_60 = fields.Monetary(compute="_compute_totals", string="31 a 60 días")
    bucket_90 = fields.Monetary(compute="_compute_totals", string="61 a 90 días")
    bucket_120 = fields.Monetary(compute="_compute_totals", string="91 a 120 días")
    bucket_older = fields.Monetary(compute="_compute_totals", string="Más de 120 días")
    invoice_count = fields.Integer(compute="_compute_totals", string="Facturas únicas")
    current_count = fields.Integer(compute="_compute_totals", string="Cobranzas vigentes")
    historical_count = fields.Integer(compute="_compute_totals", string="Cobranzas históricas")
    promise_count = fields.Integer(compute="_compute_totals", string="Compromisos pendientes")
    missed_count = fields.Integer(compute="_compute_totals", string="Compromisos incumplidos")
    activity_count = fields.Integer(compute="_compute_totals", string="Actividades pendientes")
    original_count = fields.Integer(compute="_compute_totals", string="Originales")
    derived_count = fields.Integer(compute="_compute_totals", string="Derivadas")
    new_count = fields.Integer(compute="_compute_totals", string="Nuevas")
    overdue_count = fields.Integer(compute="_compute_totals", string="Vencidas")
    followup_count = fields.Integer(compute="_compute_totals", string="En seguimiento")
    partial_count = fields.Integer(compute="_compute_totals", string="Pagadas parcialmente")
    paid_count = fields.Integer(compute="_compute_totals", string="Pagadas")

    monthly_series = fields.Json(compute="_compute_totals", string="Cobros por mes")

    _dashboard_metrics = (
        "amount_due", "amount_overdue", "amount_future", "amount_collected", "bucket_30",
        "bucket_60", "bucket_90", "bucket_120", "bucket_older", "invoice_count",
        "current_count", "historical_count", "promise_count", "missed_count", "activity_count",
        "original_count", "derived_count", "new_count", "overdue_count", "followup_count", "partial_count", "paid_count",
    )

    @api.model
    def _dashboard_default_currency(self, company):
        usd = self.env.ref("base.USD")
        return usd if usd.active else company.currency_id

    @api.model
    def _dashboard_selection(self, company_id=False, currency_id=False):
        if not self.env.user.has_group("custom_cobranzas_fdc.group_supervisor"):
            raise AccessError(_("El panel requiere permisos de supervisor de cobranzas."))
        company = self.env["res.company"].browse(company_id) if company_id else self.env.company
        if company not in self.env.companies:
            raise AccessError(_("Seleccione una compañía autorizada."))
        currencies = self.env["res.currency"].search([], order="name") | company.currency_id
        currency = self.env["res.currency"].browse(currency_id) if currency_id else self._dashboard_default_currency(company)
        if currency not in currencies:
            raise AccessError(_("Seleccione una moneda disponible."))
        return company, currency, currencies

    @api.model
    def get_dashboard_data(self, company_id=False, currency_id=False):
        company, currency, currencies = self._dashboard_selection(company_id, currency_id)
        panel = self.new({"company_id": company.id, "currency_id": currency.id})
        return {
            "company_id": company.id,
            "currency_id": currency.id,
            "currency_symbol": currency.symbol or currency.name,
            "currency_digits": currency.decimal_places,
            "companies": self.env.companies.read(["name"]),
            "currencies": currencies.read(["name"]),
            "can_sync": self.env.user.has_group("custom_cobranzas_fdc.group_admin"),
            "totals": {key: panel[key] for key in self._dashboard_metrics},
            "monthly_series": panel.monthly_series,
        }

    @api.model
    def get_dashboard_report(self, report, company_id, currency_id):
        company, currency, _currencies = self._dashboard_selection(company_id, currency_id)
        if report == "sync":
            if not self.env.user.has_group("custom_cobranzas_fdc.group_admin"):
                raise AccessError(_("La sincronización requiere permisos de administrador de cobranzas."))
            job = self.env["fdc.cobranza.sync.job"]._active_for_company(company)
            if job:
                return job.action_status()
            action = self.env.ref("custom_cobranzas_fdc.action_sync").sudo().read()[0]
            action["context"] = {"default_company_id": company.id}
            return action
        methods = {
            "debt": "action_debt_graph",
            "customer": "action_customer_graph",
            "user": "action_user_graph",
            "pivot": "action_pivot",
            "monthly": "action_monthly_graph",
        }
        if report not in methods:
            raise AccessError(_("Reporte de cobranzas desconocido."))
        panel = self.new({"company_id": company.id, "currency_id": currency.id})
        return getattr(panel, methods[report])()


    @api.depends("company_id", "currency_id")
    def _compute_totals(self):
        for panel in self:
            panel.update(dict.fromkeys(self._dashboard_metrics, 0))
            panel.monthly_series = []
            if not panel.company_id or not panel.currency_id:
                continue
            if panel.company_id not in self.env.companies:
                raise AccessError(_("Seleccione una compañía autorizada."))
            records = panel._dashboard_collections()
            current = records.filtered("is_current")
            panel.current_count = len(current)
            panel.historical_count = len(records.filtered("is_closed"))
            panel.invoice_count = len(records.move_id)
            panel.original_count = len(records.filtered(lambda record: record.collection_type == "original"))
            panel.derived_count = len(records) - panel.original_count
            stage_counts = {}
            for latest in panel._dashboard_latest(records):
                stage_id = latest.stage_id.id
                stage_counts[stage_id] = stage_counts.get(stage_id, 0) + 1
            for key in ("new", "overdue", "followup", "partial", "paid"):
                stage = self.env.ref("custom_cobranzas_fdc.stage_" + key)
                panel[key + "_count"] = stage_counts.get(stage.id, 0)
            today = fields.Date.context_today(panel.with_context(tz="America/Lima"))
            current_month = today.replace(day=1)
            months = {
                (current_month - relativedelta(months=offset)).isoformat()[:7]: 0.0
                for offset in range(5, -1, -1)
            }
            for _move, event in panel._dashboard_payments(records, today):
                period = event["date"][:7]
                if period in months:
                    months[period] += event["amount"]
            panel.monthly_series = [{"period": period, "amount": amount} for period, amount in months.items()]
            panel.amount_collected = months[current_month.isoformat()[:7]]
            for line, bucket, days, _due in panel._dashboard_installments(current, today):
                balance = line.amount_residual_currency
                panel.amount_due += balance
                panel[bucket] += balance
                if days:
                    panel.amount_overdue += balance
            promises = current.compromiso_ids.filtered(lambda item: item.state == "pending")
            panel.promise_count = len(promises)
            panel.missed_count = len(promises.filtered(lambda item: item.date < today))
            panel.activity_count = len(current.activity_ids)


    def _dashboard_collections(self):
        return self.env["fdc.cobranza"].with_context(active_test=False).search([
            ("company_id", "=", self.company_id.id), ("currency_id", "=", self.currency_id.id),
        ])

    def _dashboard_latest(self, records):
        return self.env["fdc.cobranza"].union(*(
            chain.filtered("is_current") or chain[:1] for chain in records.grouped("move_id").values()
        ))

    def _dashboard_installments(self, current, today):
        lines = current.sudo().move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == "asset_receivable"
        )
        schedules = {reception.move_id.id: reception.installment_dates or {}
                     for reception in lines.move_id.fdc_reception_ids}
        for line in lines:
            due = line.date_maturity
            if due:
                revised = schedules.get(line.move_id.id, {}).get(due.isoformat())
                due = fields.Date.to_date(revised) if revised else due
            days = max(0, (today - due).days) if due else 0
            bucket = "amount_future"
            if days:
                bucket = next((key for limit, key in (
                    (30, "bucket_30"), (60, "bucket_60"), (90, "bucket_90"), (120, "bucket_120"),
                ) if days <= limit), "bucket_older")
            yield line, bucket, days, due

    def _dashboard_payments(self, records, today):
        cutoff = today.isoformat()
        for move in records.sudo().move_id:
            for event in move._fdc_applications().values():
                if event["kind"] == "payment" and event["date"] <= cutoff:
                    yield move, event

    @api.model
    def get_dashboard_detail(self, key, company_id, currency_id, period=False):
        company, currency, _currencies = self._dashboard_selection(company_id, currency_id)
        panel = self.new({"company_id": company.id, "currency_id": currency.id})
        return panel._dashboard_detail(key, period)

    def _dashboard_detail(self, key, period):
        records = self._dashboard_collections()
        current = records.filtered("is_current")
        today = fields.Date.context_today(self.with_context(tz="America/Lima"))
        stages = {
            "new": _("Facturas nuevas"), "overdue": _("Facturas vencidas"),
            "followup": _("Facturas en seguimiento"), "partial": _("Facturas pagadas parcialmente"),
            "paid": _("Facturas pagadas"),
        }
        if key in stages or key == "invoices":
            latest = self._dashboard_latest(records)
            if key in stages:
                stage = self.env.ref("custom_cobranzas_fdc.stage_" + key)
                latest = latest.filtered(lambda record: record.stage_id == stage)
            return self._detail_list(latest, stages.get(key, _("Facturas únicas")))
        collection_filters = {
            "current": ("is_current", True, _("Cobranzas vigentes")),
            "historical": ("is_closed", True, _("Cobranzas históricas")),
            "original": ("collection_type", "original", _("Cobranzas originales")),
            "derived": ("collection_type", "derived", _("Cobranzas derivadas")),
        }
        if key in collection_filters:
            field, value, title = collection_filters[key]
            return self._detail_list(records.filtered(lambda record: record[field] == value), title)
        if key in ("promises", "missed"):
            promises = current.compromiso_ids.filtered(
                lambda row: row.state == "pending" and (key == "promises" or row.date < today)
            )
            return self._detail_list(promises, _("Compromisos pendientes") if key == "promises" else _("Compromisos incumplidos"))

        rows = []
        if key == "activities":
            for activity in current.activity_ids:
                rows.append({"collection_id": activity.res_id, "date": activity.date_deadline,
                             "reference": activity.summary or activity.activity_type_id.display_name,
                             "user_id": activity.user_id.id})
            title = _("Actividades pendientes")
        elif key == "payments":
            month = period or today.isoformat()[:7]
            try:
                month_start = fields.Date.to_date(month + "-01")
            except (TypeError, ValueError):
                raise AccessError(_("Mes de cobro inválido.")) from None
            if month != month_start.isoformat()[:7]:
                raise AccessError(_("Mes de cobro inválido."))
            latest = {row.move_id.id: row.id for row in self._dashboard_latest(records)}
            for move, event in self._dashboard_payments(records, today):
                if event["date"][:7] == month:
                    rows.append({"collection_id": latest[move.id], "invoice": move.name,
                                 "date": event["date"], "amount": event["amount"],
                                 "reference": self.env["account.move"].sudo().browse(event["move"]).name})
            title = _("Cobros aplicados · %s", month)
        else:
            titles = {
                "amount_due": _("Saldo por cobrar"), "amount_overdue": _("Deuda vencida"),
                "amount_future": _("Deuda por vencer"), "bucket_30": _("Antigüedad de 1 a 30 días"),
                "bucket_60": _("Antigüedad de 31 a 60 días"), "bucket_90": _("Antigüedad de 61 a 90 días"),
                "bucket_120": _("Antigüedad de 91 a 120 días"), "bucket_older": _("Antigüedad de más de 120 días"),
            }
            if key not in titles:
                raise AccessError(_("Detalle de cobranzas desconocido."))
            by_move = {row.move_id.id: row.id for row in current}
            for line, bucket, days, due in self._dashboard_installments(current, today):
                amount = line.amount_residual_currency
                matches = key == "amount_due" or key == bucket or (key == "amount_overdue" and days)
                if matches and amount:
                    rows.append({"collection_id": by_move[line.move_id.id], "invoice": line.move_id.name,
                                 "date": due, "days": days, "amount": amount})
            title = titles[key]
        details = self.env["fdc.cobranza.dashboard.detail"].create([
            dict(row, currency_id=self.currency_id.id) for row in rows
        ])
        action = self._detail_list(details, title)
        action["context"].update({
            "fdc_activity_detail": key == "activities",
            "fdc_payment_detail": key == "payments",
        })
        return action

    def _detail_list(self, records, title):
        return {
            "type": "ir.actions.act_window", "name": title, "res_model": records._name,
            "view_mode": "list,form", "views": [(False, "list"), (False, "form")],
            "domain": [("id", "in", records.ids)], "context": {"active_test": False},
        }

    def _debt_graph(self, group_by, title):
        self.ensure_one()
        if self.company_id not in self.env.companies:
            raise AccessError(_("Seleccione una compañía autorizada."))
        graph = self.env.ref("custom_cobranzas_fdc.view_debt_graph")
        return {
            "type": "ir.actions.act_window", "name": title, "res_model": "fdc.cobranza",
            "view_mode": "graph,list", "views": [(graph.id, "graph"), (False, "list")],
            "domain": [("is_current", "=", True), ("company_id", "=", self.company_id.id),
                       ("currency_id", "=", self.currency_id.id)],
            "context": {"graph_groupbys": [group_by], "graph_measure": "amount_operational"},
        }

    def action_debt_graph(self):
        return self._debt_graph("stage_id", _("Distribución de deuda"))

    def action_customer_graph(self):
        return self._debt_graph("partner_id", _("Deuda por cliente"))


    def action_user_graph(self):
        return self._debt_graph("user_id", _("Deuda por responsable"))

    def action_pivot(self):
        self.ensure_one()
        action = self._debt_graph("stage_id", _("Reporte de cobranzas"))
        pivot = self.env.ref("custom_cobranzas_fdc.view_report_pivot")
        action.update({
            "view_mode": "pivot,list",
            "views": [(pivot.id, "pivot"), (False, "list")],
            "context": {"pivot_measures": ["amount_operational"]},
        })
        return action
    def action_monthly_graph(self):
        self.ensure_one()
        if self.company_id not in self.env.companies:
            raise AccessError(_("Seleccione una compañía autorizada."))
        records = self.env["fdc.cobranza"].with_context(active_test=False).search([
            ("company_id", "=", self.company_id.id), ("currency_id", "=", self.currency_id.id),
        ])
        by_month = {}
        for move in records.sudo().move_id:
            for event in move._fdc_applications().values():
                if event["kind"] == "payment":
                    month = fields.Date.to_date(event["date"]).replace(day=1)
                    by_month[month] = by_month.get(month, 0) + event["amount"]
        periods = self.env["fdc.cobranza.monthly"].create([
            {"month": month, "amount": amount, "currency_id": self.currency_id.id}
            for month, amount in sorted(by_month.items())
        ])
        return {
            "type": "ir.actions.act_window", "name": _("Evolución mensual de cobros"),
            "res_model": periods._name, "view_mode": "graph,list",
            "domain": [("id", "in", periods.ids)],
        }


class CobranzaMonthly(models.TransientModel):
    _name = "fdc.cobranza.monthly"
    _description = "Evolución mensual de cobros"
    _order = "month"

    month = fields.Date(required=True, readonly=True, string="Mes")
    amount = fields.Monetary(required=True, readonly=True, string="Importe cobrado")
    currency_id = fields.Many2one("res.currency", required=True, readonly=True, string="Moneda")

class CobranzaDashboardDetail(models.TransientModel):
    _name = "fdc.cobranza.dashboard.detail"
    _description = "Detalle del panel de cobranzas"
    _order = "date, id"

    collection_id = fields.Many2one("fdc.cobranza", string="Cobranza", readonly=True)
    invoice = fields.Char(string="Factura", readonly=True)
    reference = fields.Char(string="Referencia", readonly=True)
    date = fields.Date(string="Fecha", readonly=True)
    days = fields.Integer(string="Días de atraso", readonly=True)
    amount = fields.Monetary(string="Importe", readonly=True)
    currency_id = fields.Many2one("res.currency", string="Moneda", readonly=True)
    user_id = fields.Many2one("res.users", string="Responsable", readonly=True)

    def action_open_collection(self):
        self.ensure_one()
        self.check_access("read")
        collection = self.collection_id
        collection.check_access("read")
        return {
            "type": "ir.actions.act_window", "name": _("Cobranza"), "res_model": collection._name,
            "res_id": collection.id, "view_mode": "form", "views": [(False, "form")],
        }
