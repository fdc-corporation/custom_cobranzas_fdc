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

    def _invoices(self):
        self.ensure_one()
        if not self.env.user.has_group("custom_cobranzas_fdc.group_admin") or self.company_id not in self.env.companies:
            raise AccessError(_("Seleccione una compañía autorizada."))
        invoices = self.env["account.move"].sudo().with_company(self.company_id)
        domain = invoices._fdc_candidate_domain() + [("company_id", "=", self.company_id.id), ("state", "=", "posted")]
        if self.mode == "filter":
            if self.date_from:
                domain.append(("invoice_date", ">=", self.date_from))
            if self.date_to:
                domain.append(("invoice_date", "<=", self.date_to))
            if self.partner_ids:
                domain.append(("partner_id", "in", self.partner_ids.ids))
            if self.payment_filter != "all":
                domain.append(("amount_residual", ">", 0))
            if self.payment_filter == "partial":
                domain.append(("payment_state", "=", "partial"))
            if self.payment_filter == "overdue":
                domain.append(("invoice_date_due", "<", fields.Date.context_today(self)))
        return invoices.search(domain, order="id")

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new", "name": _("Sincronizar Facturas")}

    def action_preview(self):
        invoices = self._invoices()
        valid = invoices.filtered(lambda move: move._fdc_accepted())
        self.write({"state": "preview", "summary": _("%(valid)s facturas válidas de %(total)s candidatas.",
                                                     valid=len(valid), total=len(invoices))})
        return self._reopen()

    def action_sync(self):
        if self.state != "preview":
            return self.action_preview()
        invoices = self._invoices()
        valid = invoices.filtered(lambda move: move._fdc_accepted())
        created = updated = 0
        for offset in range(0, len(valid), 100):
            for move in valid[offset:offset + 100]:
                exists = bool(move.with_context(active_test=False).cobranza_ids)
                if move._fdc_sync():
                    updated += bool(exists)
                    created += not exists
        self.write({"state": "done", "summary": _(
            "%(total)s procesadas. %(created)s facturas incorporadas, %(updated)s resincronizadas y %(skipped)s omitidas.",
            total=created + updated, created=created, updated=updated, skipped=len(invoices) - created - updated)})
        return self._reopen()

