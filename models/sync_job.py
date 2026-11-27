import logging

from psycopg2 import OperationalError

from odoo import api, fields, models, _


_logger = logging.getLogger(__name__)
BATCH_SIZE = 100


class CobranzaSyncJob(models.Model):
    _name = "fdc.cobranza.sync.job"
    _description = "Sincronización de facturas por lotes"
    _order = "id desc"

    _one_active_per_company = models.UniqueIndex("(company_id) WHERE state IN ('queued', 'running')")

    company_id = fields.Many2one("res.company", required=True, index=True, readonly=True, string="Compañía")
    requested_by = fields.Many2one("res.users", readonly=True, string="Solicitado por")
    state = fields.Selection([
        ("queued", "En cola"), ("running", "En proceso"), ("done", "Finalizado"),
    ], default="queued", required=True, readonly=True, string="Estado")
    candidate_count = fields.Integer(readonly=True, string="Candidatas estimadas")
    examined_count = fields.Integer(readonly=True, string="Revisadas")
    created_count = fields.Integer(readonly=True, string="Incorporadas")
    updated_count = fields.Integer(readonly=True, string="Resincronizadas")
    skipped_count = fields.Integer(readonly=True, string="Omitidas")
    failed_count = fields.Integer(readonly=True, string="Con error")
    batch_count = fields.Integer(readonly=True, string="Lotes ejecutados")
    limit_id = fields.Integer(readonly=True)
    last_id = fields.Integer(readonly=True)
    invoice_domain = fields.Json(readonly=True)

    @api.model
    def _active_for_company(self, company):
        return self.search([
            ("company_id", "=", company.id), ("state", "in", ("queued", "running")),
        ], limit=1)

    def action_status(self):
        self.ensure_one()
        self.check_access("read")
        return {
            "type": "ir.actions.act_window", "name": _("Sincronización de facturas"),
            "res_model": self._name, "res_id": self.id,
            "view_mode": "form", "views": [(False, "form")], "target": "new",
        }

    @api.model
    def _cron_process_job(self):
        pending = [("state", "in", ("queued", "running"))]
        job = self.search(pending, order="write_date, id", limit=1)
        if job:
            job._process_batch()
            self.env["ir.cron"]._commit_progress(1, remaining=self.search_count(pending))

    def _process_batch(self):
        self.ensure_one()
        self.env.cr.execute("SELECT id FROM fdc_cobranza_sync_job WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()
        if self.state == "done":
            return
        invoices = self.env["account.move"].with_company(self.company_id)
        domain = self.invoice_domain + [("id", ">", self.last_id), ("id", "<=", self.limit_id)]
        candidates = invoices.search(domain, order="id", limit=BATCH_SIZE + 1)
        batch = candidates[:BATCH_SIZE]
        counters = dict.fromkeys(("created_count", "updated_count", "skipped_count", "failed_count"), 0)
        for invoice in batch:
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [invoice.id])
                    invoice.invalidate_recordset()
                    existed = bool(invoice.with_context(active_test=False).cobranza_ids)
                    synced = invoice._fdc_sync()
            except OperationalError:
                raise
            except Exception:
                _logger.exception("Error en sincronización de cobranzas. Trabajo %s, factura %s", self.id, invoice.id)
                counters["failed_count"] += 1
            else:
                key = ("updated_count" if existed else "created_count") if synced else "skipped_count"
                counters[key] += 1
        self.write({
            **{key: self[key] + increment for key, increment in counters.items()},
            "examined_count": self.examined_count + len(batch),
            "batch_count": self.batch_count + bool(batch),
            "last_id": batch[-1].id if batch else self.last_id,
            "state": "running" if len(candidates) > BATCH_SIZE else "done",
        })
