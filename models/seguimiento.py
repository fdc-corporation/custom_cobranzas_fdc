from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class CobranzaTipo(models.Model):
    _name = "fdc.cobranza.tipo"
    _description = "Tipo de seguimiento"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)


class CobranzaMotivo(models.Model):
    _name = "fdc.cobranza.motivo"
    _description = "Motivo de seguimiento"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)


class CobranzaSeguimiento(models.Model):
    _name = "fdc.cobranza.seguimiento"
    _description = "Seguimiento de cobranza"
    _order = "date desc, id desc"

    cobranza_id = fields.Many2one("fdc.cobranza", required=True, ondelete="restrict")
    move_id = fields.Many2one(related="cobranza_id.move_id", store=True)
    company_id = fields.Many2one(related="cobranza_id.company_id", store=True)
    date = fields.Datetime(required=True, default=fields.Datetime.now)
    user_id = fields.Many2one("res.users", required=True, default=lambda self: self.env.user)
    tipo_id = fields.Many2one("fdc.cobranza.tipo", required=True)
    motivo_id = fields.Many2one("fdc.cobranza.motivo")
    contact_id = fields.Many2one("res.partner")
    email = fields.Char()
    phone = fields.Char()
    result = fields.Selection([
        ("contacted", "Cliente contactado"), ("unanswered", "Cliente no responde"),
        ("pending", "Pendiente de confirmación"), ("promise", "Compromiso de pago"),
        ("disputed", "Factura observada"), ("document", "Solicitud de documentación"),
        ("reported", "Pago informado"), ("other", "Otros"),
    ], required=True)
    notes = fields.Text()
    next_date = fields.Date(string="Próximo seguimiento")
    attachment_ids = fields.Many2many("ir.attachment")

    @api.model_create_multi
    def create(self, vals_list):
        parents = self.env["fdc.cobranza"].browse([vals["cobranza_id"] for vals in vals_list])
        parents.check_access("read")
        if any(not parent.is_current for parent in parents):
            raise ValidationError(_("Solo se admiten gestiones en cobranzas vigentes."))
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

    cobranza_id = fields.Many2one("fdc.cobranza", required=True, ondelete="restrict")
    company_id = fields.Many2one(related="cobranza_id.company_id", store=True)
    currency_id = fields.Many2one(related="cobranza_id.currency_id")
    date = fields.Date(required=True)
    amount = fields.Monetary(required=True)
    state = fields.Selection([
        ("pending", "Pendiente"), ("done", "Cumplido"), ("cancelled", "Cancelado"),
    ], default="pending", required=True)
    notes = fields.Text()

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

    move_id = fields.Many2one("account.move", required=True, ondelete="restrict")
    company_id = fields.Many2one(related="move_id.company_id", store=True)
    currency_id = fields.Many2one(related="move_id.currency_id")
    kind = fields.Selection([("retencion", "Retención"), ("detraccion", "Detracción")], required=True)
    amount_expected = fields.Monetary()
    amount_applied = fields.Monetary()
    amount_pending = fields.Monetary(compute="_compute_state", store=True)
    document_number = fields.Char()
    document_date = fields.Date()
    document = fields.Binary(attachment=True)
    document_name = fields.Char()
    next_date = fields.Date()
    user_id = fields.Many2one("res.users", string="Responsable")
    account_move_ids = fields.Many2many("account.move", "fdc_concepto_account_move_rel")
    needs_review = fields.Boolean()
    state = fields.Selection([
        ("pending", "Pendiente"), ("received", "Documento recibido"), ("partial", "Aplicado parcialmente"),
        ("applied", "Aplicado"), ("review", "Por revisar"),
    ], compute="_compute_state", store=True)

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

