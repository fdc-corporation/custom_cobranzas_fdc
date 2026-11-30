from odoo import fields, models


RECEPTION_STATES = [
    ("red", "Pendiente de registro en el cliente"),
    ("yellow", "Falta documentación"),
    ("green", "Factura recibida por el cliente"),
]


class CobranzaReception(models.Model):
    _name = "fdc.cobranza.reception"
    _description = "Recepción de factura en Cobranzas"
    _rec_name = "move_id"

    _unique_invoice = models.UniqueIndex("(move_id)")

    move_id = fields.Many2one("account.move", required=True, ondelete="cascade", index=True)
    state = fields.Selection(RECEPTION_STATES, required=True, default="red")
    receipt_date = fields.Date(string="Fecha de recepción")
    confirmation_date = fields.Date(string="Fecha de conformidad de factura")
    missing_documents = fields.Text(string="Documentación pendiente")
    due_date = fields.Date(string="Vencimiento de cobranza")
    installment_dates = fields.Json()
