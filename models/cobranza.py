from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

from .reception import RECEPTION_STATES


class CobranzaStage(models.Model):
    _name = "fdc.cobranza.stage"
    _description = "Etapa de cobranza"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True, string="Referencia")
    sequence = fields.Integer(default=10, string="Secuencia")


class Cobranza(models.Model):
    _name = "fdc.cobranza"
    _description = "Cobranza FDCCORP"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    _one_original = models.UniqueIndex("(move_id) WHERE collection_type = 'original'")
    _one_current = models.UniqueIndex("(move_id) WHERE is_current")
    _one_child = models.UniqueIndex("(parent_id) WHERE parent_id IS NOT NULL")

    name = fields.Char(required=True, readonly=True, default="/", copy=False, string="Referencia")
    move_id = fields.Many2one("account.move", required=True, ondelete="restrict", check_company=True, index=True, string="Factura")
    company_id = fields.Many2one(related="move_id.company_id", store=True, index=True, string="Compañía")
    partner_id = fields.Many2one(related="move_id.partner_id", store=True, string="Cliente")
    currency_id = fields.Many2one(related="move_id.currency_id", store=True, string="Moneda")
    invoice_user_id = fields.Many2one(related="move_id.invoice_user_id", string="Vendedor")
    user_id = fields.Many2one("res.users", string="Responsable", index=True, tracking=True)
    invoice_date = fields.Date(related="move_id.invoice_date", string="Fecha de emisión")
    invoice_date_due = fields.Date(related="move_id.invoice_date_due", store=True, string="Vencimiento")
    reception_state = fields.Selection(RECEPTION_STATES, compute="_compute_reception", compute_sudo=True, string="Recepción del cliente")
    receipt_date = fields.Date(compute="_compute_reception", compute_sudo=True, string="Fecha de recepción")
    confirmation_date = fields.Date(compute="_compute_reception", compute_sudo=True, string="Fecha de conformidad de factura")
    reception_missing_documents = fields.Text(compute="_compute_reception", compute_sudo=True, string="Documentación pendiente")
    collection_due_date = fields.Date(compute="_compute_reception", compute_sudo=True, string="Vencimiento de cobranza")
    payment_state = fields.Selection(related="move_id.payment_state", string="Estado del pago")
    stage_id = fields.Many2one("fdc.cobranza.stage", required=True, tracking=True, group_expand="_expand_stages", string="Etapa")
    active = fields.Boolean(default=True, string="Activo")
    is_current = fields.Boolean(default=True, index=True, string="Vigente")
    is_closed = fields.Boolean(string="Cerrada")
    is_overdue = fields.Boolean(index=True, string="Vencida")
    is_reversed = fields.Boolean(string="Revertida")
    days_overdue = fields.Integer(string="Días de atraso")
    closed_date = fields.Datetime(string="Fecha de cierre")
    payment_date = fields.Date(string="Fecha de cancelación")
    reversal_date = fields.Date(string="Fecha de reversión")
    credit_note_ids = fields.Many2many("account.move", string="Notas de crédito")
    close_reason = fields.Selection([
        ("paid", "Pago total"), ("adjusted", "Cancelación por ajustes"), ("mixed", "Cancelación mixta"),
        ("transfer", "Traslado"), ("reversed", "Reversión"),
    ], string="Motivo de cierre")
    generation_reason = fields.Selection([
        ("edi", "Aceptación electrónica"), ("transfer", "Traslado de saldo vencido"),
    ], required=True, string="Motivo de generación")
    generation_date = fields.Datetime(default=fields.Datetime.now, required=True, string="Fecha de generación")
    collection_type = fields.Selection([("original", "Original"), ("derived", "Derivada")], required=True, string="Tipo de cobranza")
    parent_id = fields.Many2one("fdc.cobranza", ondelete="restrict", check_company=True, string="Cobranza anterior")
    root_id = fields.Many2one("fdc.cobranza", ondelete="restrict", check_company=True, string="Cobranza original")
    child_ids = fields.One2many("fdc.cobranza", "parent_id", string="Cobranzas derivadas")
    invoice_amount_total = fields.Monetary(related="move_id.amount_total", aggregator=False, string="Total de la factura")
    invoice_amount_residual = fields.Monetary(related="move_id.amount_residual", aggregator=False, string="Saldo de la factura")
    amount_initial = fields.Monetary(aggregator=False, string="Importe inicial")
    amount_paid = fields.Monetary(aggregator=False, string="Importe pagado")
    amount_residual = fields.Monetary(aggregator=False, string="Saldo pendiente")
    amount_operational = fields.Monetary(compute="_compute_operational", store=True, string="Saldo vigente")
    amount_transferred = fields.Monetary(aggregator=False, string="Saldo trasladado")
    amount_adjusted = fields.Monetary(aggregator=False, string="Ajustes aplicados")
    payment_percentage = fields.Float(compute="_compute_operational", store=True, string="Avance de pago (%)")
    payment_snapshot = fields.Json(copy=False, string="Aplicaciones registradas")
    reminder_history = fields.Json(copy=False, string="Historial de recordatorios")
    missing_application_ids = fields.Json(copy=False, string="Aplicaciones retiradas")
    needs_regularization = fields.Boolean(index=True, string="Requiere regularización")
    contact_id = fields.Many2one("res.partner", string="Contacto de cobranza")
    accounting_contact_id = fields.Many2one("res.partner", string="Contacto de Contabilidad")
    treasury_contact_id = fields.Many2one("res.partner", string="Contacto de Tesorería")
    contact_ruc = fields.Char(string="RUC")
    contact_email = fields.Char(string="Correo")
    contact_extra_emails = fields.Char(string="Correos adicionales")
    contact_phone = fields.Char(string="Teléfono")
    contact_mobile = fields.Char(string="Móvil")
    contact_job = fields.Char(string="Cargo")
    seguimiento_ids = fields.One2many("fdc.cobranza.seguimiento", "cobranza_id", string="Gestiones")
    compromiso_ids = fields.One2many("fdc.cobranza.compromiso", "cobranza_id", string="Compromisos")
    concepto_ids = fields.One2many(related="move_id.fdc_concepto_ids", string="Retención y detracción")
    has_retention_followup = fields.Boolean(compute="_compute_concept_followups", compute_sudo=True, string="Seguimiento de retención")
    has_detraction_followup = fields.Boolean(compute="_compute_concept_followups", compute_sudo=True, string="Seguimiento de detracción")
    next_followup_date = fields.Date(compute="_compute_next_dates", string="Próxima actividad")
    next_promise_date = fields.Date(compute="_compute_next_dates", string="Próximo compromiso")

    invoice_count = fields.Integer(compute="_compute_document_counts", string="Facturas")
    work_order_count = fields.Integer(compute="_compute_work_order_count", string="Órdenes de trabajo")
    credit_note_count = fields.Integer(compute="_compute_document_counts", string="Notas de crédito")
    debit_note_count = fields.Integer(compute="_compute_document_counts", string="Notas de débito")
    history_count = fields.Integer(compute="_compute_management_counts", string="Historial")
    followup_count = fields.Integer(compute="_compute_management_counts", string="Gestiones")
    has_pending_activity = fields.Boolean(compute="_compute_pending_activity", compute_sudo=True, string="Actividad pendiente")
    invoice_state = fields.Selection(related="move_id.state", string="Estado de factura")

    @api.depends("invoice_date_due", "move_id.fdc_reception_ids.state", "move_id.fdc_reception_ids.receipt_date",
                 "move_id.fdc_reception_ids.confirmation_date", "move_id.fdc_reception_ids.missing_documents",
                 "move_id.fdc_reception_ids.due_date")
    def _compute_reception(self):
        for collection in self:
            reception = collection.move_id.fdc_reception_ids[:1]
            collection.reception_state = reception.state or "red"
            collection.receipt_date = reception.receipt_date
            collection.confirmation_date = reception.confirmation_date
            collection.reception_missing_documents = reception.missing_documents
            collection.collection_due_date = reception.due_date or collection.invoice_date_due

    def _check_reception_access(self):
        self.ensure_one()
        self.check_access("write")
        if not self.is_current:
            raise ValidationError(_("Edita la recepción desde la cobranza vigente de la factura."))

    def action_reception(self):
        self.ensure_one()
        self._check_reception_access()
        return {
            "type": "ir.actions.act_window", "name": _("Recepción de factura"),
            "res_model": "fdc.cobranza.reception.wizard", "view_mode": "form", "target": "new",
            "context": {
                "default_collection_id": self.id, "default_state": self.reception_state,
                "default_receipt_date": self.receipt_date,
                "default_confirmation_date": self.confirmation_date,
                "default_missing_documents": self.reception_missing_documents,
            },
        }

    def _save_reception(self, wizard):
        self.ensure_one()
        invoice = self.move_id.sudo()
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [invoice.id])
        self.invalidate_recordset(["is_current"])
        self._check_reception_access()
        reception = invoice.fdc_reception_ids[:1]
        received = wizard.receipt_date if wizard.state == "green" else False
        confirmation = wizard.confirmation_date if received else False
        missing = wizard.missing_documents if wizard.state == "yellow" else False
        due, installments = invoice._fdc_reception_schedule(received) if received else (False, {})
        values = {
            "state": wizard.state, "receipt_date": received, "confirmation_date": confirmation,
            "missing_documents": missing, "due_date": due, "installment_dates": installments,
        }
        if reception and all((reception[key] or False) == (value or False) for key, value in values.items()):
            return
        previous_due = reception.due_date or self.invoice_date_due
        new_due = due or self.invoice_date_due
        if previous_due != new_due:
            self.sudo().activity_ids.filtered(
                lambda activity: activity.fdc_due_reminder_date and activity.fdc_due_reminder_date != new_due
            ).unlink()
            history = [key for key in self.reminder_history or [] if not key.startswith(("due:", "late:"))]
            self.sudo().reminder_history = history
        old_state = reception.state or "red"
        old_receipt = reception.receipt_date
        old_confirmation = reception.confirmation_date
        old_missing = reception.missing_documents
        if reception:
            reception.write(values)
        else:
            reception.create(dict(values, move_id=invoice.id))
        names = dict(RECEPTION_STATES)
        self.message_post(body=_(
            "Recepción del cliente: %(old_state)s → %(new_state)s. "
            "Recepción: %(old_receipt)s → %(receipt)s. Conformidad: %(old_confirmation)s → %(confirmation)s. "
            "Vencimiento de cobranza: %(due)s. Documentación pendiente: %(old_missing)s → %(missing)s.",
            old_state=names[old_state], new_state=names[wizard.state],
            old_receipt=old_receipt or _("Sin fecha"), receipt=received or _("Sin fecha"),
            old_confirmation=old_confirmation or _("Sin fecha"), confirmation=confirmation or _("Sin fecha"),
            due=due or self.invoice_date_due or _("Sin fecha"),
            old_missing=old_missing or _("Ninguna"), missing=missing or _("Ninguna"),
        ), subtype_xmlid="mail.mt_note")
        invoice._fdc_sync(update_sync_date=False)

    def _linked_work_orders(self):
        # PMANT stores the invoice on the maintenance request.
        if "maintenance.request" not in self.env:
            return None
        orders = self.env["maintenance.request"].with_context(active_test=False)
        invoice = orders._fields.get("factura")
        if not invoice or invoice.type != "many2one" or invoice.comodel_name != "account.move":
            return None
        return orders

    @api.depends("move_id", "company_id")
    @api.depends_context("uid", "company")
    def _compute_work_order_count(self):
        orders = self._linked_work_orders()
        counts = {}
        if orders is not None and orders.has_access("read"):
            groups = orders._read_group(
                [("factura", "in", self.move_id.ids), ("company_id", "in", self.company_id.ids)],
                ["factura", "company_id"], ["__count"],
            )
            counts = {(invoice.id, company.id): count for invoice, company, count in groups}
        for record in self:
            record.work_order_count = counts.get((record.move_id.id, record.company_id.id), 0)

    def action_work_orders(self):
        self.ensure_one()
        self.check_access("read")
        orders = self._linked_work_orders()
        if orders is None:
            raise ValidationError(_("El vínculo entre facturas y órdenes de trabajo no está disponible."))
        orders.check_access("read")
        orders = orders.search([("factura", "=", self.move_id.id), ("company_id", "=", self.company_id.id)])
        if len(orders) == 1:
            return {
                "type": "ir.actions.act_window", "name": _("Orden de trabajo"), "res_model": orders._name,
                "view_mode": "form", "views": [(False, "form")], "res_id": orders.id,
            }
        return self._invoice_action(orders._name, [("id", "in", orders.ids)], _("Órdenes de trabajo"))

    @api.depends("move_id", "move_id.reversal_move_ids", "move_id.debit_note_ids")
    def _compute_document_counts(self):
        for record in self:
            record.invoice_count = len(record.move_id)
            record.credit_note_count = len(record.move_id.reversal_move_ids.filtered_domain([
                ("move_type", "=", "out_refund"),
            ]))
            record.debit_note_count = len(record.move_id.debit_note_ids)

    @api.depends("move_id.cobranza_ids", "move_id.cobranza_ids.seguimiento_ids")
    @api.depends_context("uid", "company")
    def _compute_management_counts(self):
        move_ids = self.move_id.ids
        history = self.env["fdc.cobranza"].with_context(active_test=False)._read_group(
            [("move_id", "in", move_ids)], ["move_id"], ["__count"]
        )
        followups = self.env["fdc.cobranza.seguimiento"]._read_group(
            [("move_id", "in", move_ids)], ["move_id"], ["__count"]
        )
        history_counts = {move.id: count for move, count in history}
        followup_counts = {move.id: count for move, count in followups}
        for record in self:
            record.history_count = history_counts.get(record.move_id.id, 0)
            record.followup_count = followup_counts.get(record.move_id.id, 0)

    @api.depends("activity_ids.active")
    def _compute_pending_activity(self):
        for record in self:
            record.has_pending_activity = bool(record.activity_ids.filtered("active"))

    def _check_followup_available(self):
        if any(not record.is_current for record in self):
            raise ValidationError(_("Solo se pueden registrar gestiones en cobranzas vigentes."))
        if any(self.mapped("has_pending_activity")):
            raise ValidationError(_("Completa o cancela la actividad pendiente antes de registrar otra gestión."))

    @api.depends("move_id.fdc_concepto_ids.kind")
    def _compute_concept_followups(self):
        for record in self:
            kinds = set(record.move_id.fdc_concepto_ids.mapped("kind"))
            record.has_retention_followup = "retencion" in kinds
            record.has_detraction_followup = "detraccion" in kinds

    @api.depends("activity_ids.date_deadline", "compromiso_ids.date", "compromiso_ids.state")
    def _compute_next_dates(self):
        for record in self:
            record.next_followup_date = min(record.activity_ids.mapped("date_deadline"), default=False)
            record.next_promise_date = min(
                record.compromiso_ids.filtered(lambda promise: promise.state == "pending").mapped("date"),
                default=False,
            )

    @api.model
    def _expand_stages(self, stages, domain):
        return self.env["fdc.cobranza.stage"].search([])

    @api.depends("is_current", "amount_residual", "amount_initial", "amount_paid")
    def _compute_operational(self):
        for record in self:
            record.amount_operational = record.amount_residual if record.is_current else 0
            record.payment_percentage = (
                100 * record.amount_paid / record.amount_initial if record.amount_initial else 0
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env.ref("custom_cobranzas_fdc.sequence").next_by_id()
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            permitted = {"contact_id", "accounting_contact_id", "treasury_contact_id", "contact_ruc",
                         "contact_email", "contact_extra_emails", "contact_phone", "contact_mobile", "contact_job", "seguimiento_ids", "compromiso_ids"}
            if self.env.user.has_group("custom_cobranzas_fdc.group_supervisor"):
                permitted.add("user_id")
            if vals.keys() - permitted or any(record.is_closed for record in self):
                raise ValidationError(_("Solo se pueden editar datos de gestión de cobranzas vigentes."))
        return super().write(vals)

    @api.constrains("move_id", "parent_id", "root_id", "collection_type")
    def _check_lineage(self):
        if self._has_cycle():
            raise ValidationError(_("La cadena de cobranzas contiene un ciclo."))
        for record in self:
            if record.collection_type == "original":
                valid = not record.parent_id and not record.root_id
            else:
                parent = record.parent_id
                valid = (
                    parent and parent.move_id == record.move_id
                    and record.root_id == (parent.root_id or parent)
                )
            if not valid:
                raise ValidationError(_("La cobranza debe pertenecer a la cadena de la misma factura."))

    def _invoice_action(self, model, domain, name):
        return {"type": "ir.actions.act_window", "name": name, "res_model": model,
                "view_mode": "list,form", "domain": domain, "context": {"active_test": False}}

    def action_history(self):
        self.ensure_one()
        self.check_access("read")
        return self._invoice_action(self._name, [("move_id", "=", self.move_id.id)], _("Historial de cobranzas"))

    def action_followups(self):
        self.ensure_one()
        self.check_access("read")
        return self._invoice_action(
            "fdc.cobranza.seguimiento", [("move_id", "=", self.move_id.id)], _("Historial de gestiones")
        )

    def action_invoice(self):
        self.ensure_one()
        self.check_access("read")
        self.move_id.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": "account.move",
                "view_mode": "form", "res_id": self.move_id.id}

    def _fdc_transfer(self, residual, days):
        self.ensure_one()
        self.write({"amount_transferred": residual, "is_current": False, "is_closed": True,
                    "closed_date": fields.Datetime.now(), "close_reason": "transfer",
                    "stage_id": self.move_id._fdc_stage("partial")})
        values = {
            "move_id": self.move_id.id, "collection_type": "derived", "generation_reason": "transfer",
            "parent_id": self.id, "root_id": (self.root_id or self).id,
            "stage_id": self.move_id._fdc_stage("overdue"), "amount_initial": residual,
            "amount_residual": residual, "is_overdue": True, "days_overdue": days,
            "user_id": self.user_id.id,
        }
        for key in ("contact_id", "accounting_contact_id", "treasury_contact_id"):
            values[key] = self[key].id
        for key in ("contact_ruc", "contact_email", "contact_extra_emails", "contact_phone",
                    "contact_mobile", "contact_job"):
            values[key] = self[key]
        self.flush_recordset(["is_current"])
        child = self.create(values)
        for activity in self.activity_ids:
            activity.write({"res_id": child.id,
                            "fdc_original_collection_id": (activity.fdc_original_collection_id or self).id})
        self.message_post(body=_("Saldo trasladado a %s.", child.name))
        child.message_post(body=_("Cobranza derivada de %s.", self.name))
        return child

    def action_concepts(self):
        self.ensure_one()
        self.check_access("read")
        return self._invoice_action(
            "fdc.cobranza.concepto", [("move_id", "=", self.move_id.id)], _("Retención y detracción")
        )

    def _fdc_remind(self, today):
        self.ensure_one()
        if not (self.company_id.fdc_reminders_enabled and self.user_id):
            return

        horizon = today + timedelta(days=self.company_id.fdc_reminder_days)
        reminders = []
        due = self.collection_due_date
        if due and due <= horizon:
            timing = "late" if due < today else "due"
            reminders.append((f"{timing}:{due}", _("Factura vencida") if timing == "late" else _("Factura próxima a vencer")))
        if self.collection_type == "derived":
            reminders.append(("transfer", _("Saldo trasladado a una cobranza derivada")))
        for promise in self.compromiso_ids.filtered(lambda item: item.state == "pending" and item.date <= horizon):
            timing = "late" if promise.date < today else "due"
            reminders.append((
                f"promise:{promise.id}:{timing}:{promise.date}",
                _("Compromiso incumplido") if timing == "late" else _("Compromiso de pago próximo"),
            ))
        history = set(self.reminder_history or [])
        for key, summary in reminders:
            if key not in history:
                self.activity_schedule(
                    "mail.mail_activity_data_todo", date_deadline=today, user_id=self.user_id.id, summary=summary,
                    fdc_due_reminder_date=due if key.startswith(("due:", "late:")) else False,
                )
                history.add(key)
        if history != set(self.reminder_history or []):
            self.reminder_history = sorted(history)

    def _open_collection(self, record):
        record.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": self._name,
                "view_mode": "form", "res_id": record.id}

    def action_parent(self):
        self.ensure_one()
        self.check_access("read")
        return self._open_collection(self.parent_id)

    def action_root(self):
        self.ensure_one()
        self.check_access("read")
        return self._open_collection(self.root_id or self)

    def action_children(self):
        self.ensure_one()
        self.check_access("read")
        return self._invoice_action(self._name, [("parent_id", "=", self.id)], _("Cobranzas derivadas"))

    def action_payments(self):
        self.ensure_one()
        self.check_access("read")
        application = self.move_id.sudo()._fdc_applications()
        move_ids = list({event["move"] for event in application.values() if event["kind"] != "adjustment"})
        return self._invoice_action("account.move", [("id", "in", move_ids)], _("Pagos aplicados"))

    def action_credit_notes(self):
        self.ensure_one()
        self.check_access("read")
        self.move_id.check_access("read")
        return self._invoice_action("account.move", [
            ("reversed_entry_id", "=", self.move_id.id), ("move_type", "=", "out_refund"),
        ], _("Notas de crédito"))

    def action_debit_notes(self):
        self.ensure_one()
        self.check_access("read")
        self.move_id.check_access("read")
        return self._invoice_action("account.move", [
            ("debit_origin_id", "=", self.move_id.id),
        ], _("Notas de débito"))

    def action_pay_invoice(self):
        self.ensure_one()
        self.check_access("read")
        invoice = self.move_id
        invoice.check_access("read")
        if not self.env.user.has_group("account.group_account_invoice"):
            raise ValidationError(_("El registro de pagos requiere permisos de Contabilidad."))
        if invoice.payment_state not in ("not_paid", "partial", "in_payment") or invoice.amount_residual <= 0:
            raise ValidationError(_("La factura no tiene saldo disponible para registrar un pago."))
        return invoice.with_context(
            dont_redirect_to_payments=True, display_account_trust=True,
        ).action_register_payment()

    def action_register_followup(self):
        self.ensure_one()
        self.check_access("read")
        self._check_followup_available()
        return {
            "type": "ir.actions.act_window",
            "name": _("Registrar gestión"),
            "res_model": "fdc.cobranza.seguimiento",
            "view_mode": "form",
            "views": [(self.env.ref("custom_cobranzas_fdc.view_followup_form").id, "form")],
            "target": "new",
            "context": {
                "default_cobranza_id": self.id,
                "default_contact_id": self.contact_id.id,
                "default_email": self.contact_email,
                "default_phone": self.contact_phone,
            },
        }
