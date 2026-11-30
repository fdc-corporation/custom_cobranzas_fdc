from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

from ..models.reception import RECEPTION_STATES


class CobranzaReceptionWizard(models.TransientModel):
    _name = "fdc.cobranza.reception.wizard"
    _description = "Recepción de factura"

    collection_id = fields.Many2one("fdc.cobranza", required=True, string="Cobranza")
    state = fields.Selection(RECEPTION_STATES, required=True, string="Recepción del cliente")
    confirmation_date = fields.Date(string="Fecha de conformidad de factura")
    missing_documents = fields.Text(string="Documentación pendiente")
    payment_term_id = fields.Many2one(
        related="collection_id.move_id.invoice_payment_term_id", string="Término de pago",
    )
    due_date = fields.Date(compute="_compute_due_date", string="Vencimiento de cobranza")

    @api.depends("collection_id", "state", "confirmation_date")
    def _compute_due_date(self):
        for wizard in self:
            wizard.due_date = False
            if wizard.state == "green" and wizard.confirmation_date and wizard.collection_id.move_id:
                wizard.due_date = wizard.collection_id.move_id.sudo()._fdc_reception_schedule(
                    wizard.confirmation_date,
                )[0]

    def action_apply(self):
        self.ensure_one()
        collection = self.collection_id
        collection._check_reception_access()
        if self.state == "green" and not self.confirmation_date:
            raise ValidationError(_("Indica la fecha de conformidad de la factura."))
        collection._save_reception(self)
        return {"type": "ir.actions.act_window_close"}
