from odoo import fields, models


class MailActivity(models.Model):
    _inherit = "mail.activity"

    fdc_original_collection_id = fields.Many2one("fdc.cobranza", readonly=True, ondelete="set null", string="Cobranza de origen")

    fdc_due_reminder_date = fields.Date(readonly=True, string="Vencimiento del recordatorio de cobranza")
