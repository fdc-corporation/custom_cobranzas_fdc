from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError


class CobranzaTipo(models.Model):
    _name = "fdc.cobranza.tipo"
    _description = "Tipo de seguimiento"

    name = fields.Char(required=True, translate=True, string="Nombre")
    active = fields.Boolean(default=True, string="Activo")


class CobranzaMotivo(models.Model):
    _name = "fdc.cobranza.motivo"
    _description = "Motivo de seguimiento"

    name = fields.Char(required=True, translate=True, string="Nombre")
    active = fields.Boolean(default=True, string="Activo")


class CobranzaSeguimiento(models.Model):
    _name = "fdc.cobranza.seguimiento"
    _description = "Seguimiento de cobranza"
    _order = "date desc, id desc"

    cobranza_id = fields.Many2one("fdc.cobranza", required=True, ondelete="restrict", string="Cobranza")
    move_id = fields.Many2one(related="cobranza_id.move_id", store=True, string="Factura")
    company_id = fields.Many2one(related="cobranza_id.company_id", store=True, string="Compañía")
    date = fields.Datetime(required=True, default=fields.Datetime.now, string="Fecha")
    user_id = fields.Many2one("res.users", required=True, default=lambda self: self.env.user, string="Responsable")
    tipo_id = fields.Many2one("fdc.cobranza.tipo", required=True, string="Canal de gestión")
    motivo_id = fields.Many2one("fdc.cobranza.motivo", string="Motivo")
    contact_id = fields.Many2one("res.partner", string="Contacto")
    email = fields.Char(string="Correo")
    phone = fields.Char(string="Teléfono")
    result = fields.Selection([
        ("contacted", "Cliente contactado"), ("unanswered", "Cliente no responde"),
        ("pending", "Pendiente de confirmación"), ("promise", "Compromiso de pago"),
        ("disputed", "Factura observada"), ("document", "Solicitud de documentación"),
        ("reported", "Pago informado"), ("other", "Otros"),
    ], required=True, string="Resultado")
    notes = fields.Text(string="Observaciones")
    next_date = fields.Date(string="Próximo seguimiento")
    attachment_ids = fields.Many2many("ir.attachment", string="Adjuntos")

    @api.model_create_multi
    def create(self, vals_list):
        if not vals_list:
            return self.browse()
        default_parent_id = self.default_get(["cobranza_id"]).get("cobranza_id")
        parent_ids = [vals.get("cobranza_id", default_parent_id) for vals in vals_list]
        if not all(parent_ids):
            raise ValidationError(_("Selecciona una cobranza para registrar la gestión."))
        parents = self.env["fdc.cobranza"].browse(sorted(set(parent_ids)))
        parents.check_access("read")
        # Updating the parent serializes competing requests, including transactions with an older snapshot.
        parents.sudo().write({"write_date": fields.Datetime.now()})
        parents.invalidate_recordset(["activity_ids", "has_pending_activity", "is_current"])
        parents._check_followup_available()
        scheduled = set()
        for parent_id, vals in zip(parent_ids, vals_list):
            if parent_id in scheduled:
                raise ValidationError(_("Completa la actividad generada antes de registrar otra gestión."))
            if vals.get("next_date", self.env.context.get("default_next_date")):
                scheduled.add(parent_id)
        records = super().create(vals_list)
        for record in records.filtered("next_date"):
            record.cobranza_id.sudo().activity_schedule(
                "mail.mail_activity_data_todo", date_deadline=record.next_date,
                user_id=record.user_id.id, summary=_("Próximo seguimiento de cobranza"),
            )
        parents.sudo().move_id._fdc_queue()
        return records


class CobranzaCompromiso(models.Model):
    _name = "fdc.cobranza.compromiso"
    _description = "Compromiso de pago"

    cobranza_id = fields.Many2one("fdc.cobranza", required=True, ondelete="restrict", string="Cobranza")
    company_id = fields.Many2one(related="cobranza_id.company_id", store=True, string="Compañía")
    currency_id = fields.Many2one(related="cobranza_id.currency_id", string="Moneda")
    date = fields.Date(required=True, string="Fecha")
    amount = fields.Monetary(required=True, string="Importe comprometido")
    state = fields.Selection([
        ("pending", "Pendiente"), ("done", "Cumplido"), ("cancelled", "Cancelado"),
    ], default="pending", required=True, string="Estado")
    notes = fields.Text(string="Observaciones")

    @api.constrains("amount", "cobranza_id")
    def _check_promise(self):
        for promise in self:
            promise.cobranza_id.check_access("read")
            if not promise.cobranza_id.is_current or promise.amount <= 0:
                raise ValidationError(_("El compromiso requiere una cobranza vigente y un importe positivo."))


    def write(self, vals):
        if not self.env.su and (
            "cobranza_id" in vals or any(not promise.cobranza_id.is_current for promise in self)
        ):
            raise ValidationError(_("Solo se pueden modificar compromisos de cobranzas vigentes."))
        return super().write(vals)


class CobranzaConcepto(models.Model):
    _name = "fdc.cobranza.concepto"
    _description = "Seguimiento de retención y detracción"

    _one_kind = models.UniqueIndex("(move_id, kind)")

    move_id = fields.Many2one("account.move", required=True, ondelete="restrict", string="Factura")
    company_id = fields.Many2one(related="move_id.company_id", store=True, string="Compañía")
    currency_id = fields.Many2one(related="move_id.currency_id", string="Moneda")
    kind = fields.Selection([("retencion", "Retención"), ("detraccion", "Detracción")], required=True, string="Concepto")
    amount_expected = fields.Monetary(string="Importe esperado")
    amount_applied = fields.Monetary(string="Importe aplicado")
    amount_pending = fields.Monetary(compute="_compute_state", store=True, string="Importe pendiente")
    document_number = fields.Char(string="Número de constancia")
    document_date = fields.Date(string="Fecha del documento")
    document = fields.Binary(attachment=True, string="Comprobante o constancia")
    document_name = fields.Char(string="Nombre del archivo")
    next_date = fields.Date(string="Próximo seguimiento")
    user_id = fields.Many2one("res.users", string="Responsable")
    account_move_ids = fields.Many2many("account.move", "fdc_concepto_account_move_rel", string="Movimientos contables")
    needs_review = fields.Boolean(string="Requiere revisión")
    state = fields.Selection([
        ("pending", "Pendiente"), ("received", "Documento recibido"), ("partial", "Aplicado parcialmente"),
        ("applied", "Aplicado"), ("review", "Por revisar"),
    ], compute="_compute_state", store=True, string="Estado")

    can_register_retention = fields.Boolean(compute="_compute_can_register_retention")

    @api.depends("kind", "amount_pending", "move_id.state", "move_id.amount_residual")
    def _compute_can_register_retention(self):
        for concept in self:
            concept.can_register_retention = (
                concept.kind == "retencion" and concept.move_id.state == "posted"
                and concept.amount_pending > 0 and concept.move_id.amount_residual > 0
            )

    def _retention_payment_lines(self):
        invoice = self.move_id
        return (invoice.line_ids - invoice._get_1214_lines()).filtered(
            lambda line: line.account_id.account_type == "asset_receivable" and not line.reconciled
        )

    def _retention_payment_limit(self):
        self.ensure_one()
        invoice = self.move_id
        applied = sum(
            entry["amount"] for entry in invoice._fdc_applications().values() if entry["kind"] == "retencion"
        )
        receivable = sum(self._retention_payment_lines().mapped("amount_residual_currency"))
        return max(0.0, min(receivable, self.amount_expected - applied))

    def action_register_retention_payment(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("account.group_account_invoice"):
            raise AccessError(_("El registro de pagos requiere permisos de Contabilidad."))
        invoice = self.move_id
        invoice.check_access("read")
        if self.kind != "retencion" or invoice.state != "posted" or invoice.currency_id.is_zero(self._retention_payment_limit()):
            raise ValidationError(_("No hay un importe de retención disponible para registrar en esta factura."))
        action = invoice.action_register_payment()
        action["name"] = _("Registrar pago de retención")
        action["context"] = {
            **action.get("context", {}),
            "active_ids": self._retention_payment_lines().ids,
            "default_tipo_pago": "retencion",
            "fdc_retention_concept_id": self.id,
            "dont_redirect_to_payments": True,
        }
        return action

    @api.depends("amount_expected", "amount_applied", "currency_id", "document_number", "document", "needs_review")
    def _compute_state(self):
        for item in self:
            item.amount_pending = max(0, item.amount_expected - item.amount_applied)
            if item.needs_review or item.currency_id.compare_amounts(item.amount_applied, item.amount_expected) > 0:
                item.state = "review"
            elif item.amount_applied:
                item.state = "partial" if not item.currency_id.is_zero(item.amount_pending) else "applied"
            else:
                item.state = "received" if item.document_number or item.document else "pending"

    def write(self, vals):
        allowed = {"document_number", "document_date", "document", "document_name", "next_date", "user_id", "needs_review"}
        if not self.env.su and vals.keys() - allowed:
            raise ValidationError(_("Los importes del concepto se actualizan desde Contabilidad."))
        return super().write(vals)

