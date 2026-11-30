from io import BytesIO
from zipfile import BadZipFile, ZipFile

from lxml import etree

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


EDI_FORMAT = "pe_ubl_2_1"


class AccountMove(models.Model):
    _inherit = "account.move"

    cobranza_ids = fields.One2many("fdc.cobranza", "move_id", string="Cobranzas")
    cobranza_current_id = fields.Many2one("fdc.cobranza", compute="_compute_cobranzas", string="Cobranza vigente")
    cobranza_count = fields.Integer(compute="_compute_cobranzas", string="Cantidad de cobranzas")
    cobranza_stage_id = fields.Many2one("fdc.cobranza.stage", compute="_compute_cobranzas", string="Etapa de cobranza")
    fdc_reception_ids = fields.One2many("fdc.cobranza.reception", "move_id")
    fdc_concepto_ids = fields.One2many("fdc.cobranza.concepto", "move_id", string="Retención y detracción")
    fdc_sync_date = fields.Datetime(copy=False, index=True, string="Última sincronización")

    @api.depends("cobranza_ids.is_current", "cobranza_ids.active", "cobranza_ids.stage_id")
    def _compute_cobranzas(self):
        for move in self:
            records = move.with_context(active_test=False).cobranza_ids
            move.cobranza_count = len(records)
            move.cobranza_current_id = records.filtered("is_current")[:1]
            move.cobranza_stage_id = move.cobranza_current_id.stage_id

    def action_fdc_cobranzas(self):
        self.ensure_one()
        self.check_access("read")
        return self.env["fdc.cobranza"]._invoice_action(
            "fdc.cobranza", [("move_id", "=", self.id)], _("Cobranzas")
        )

    def _fdc_accepted(self):
        self.ensure_one()
        if self.company_id.l10n_pe_edi_test_env:
            return False
        documents = self.edi_document_ids.filtered(
            lambda doc: doc.edi_format_id.code == EDI_FORMAT and doc.state == "sent" and doc.attachment_id
        )
        for document in documents:
            try:
                with ZipFile(BytesIO(document.attachment_id.raw or b"")) as archive:
                    for entry in archive.infolist():
                        if not entry.filename.startswith("CDR-") or entry.file_size > 2_000_000:
                            continue
                        parser = etree.XMLParser(resolve_entities=False, no_network=True)
                        root = etree.fromstring(archive.read(entry), parser=parser)
                        if root.xpath("//*[local-name()='ResponseCode']/text()") == ["0"]:
                            return True
            except (BadZipFile, etree.XMLSyntaxError):
                continue
        return False

    def _fdc_queue(self):
        invoices = (self | self.reversed_entry_id).filtered(lambda move: move.move_type == "out_invoice")
        if invoices:
            invoices.sudo().sorted("id").write({"fdc_sync_date": False})
            cron = self.env.ref("custom_cobranzas_fdc.cron_sync", raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()

    @api.model
    def _fdc_candidate_domain(self):
        return [("move_type", "=", "out_invoice"), "|", ("cobranza_ids", "!=", False),
                "&", ("state", "=", "posted"),
                ("edi_document_ids", "any", [("state", "=", "sent"), ("edi_format_id.code", "=", EDI_FORMAT)])]

    @api.model
    def _cron_fdc_sync(self):
        domain = self._fdc_candidate_domain()
        invoices = self.sudo().search(domain + [("fdc_sync_date", "=", False)], order="id", limit=100)
        if len(invoices) < 100:
            invoices |= self.sudo().search(domain + [("fdc_sync_date", "!=", False)],
                                           order="fdc_sync_date, id", limit=100 - len(invoices))
        self.env["ir.cron"]._commit_progress(remaining=len(invoices))
        for invoice in invoices:
            invoice._fdc_sync()
            if not self.env["ir.cron"]._commit_progress(1):
                break

    def _fdc_applications(self):
        self.ensure_one()
        amounts = {}
        for line in self.line_ids.filtered(lambda item: item.account_id.account_type == "asset_receivable"):
            for partial in line.matched_credit_ids | line.matched_debit_ids:
                debit_side = partial.debit_move_id == line
                other = partial.credit_move_id if debit_side else partial.debit_move_id
                amount = partial.debit_amount_currency if debit_side else partial.credit_amount_currency
                entry = other.move_id
                if entry.origin_payment_id.fdc_payment_kind == "retencion":
                    kind = "retencion"
                elif entry.origin_payment_id or entry.statement_line_id:
                    kind = "detraccion" if (line.account_id.code or "").startswith("1214") else "payment"
                else:
                    kind = "adjustment"
                amounts[str(partial.id)] = {"amount": amount, "kind": kind,
                                             "move": entry.id, "date": str(entry.date)}
        return amounts

    def _fdc_reception_schedule(self, confirmation_date):
        self.ensure_one()
        issue_date = self.invoice_date or self.date
        shift = confirmation_date - issue_date
        dates_by_term = {}
        for term_line in self.invoice_payment_term_id.line_ids:
            original_date = term_line._get_due_date(issue_date)
            new_date = term_line._get_due_date(confirmation_date)
            dates_by_term[original_date] = max(dates_by_term.get(original_date, new_date), new_date)
        maturities = self.line_ids.filtered(
            lambda line: line.account_id.account_type == "asset_receivable"
        ).mapped("date_maturity")
        dates = {
            date.isoformat(): dates_by_term.get(date, date + shift).isoformat()
            for date in maturities if date
        }
        if dates:
            due_date = fields.Date.to_date(max(dates.values()))
        elif dates_by_term:
            due_date = max(dates_by_term.values())
        else:
            due_date = (self.invoice_date_due or issue_date) + shift
        return due_date, dates

    def _fdc_sync(self, update_sync_date=True):
        self.ensure_one()
        self = self.sudo().with_context(active_test=False).with_company(self.company_id)
        # Serialize the creation, closing and reopening of records for this invoice.
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()
        if update_sync_date:
            self.fdc_sync_date = fields.Datetime.now()
        collection = self.env["fdc.cobranza"]
        records = collection.search([("move_id", "=", self.id)])
        if self.state != "posted" or not self._fdc_accepted():
            return False
        application = self._fdc_applications()
        if not records:
            partner = self.partner_id
            records = collection.create({
                "move_id": self.id, "collection_type": "original", "generation_reason": "edi",
                "stage_id": self._fdc_stage("new"), "amount_initial": self.amount_total,
                "user_id": (self.company_id.fdc_collection_user_id or self.invoice_user_id).id, "contact_id": partner.id,
                "contact_email": partner.email, "contact_phone": partner.phone,
                "contact_ruc": partner.vat, "contact_job": partner.function,
            })
            records.message_post(body=_("Cobranza creada por aceptación electrónica."))
        self._fdc_update_concepts(application)
        currency = self.currency_id
        residual = self.amount_residual
        today = fields.Date.context_today(self.with_context(tz="America/Lima"))
        reception = self.fdc_reception_ids[:1]
        due = reception.due_date or self.invoice_date_due
        days = max(0, (today - due).days) if due else 0
        notes = self.reversal_move_ids.filtered(lambda move: move.state == "posted" and move._fdc_accepted())
        note_ids = set(notes.ids)
        credited = sum(event["amount"] for event in application.values() if event["move"] in note_ids)
        if currency.is_zero(residual) and notes and currency.compare_amounts(credited, self.amount_total) >= 0:
            for record in records.filtered(lambda item: not item.is_reversed):
                record.activity_ids.unlink()
                record.write({"active": False, "is_reversed": True, "reversal_date": today,
                              "credit_note_ids": [(6, 0, notes.ids)], "is_current": False,
                              "is_closed": True, "closed_date": record.closed_date or fields.Datetime.now(),
                              "close_reason": record.close_reason or "reversed",
                              "amount_residual": 0 if record.is_current else record.amount_residual})
                record.message_post(body=_("Factura revertida con nota de crédito."))
            return True
        current = records.filtered("is_current")
        if not current:
            if currency.is_zero(residual):
                return True
            current = records[:1]
            current.write({"active": True, "is_reversed": False, "is_current": True, "is_closed": False,
                           "closed_date": False, "close_reason": False, "payment_date": False})
            current.message_post(body=_("Cobranza reabierta por un cambio en las aplicaciones contables."))
        prior = {}
        for record in records - current:
            prior.update(record.payment_snapshot or {})
        missing = sorted(
            key for key, event in prior.items() if key not in application and event["kind"] != "adjustment"
        )
        if missing != (current.missing_application_ids or []):
            current.write({"needs_regularization": bool(missing), "missing_application_ids": missing})
            if missing:
                current.message_post(body=_(
                    "Una aplicación de un tramo histórico se desconcilió. El saldo vigente se actualizó. "
                    "El supervisor debe revisar el ajuste y sus antecedentes."
                ))
        own = {key: event for key, event in application.items() if key not in prior}
        paid = sum(event["amount"] for event in own.values() if event["kind"] != "adjustment")
        adjustments = current.amount_initial - paid - residual
        current.write({"amount_residual": residual, "amount_paid": paid, "amount_adjusted": adjustments,
                       "payment_snapshot": own, "is_overdue": days > 0 and bool(residual),
                       "days_overdue": days if residual else 0, "credit_note_ids": [(6, 0, notes.ids)]})
        if currency.is_zero(residual):
            paid_any = any(event["kind"] != "adjustment" for event in application.values())
            adjusted_any = any(event["kind"] == "adjustment" for event in application.values())
            current.activity_ids.unlink()
            current.write({"stage_id": self._fdc_stage("paid") if paid_any else current.stage_id.id,
                           "is_current": False, "is_closed": True, "closed_date": fields.Datetime.now(),
                           "close_reason": ("mixed" if adjusted_any else "paid") if paid_any else "adjusted",
                           "payment_date": max((event["date"] for event in application.values()), default=today)})
            current.message_post(body=_("Cobranza cerrada por saldo contable cero."))
        elif days and any(event["kind"] == "payment" for event in own.values()) and not current.child_ids:
            current = current._fdc_transfer(residual, days)
        else:
            stage = "partial" if not currency.is_zero(paid) else (
                "followup" if current.seguimiento_ids else "overdue" if days else "new"
            )
            current.stage_id = self._fdc_stage(stage)
        if current.is_current:
            current._fdc_remind(today)
        return True

    def _fdc_stage(self, key):
        return self.env.ref("custom_cobranzas_fdc.stage_" + key).id

    def _fdc_update_concepts(self, application):
        self.ensure_one()
        company = self.company_id
        date = self.invoice_date or self.date
        convert = lambda amount: company.currency_id._convert(amount, self.currency_id, company, date)
        expected = {}
        if self.tiene_retencion:
            expected["retencion"] = convert(self.monto_retencion)
        raw_operation = self.l10n_pe_edi_operation_type
        operation = raw_operation.code if raw_operation and self._fields["l10n_pe_edi_operation_type"].type == "many2one" else raw_operation
        if operation in ("1001", "1002", "1003", "1004") or self._has_detraccion():
            lines = self._get_1214_lines()
            expected["detraccion"] = abs(sum(lines.mapped("amount_currency"))) if lines else convert(
                self._get_detraccion_amount_company_currency()
            )
        for kind, amount in expected.items():
            applied = [event for event in application.values() if event["kind"] == kind]
            values = {"amount_expected": amount, "amount_applied": sum(event["amount"] for event in applied),
                      "account_move_ids": [(6, 0, list({event["move"] for event in applied}))]}
            concept = self.fdc_concepto_ids.filtered(lambda item: item.kind == kind)
            if concept:
                concept.write(values)
            else:
                self.env["fdc.cobranza.concepto"].create(dict(values, move_id=self.id, kind=kind))


class AccountEdiDocument(models.Model):
    _inherit = "account.edi.document"

    def write(self, vals):
        result = super().write(vals)
        if {"state", "attachment_id"} & vals.keys():
            self.filtered(lambda doc: doc.edi_format_id.code == EDI_FORMAT).move_id._fdc_queue()
        return result


class AccountPartialReconcile(models.Model):
    _inherit = "account.partial.reconcile"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        (records.debit_move_id.move_id | records.credit_move_id.move_id)._fdc_queue()
        return records

    def unlink(self):
        moves = self.debit_move_id.move_id | self.credit_move_id.move_id
        result = super().unlink()
        moves.exists()._fdc_queue()
        return result


class AccountPayment(models.Model):
    _inherit = "account.payment"

    fdc_payment_kind = fields.Selection([("retencion", "Retención")], copy=False, readonly=True, string="Concepto de pago")


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    def _fdc_retention_concept(self, validate_lines=True):
        self.ensure_one()
        concept = self.env["fdc.cobranza.concepto"].browse(
            self.env.context.get("fdc_retention_concept_id")
        ).exists()
        if not concept:
            raise ValidationError(_("El seguimiento de retención ya no está disponible."))
        concept.check_access("read")
        if (
            self.tipo_pago != "retencion" or concept.kind != "retencion"
            or (validate_lines and (
                self.line_ids.move_id != concept.move_id
                or self.line_ids - concept._retention_payment_lines()
            ))
        ):
            raise ValidationError(_("Este asistente solo admite pagos de retención de la factura seleccionada."))
        return concept

    def _fdc_retention_limit(self, concept):
        return concept.currency_id._convert(
            concept._retention_payment_limit(), self.currency_id,
            concept.company_id, self.payment_date,
        )

    @api.onchange("tipo_pago")
    def _onchange_tipo_pago(self):
        super()._onchange_tipo_pago()
        if self.env.context.get("fdc_retention_concept_id"):
            for wizard in self:
                concept = wizard._fdc_retention_concept(validate_lines=False)
                wizard.amount = wizard._fdc_retention_limit(concept)
                wizard.payment_difference_handling = "open"

    def action_create_payments(self):
        if self.env.context.get("fdc_retention_concept_id"):
            self.ensure_one()
            concept = self._fdc_retention_concept()
            limit = self._fdc_retention_limit(concept)
            if self.currency_id.compare_amounts(self.amount, 0) <= 0 or self.currency_id.compare_amounts(self.amount, limit) > 0:
                raise ValidationError(_("El pago debe ser mayor que cero y no puede superar la retención pendiente."))
            self.payment_difference_handling = "open"
        return super().action_create_payments()

    def _create_payments(self):
        payments = super()._create_payments()
        if self.tipo_pago == "retencion":
            payments.fdc_payment_kind = "retencion"
        return payments

