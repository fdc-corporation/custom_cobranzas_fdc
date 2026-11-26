from odoo import api, fields, models, _
from odoo.exceptions import AccessError


class ResCompany(models.Model):
    _inherit = "res.company"

    fdc_collection_user_id = fields.Many2one("res.users", string="Responsable de cobranza predeterminado")
    fdc_reminder_days = fields.Integer(string="Días de aviso interno", default=3)
    fdc_reminders_enabled = fields.Boolean(string="Recordatorios internos")


class CobranzaSettings(models.TransientModel):
    _name = "fdc.cobranza.settings"
    _description = "Configuración general de cobranzas"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, string="Compañía")
    collection_user_id = fields.Many2one("res.users", string="Responsable predeterminado")
    reminder_days = fields.Integer(string="Días de aviso interno")
    reminders_enabled = fields.Boolean(string="Activar recordatorios internos")

    @api.onchange("company_id")
    def _onchange_company(self):
        if self.company_id in self.env.companies:
            self.collection_user_id = self.company_id.fdc_collection_user_id
            self.reminder_days = self.company_id.fdc_reminder_days
            self.reminders_enabled = self.company_id.fdc_reminders_enabled

    def _check_company_configuration(self):
        self.ensure_one()
        if not self.env.user.has_group("custom_cobranzas_fdc.group_admin") or self.company_id not in self.env.companies:
            raise AccessError(_("Seleccione una compañía autorizada."))

    def action_load(self):
        self._check_company_configuration()
        self.write({
            "collection_user_id": self.company_id.fdc_collection_user_id.id,
            "reminder_days": self.company_id.fdc_reminder_days,
            "reminders_enabled": self.company_id.fdc_reminders_enabled,
        })
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new", "name": _("Configuración general")}

    def action_apply(self):
        self._check_company_configuration()
        if self.collection_user_id and self.company_id not in self.collection_user_id.company_ids:
            raise AccessError(_("El responsable debe tener acceso a la compañía seleccionada."))
        self.company_id.sudo().write({
            "fdc_collection_user_id": self.collection_user_id.id,
            "fdc_reminder_days": max(0, self.reminder_days),
            "fdc_reminders_enabled": self.reminders_enabled,
        })
        return {"type": "ir.actions.act_window_close"}

    def action_sync(self):
        self._check_company_configuration()
        action = self.env.ref("custom_cobranzas_fdc.action_sync").sudo().read()[0]
        action["context"] = {"default_company_id": self.company_id.id}
        return action

