from odoo import fields, models, _
from odoo.exceptions import AccessError


class CobranzaSync(models.TransientModel):
    _name = "fdc.cobranza.sync"
    _description = "Sincronizar Facturas"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, string="Compañía")
    mode = fields.Selection([("all", "Todas las facturas válidas en SUNAT"), ("filter", "Selección acotada")],
                            default="all", required=True, string="Alcance")
    date_from = fields.Date(string="Fecha inicial")
    date_to = fields.Date(string="Fecha final")
    partner_ids = fields.Many2many("res.partner", string="Clientes")
    payment_filter = fields.Selection([
        ("open", "Pendientes"), ("overdue", "Vencidas"), ("partial", "Parcialmente pagadas"),
        ("all", "Incluir pagadas"),
    ], default="open", string="Estado de pago")
    state = fields.Selection([("draft", "Selección"), ("preview", "Vista previa"), ("done", "Terminado")],
                             default="draft", readonly=True, string="Estado")
    summary = fields.Text(readonly=True, string="Resultado de la sincronización")

    def _invoice_scope(self):
        self.ensure_one()
        if not self.env.user.has_group("custom_cobranzas_fdc.group_admin") or self.company_id not in self.env.companies:
            raise AccessError(_("Seleccione una compañía autorizada."))
        invoices = self.env["account.move"].sudo().with_company(self.company_id)
        domain = invoices._fdc_candidate_domain() + [("company_id", "=", self.company_id.id), ("state", "=", "posted")]
        if self.mode == "filter":
            if self.date_from:
                domain.append(("invoice_date", ">=", fields.Date.to_string(self.date_from)))
            if self.date_to:
                domain.append(("invoice_date", "<=", fields.Date.to_string(self.date_to)))
            if self.partner_ids:
                domain.append(("partner_id", "in", self.partner_ids.ids))
            if self.payment_filter != "all":
                domain.append(("amount_residual", ">", 0))
            if self.payment_filter == "partial":
                domain.append(("payment_state", "=", "partial"))
            if self.payment_filter == "overdue":
                today = fields.Date.to_string(fields.Date.context_today(self.with_context(tz="America/Lima")))
                domain += [
                    "|", ("fdc_reception_ids", "any", [("due_date", "<", today)]),
                    "&", ("fdc_reception_ids", "not any", [("due_date", "!=", False)]),
                    ("invoice_date_due", "<", today),
                ]
        return invoices, domain

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new", "name": _("Sincronizar Facturas")}

    def action_preview(self):
        invoices, domain = self._invoice_scope()
        count = invoices.search_count(domain)
        self.write({"state": "preview", "summary": _(
            "%(total)s facturas candidatas. La aceptación SUNAT se verificará durante el procesamiento por lotes.",
            total=count,
        )})
        return self._reopen()

    def action_sync(self):
        self.ensure_one()
        if self.state != "preview":
            return self.action_preview()
        invoices, domain = self._invoice_scope()
        company = self.company_id
        self.env.cr.execute("SELECT id FROM res_company WHERE id = %s FOR UPDATE", [company.id])
        jobs = self.env["fdc.cobranza.sync.job"]
        job = jobs._active_for_company(company)
        if not job:
            last = invoices.search(domain, order="id desc", limit=1)
            limit_id = last.id or 0
            total = invoices.search_count(domain + [("id", "<=", limit_id)]) if limit_id else 0
            job = jobs.sudo().create({
                "company_id": company.id, "requested_by": self.env.uid,
                "invoice_domain": domain, "limit_id": limit_id, "candidate_count": total,
                "state": "queued" if total else "done",
            }).with_user(self.env.user)
            if total:
                self.env.ref("custom_cobranzas_fdc.cron_sync_jobs").sudo()._trigger()
        return job.action_status()
