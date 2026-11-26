from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class CobranzaStage(models.Model):
    _name = "fdc.cobranza.stage"
    _description = "Etapa de cobranza"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)


class Cobranza(models.Model):
    _name = "fdc.cobranza"
    _description = "Cobranza FDCCORP"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    _one_original = models.UniqueIndex("(move_id) WHERE collection_type = 'original'")
    _one_current = models.UniqueIndex("(move_id) WHERE is_current")
    _one_child = models.UniqueIndex("(parent_id) WHERE parent_id IS NOT NULL")

    name = fields.Char(required=True, readonly=True, default="/", copy=False)
    move_id = fields.Many2one("account.move", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="move_id.company_id", store=True, index=True)
    partner_id = fields.Many2one(related="move_id.partner_id", store=True)
    currency_id = fields.Many2one(related="move_id.currency_id", store=True)
    invoice_user_id = fields.Many2one(related="move_id.invoice_user_id")
    user_id = fields.Many2one("res.users", string="Responsable", index=True, tracking=True)
    invoice_date = fields.Date(related="move_id.invoice_date")
    invoice_date_due = fields.Date(related="move_id.invoice_date_due", store=True)
    payment_state = fields.Selection(related="move_id.payment_state")
    stage_id = fields.Many2one("fdc.cobranza.stage", required=True, tracking=True, group_expand="_expand_stages")
    active = fields.Boolean(default=True)
    is_current = fields.Boolean(default=True, index=True)
    is_closed = fields.Boolean()
    is_overdue = fields.Boolean(index=True)
    is_reversed = fields.Boolean()
    days_overdue = fields.Integer()
    closed_date = fields.Datetime()
    payment_date = fields.Date()
    reversal_date = fields.Date()
    credit_note_ids = fields.Many2many("account.move", string="Notas de crédito")
    close_reason = fields.Selection([
        ("paid", "Pago total"), ("adjusted", "Cancelación por ajustes"), ("mixed", "Cancelación mixta"),
        ("transfer", "Traslado"), ("reversed", "Reversión"),
    ])
    generation_reason = fields.Selection([
        ("edi", "Aceptación electrónica"), ("transfer", "Traslado de saldo vencido"),
    ], required=True)
    generation_date = fields.Datetime(default=fields.Datetime.now, required=True)
    collection_type = fields.Selection([("original", "Original"), ("derived", "Derivada")], required=True)
    parent_id = fields.Many2one("fdc.cobranza", ondelete="restrict", check_company=True)
    root_id = fields.Many2one("fdc.cobranza", ondelete="restrict", check_company=True)
    child_ids = fields.One2many("fdc.cobranza", "parent_id")
    invoice_amount_total = fields.Monetary(related="move_id.amount_total", aggregator=False)
    invoice_amount_residual = fields.Monetary(related="move_id.amount_residual", aggregator=False)
    amount_initial = fields.Monetary(aggregator=False)
    amount_paid = fields.Monetary(aggregator=False)
    amount_residual = fields.Monetary(aggregator=False)
    amount_operational = fields.Monetary(compute="_compute_operational", store=True)
    amount_transferred = fields.Monetary(aggregator=False)
    amount_adjusted = fields.Monetary(aggregator=False)
    payment_percentage = fields.Float(compute="_compute_operational", store=True)
    payment_snapshot = fields.Json(copy=False)
    reminder_history = fields.Json(copy=False)
    missing_application_ids = fields.Json(copy=False)
    needs_regularization = fields.Boolean(index=True)
    contact_id = fields.Many2one("res.partner", string="Contacto de cobranza")
    accounting_contact_id = fields.Many2one("res.partner", string="Contacto de Contabilidad")
    treasury_contact_id = fields.Many2one("res.partner", string="Contacto de Tesorería")
    contact_ruc = fields.Char(string="RUC")
    contact_email = fields.Char(string="Correo")
    contact_extra_emails = fields.Char(string="Correos adicionales")
    contact_phone = fields.Char(string="Teléfono")
    contact_mobile = fields.Char(string="Móvil")
    contact_job = fields.Char(string="Cargo")
    seguimiento_ids = fields.One2many("fdc.cobranza.seguimiento", "cobranza_id")
    compromiso_ids = fields.One2many("fdc.cobranza.compromiso", "cobranza_id")
    concepto_ids = fields.One2many(related="move_id.fdc_concepto_ids")
    next_followup_date = fields.Date(compute="_compute_next_dates")
    next_promise_date = fields.Date(compute="_compute_next_dates")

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
        due = self.invoice_date_due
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
                self.activity_schedule("mail.mail_activity_data_todo", date_deadline=today,
                                       user_id=self.user_id.id, summary=summary)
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
        return self._invoice_action("account.move", [("id", "in", self.credit_note_ids.ids)], _("Notas de crédito"))
