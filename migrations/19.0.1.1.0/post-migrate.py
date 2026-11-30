from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    receptions = env["fdc.cobranza.reception"].search([("state", "=", "green")])
    for reception in receptions:
        due, installments = (
            reception.move_id._fdc_reception_schedule(reception.confirmation_date)
            if reception.confirmation_date else (False, {})
        )
        reception.write({"due_date": due, "installment_dates": installments})
