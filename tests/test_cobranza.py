from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestCobranza(AccountTestInvoicingCommon):

    def _new_invoice(self, overdue=True):
        today = fields.Date.today()
        invoice = self.init_invoice("out_invoice", amounts=[10000], taxes=[], invoice_date=today - timedelta(days=5))
        if not overdue:
            invoice.invoice_payment_term_id = self.env["account.payment.term"].create({
                "name": "10 días",
                "line_ids": [Command.create({"value": "percent", "value_amount": 100, "nb_days": 10})],
            })
        invoice.action_post()
        return invoice.sudo()

    def _pay(self, invoice, amount):
        wizard = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids,
        ).create({"amount": amount, "payment_date": fields.Date.today()})
        return wizard._create_payments()

    def test_vencimiento_traslados_y_desconciliacion(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
            original = invoice.cobranza_current_id
            self.assertEqual(original.stage_id.id, invoice._fdc_stage("overdue"))
            self._pay(invoice, 4000)
            invoice._fdc_sync()
            first = invoice.cobranza_current_id
            self.assertEqual(first.parent_id, original)
            self.assertEqual(first.amount_initial, 6000)
            self.assertEqual(original.amount_paid, 4000)
            self.assertEqual(original.amount_transferred, 6000)
            invoice._fdc_sync()
            self.assertEqual(invoice.cobranza_count, 2)
            self._pay(invoice, 2000)
            invoice._fdc_sync()
            second = invoice.cobranza_current_id
            self.assertEqual(second.parent_id, first)
            self.assertEqual(second.root_id, original)
            self.assertEqual(second.amount_initial, 4000)
            payment = self._pay(invoice, 4000)
            invoice._fdc_sync()
            self.assertFalse(invoice.cobranza_current_id)
            self.assertEqual(second.stage_id.id, invoice._fdc_stage("paid"))
            payment.move_id.line_ids.remove_move_reconcile()
            invoice._fdc_sync()
            self.assertEqual(invoice.cobranza_current_id, second)
            self.assertEqual(second.stage_id.id, invoice._fdc_stage("overdue"))
            self.assertEqual(second.amount_operational, 4000)
            self.assertEqual(original.amount_paid, 4000)

    def test_descartar_pago_antes_del_vencimiento(self):
        invoice = self._new_invoice(overdue=False)
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
            record = invoice.cobranza_current_id
            payment = self._pay(invoice, 10000)
            invoice._fdc_sync()
            self.assertFalse(invoice.cobranza_current_id)
            payment.move_id.line_ids.remove_move_reconcile()
            invoice._fdc_sync()
            self.assertEqual(invoice.cobranza_current_id, record)
            self.assertEqual(record.stage_id.id, invoice._fdc_stage("new"))

    def test_sunat_requiere_cdr_aceptado(self):
        invoice = self._new_invoice()
        invoice.company_id.l10n_pe_edi_test_env = False
        self.assertFalse(invoice._fdc_accepted())
        edi_format = self.env["account.edi.format"].search([("code", "=", "pe_ubl_2_1")], limit=1)
        document = self.env["account.edi.document"].create({
            "move_id": invoice.id, "edi_format_id": edi_format.id, "state": "sent",
        })
        self.assertFalse(invoice._fdc_accepted())
        for code, expected in (("2324", False), ("0", True)):
            content = BytesIO()
            with ZipFile(content, "w") as archive:
                archive.writestr("CDR-TEST.xml", f"<Response><ResponseCode>{code}</ResponseCode></Response>")
            document.attachment_id = self.env["ir.attachment"].create({
                "name": "CDR.zip", "raw": content.getvalue(),
            })
            self.assertEqual(invoice._fdc_accepted(), expected)
        invoice.company_id.l10n_pe_edi_test_env = True
        self.assertFalse(invoice._fdc_accepted())

    def test_documentos_y_aplicacion_de_conceptos(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
        collection = invoice.cobranza_current_id
        self.assertFalse(collection.has_retention_followup)
        self.assertFalse(collection.has_detraction_followup)
        invoice.write({"tiene_retencion": True, "l10n_pe_edi_operation_type": "1001"})
        with patch.object(type(invoice), "_get_detraccion_amount_company_currency", return_value=1200):
            invoice._fdc_update_concepts({})
        self.assertEqual(set(invoice.fdc_concepto_ids.mapped("kind")), {"retencion", "detraccion"})
        self.assertTrue(collection.has_retention_followup)
        self.assertTrue(collection.has_detraction_followup)
        detraccion = invoice.fdc_concepto_ids.filtered(lambda item: item.kind == "detraccion")
        detraccion.document_number = "12345"
        self.assertEqual(detraccion.state, "received")
        detraccion.amount_applied = 500
        self.assertEqual(detraccion.state, "partial")
        detraccion.amount_applied = 1200
        self.assertEqual(detraccion.state, "applied")
        detraccion.amount_applied = 0
        self.assertEqual(detraccion.state, "received")


    def _accept_cdr(self, invoice):
        invoice.company_id.l10n_pe_edi_test_env = False
        edi_format = self.env["account.edi.format"].sudo().search([("code", "=", "pe_ubl_2_1")], limit=1)
        xml_file = BytesIO()
        with ZipFile(xml_file, "w") as archive:
            archive.writestr("CDR-TEST.xml", "<Response><ResponseCode>0</ResponseCode></Response>")
        attachment = self.env["ir.attachment"].sudo().create({"name": "CDR.zip", "raw": xml_file.getvalue()})
        document = invoice.edi_document_ids.filtered(lambda doc: doc.edi_format_id == edi_format)
        if document:
            document.write({"state": "sent", "attachment_id": attachment.id})
        else:
            self.env["account.edi.document"].sudo().create({
                "move_id": invoice.id, "edi_format_id": edi_format.id, "state": "sent",
                "attachment_id": attachment.id,
            })

    def test_sincronizar_facturas_incluye_pagadas(self):
        invoice = self._new_invoice()
        pending = self._new_invoice()
        self._accept_cdr(invoice)
        self._pay(invoice, 10000)
        admin = self.env.user.sudo()
        admin.group_ids = [Command.link(self.env.ref("custom_cobranzas_fdc.group_admin").id)]
        for unused in range(2):
            wizard = self.env["fdc.cobranza.sync"].create({"company_id": invoice.company_id.id})
            wizard.action_preview()
            self.assertEqual(wizard.state, "preview")
            action = wizard.action_sync()
            job = self.env[action["res_model"]].browse(action["res_id"])
            self.assertEqual(job.state, "queued")
            self.assertEqual(wizard.action_sync()["res_id"], job.id)
            job.sudo()._process_batch()
            self.assertEqual(job.state, "done")
            self.assertEqual(job.examined_count, 1)
        self.assertEqual(invoice.cobranza_count, 1)
        self.assertFalse(invoice.cobranza_current_id)
        self.assertEqual(invoice.cobranza_ids.close_reason, "paid")
        self.assertFalse(pending.cobranza_ids)

    def test_regularizacion_de_pago_historico(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            payment = self._pay(invoice, 4000)
            invoice._fdc_sync()
            original = invoice.cobranza_current_id.parent_id
            payment.move_id.line_ids.remove_move_reconcile()
            invoice._fdc_sync()
            self.assertEqual(invoice.cobranza_current_id.amount_operational, 10000)
            self.assertTrue(invoice.cobranza_current_id.needs_regularization)
            self.assertEqual(original.amount_paid, 4000)
            self.assertEqual(invoice.cobranza_count, 2)

    def test_nota_de_credito_total_archiva(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
            collection = invoice.cobranza_current_id
            refund = invoice._reverse_moves(cancel=True)
            self.assertTrue(invoice.currency_id.is_zero(invoice.amount_residual))
            invoice._fdc_sync()
            self.assertFalse(invoice.cobranza_current_id)
            self.assertTrue(collection.is_reversed)
            self.assertFalse(collection.active)
            self.assertEqual(collection.credit_note_ids, refund)

    def test_permisos_asignacion_y_compania(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
        collection = invoice.cobranza_current_id
        role = "custom_cobranzas_fdc.group_user"
        owner = new_test_user(self.env, login="gestor_asignado", groups=role,
                              company_id=invoice.company_id.id, company_ids=[Command.set(invoice.company_id.ids)])
        other_company = self.env["res.company"].sudo().create({"name": "Compañía QA de cobranzas"})
        supervisor = new_test_user(
            self.env, login="supervisor_otra_cia", groups="custom_cobranzas_fdc.group_supervisor",
            company_id=other_company.id, company_ids=[Command.set(other_company.ids)],
        )
        collection.user_id = owner
        assigned = collection.with_user(owner).with_context(allowed_company_ids=invoice.company_id.ids)
        assigned.check_access("read")
        with self.assertRaises(AccessError):
            collection.with_user(supervisor).with_context(allowed_company_ids=other_company.ids).check_access("read")

    def test_panel_filtra_cartera_por_moneda(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
        self.env.user.sudo().group_ids = [Command.link(self.env.ref("custom_cobranzas_fdc.group_supervisor").id)]
        dashboard = self.env["fdc.cobranza.dashboard"]
        data = dashboard.get_dashboard_data(invoice.company_id.id, invoice.currency_id.id)
        self.assertEqual(data["totals"]["invoice_count"], 1)
        self.assertEqual(data["totals"]["amount_due"], 10000)
        self.assertEqual(data["totals"]["amount_overdue"], 10000)
        self.assertEqual(len(data["monthly_series"]), 6)
        self.assertEqual(data["monthly_series"][-1]["amount"], data["totals"]["amount_collected"])
        self.assertFalse(data["can_sync"])
        with self.assertRaises(AccessError):
            dashboard.get_dashboard_report("sync", invoice.company_id.id, invoice.currency_id.id)
        other_currency = self.env.ref("base.EUR") if invoice.currency_id != self.env.ref("base.EUR") else self.env.ref("base.USD")
        other_currency.sudo().active = True
        filtered = dashboard.get_dashboard_data(invoice.company_id.id, other_currency.id)
        self.assertEqual(filtered["totals"]["invoice_count"], 0)
        self.assertEqual(filtered["totals"]["amount_due"], 0)
        report = dashboard.get_dashboard_report("debt", invoice.company_id.id, invoice.currency_id.id)
        self.assertIn(("currency_id", "=", invoice.currency_id.id), report["domain"])

    def test_panel_detalle_coincide_con_indicadores(self):
        invoice = self._new_invoice()
        self._pay(invoice, 4000)
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
        self.env.user.sudo().group_ids = [Command.link(self.env.ref("custom_cobranzas_fdc.group_supervisor").id)]
        dashboard = self.env["fdc.cobranza.dashboard"]
        scope = (invoice.company_id.id, invoice.currency_id.id)
        data = dashboard.get_dashboard_data(*scope)
        self.assertEqual(data["totals"]["amount_overdue"], 6000)
        self.assertEqual(data["totals"]["amount_collected"], 4000)

        for key, expected, period in (
            ("amount_due", 6000, False),
            ("amount_overdue", 6000, False),
            ("bucket_30", 6000, False),
            ("amount_future", 0, False),
            ("payments", 4000, data["monthly_series"][-1]["period"]),
            ("payments", 0, data["monthly_series"][0]["period"]),
        ):
            with self.subTest(key=key, period=period):
                action = dashboard.get_dashboard_detail(key, *scope, period=period)
                details = self.env[action["res_model"]].search(action["domain"])
                self.assertEqual(sum(details.mapped("amount")), expected)
                if expected:
                    self.assertEqual(details.collection_id.move_id, invoice)
                    self.assertEqual(details.currency_id, invoice.currency_id)

        action = dashboard.get_dashboard_detail("overdue", *scope)
        records = self.env[action["res_model"]].search(action["domain"])
        self.assertEqual(len(records), data["totals"]["overdue_count"])
        self.assertEqual(records, invoice.cobranza_current_id)
        with self.assertRaises(AccessError):
            dashboard.get_dashboard_detail("payments", *scope, period="inválido")

    def test_sincronizacion_reanuda_por_lotes(self):
        first = self._new_invoice()
        second = self._new_invoice()
        self._accept_cdr(first)
        self._accept_cdr(second)
        self.env.user.sudo().group_ids = [Command.link(self.env.ref("custom_cobranzas_fdc.group_admin").id)]
        wizard = self.env["fdc.cobranza.sync"].create({"company_id": first.company_id.id})
        wizard.action_preview()
        action = wizard.action_sync()
        job = self.env[action["res_model"]].sudo().browse(action["res_id"])
        self.assertEqual(job.candidate_count, 2)
        self.assertFalse(first.cobranza_ids | second.cobranza_ids)

        with patch("odoo.addons.custom_cobranzas_fdc.models.sync_job.BATCH_SIZE", 1):
            job._process_batch()
            self.assertEqual(job.state, "running")
            self.assertEqual(job.examined_count, 1)
            self.assertTrue(first.cobranza_ids)
            self.assertFalse(second.cobranza_ids)
            self.assertEqual(wizard.action_sync()["res_id"], job.id)
            job._process_batch()
        self.assertEqual(job.state, "done")
        self.assertEqual(job.batch_count, 2)
        self.assertEqual(job.created_count, 2)
        self.assertTrue(second.cobranza_ids)

    def test_ficha_contadores_pago_y_bloqueo_por_actividad(self):
        invoice = self._new_invoice()
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
        collection = invoice.cobranza_current_id
        invoice._reverse_moves(cancel=False)
        invoice.copy({"debit_origin_id": invoice.id})
        self.assertEqual(collection.invoice_count, 1)
        self.assertEqual(collection.credit_note_count, 1)
        self.assertEqual(collection.debit_note_count, 1)
        self.assertEqual(collection.history_count, 1)
        self.assertEqual(collection.followup_count, 0)
        self.assertEqual(collection.action_pay_invoice()["res_model"], "account.payment.register")

        followups = self.env["fdc.cobranza.seguimiento"].sudo()
        values = {
            "cobranza_id": collection.id,
            "tipo_id": self.env.ref("custom_cobranzas_fdc.type_1").id,
            "result": "contacted",
        }
        followups.create(dict(values, next_date=fields.Date.today()))
        self.assertEqual(collection.followup_count, 1)
        self.assertTrue(collection.has_pending_activity)
        with self.assertRaises(ValidationError):
            collection.action_register_followup()
        with self.assertRaises(ValidationError):
            followups.create(values)
        collection.activity_ids.action_feedback()
        self.assertFalse(collection.has_pending_activity)
        followups.create(values)
        self.assertEqual(collection.followup_count, 2)

    def test_sincronizacion_actualiza_importes_sin_avisos_contables(self):
        invoice = self._new_invoice(overdue=False)
        phrase = "Se actualizaron las aplicaciones contables de la factura."
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
            collection = invoice.cobranza_current_id
            messages = self.env["mail.message"].sudo()
            domain = [
                ("model", "=", collection._name), ("res_id", "=", collection.id),
                ("body", "ilike", phrase),
            ]
            invoice._fdc_sync()
            self.assertEqual(messages.search_count(domain), 0)

            payment = self._pay(invoice, 4000)
            invoice._fdc_sync()
            invoice._fdc_sync()
            self.assertEqual(collection.amount_residual, 6000)
            self.assertEqual(messages.search_count(domain), 0)

            payment.move_id.line_ids.remove_move_reconcile()
            invoice._fdc_sync()
            invoice._fdc_sync()
            self.assertEqual(collection.amount_residual, 10000)
            self.assertEqual(messages.search_count(domain), 0)

    def test_pago_retencion_desde_su_ficha(self):
        invoice = self._new_invoice(overdue=False)
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
        concepts = self.env["fdc.cobranza.concepto"].sudo()
        retention = concepts.create({"move_id": invoice.id, "kind": "retencion", "amount_expected": 100})
        detraction = concepts.create({"move_id": invoice.id, "kind": "detraccion", "amount_expected": 200})
        self.assertTrue(retention.can_register_retention)
        self.assertFalse(detraction.can_register_retention)
        with self.assertRaises(ValidationError):
            detraction.action_register_retention_payment()

        action = retention.action_register_retention_payment()
        wizard_model = self.env[action["res_model"]].sudo().with_context(**action["context"])
        bank = self.company_data["default_journal_bank"].sudo()
        with patch.object(type(wizard_model), "_get_diario_banco_nacion", return_value=bank):
            form = Form(wizard_model)
            self.assertEqual(form.tipo_pago, "retencion")
            self.assertEqual(form.amount, 100)
            form.amount = 101
            wizard = form.save()
            with self.assertRaises(ValidationError):
                wizard.action_create_payments()
            wizard.amount = 40
            wizard.action_create_payments()
            applications = invoice._fdc_applications().values()
            self.assertEqual(sum(event["amount"] for event in applications if event["kind"] == "retencion"), 40)
            next_action = retention.action_register_retention_payment()
            next_wizard = self.env[action["res_model"]].sudo().with_context(**next_action["context"])
            self.assertEqual(Form(next_wizard).amount, 60)

    def test_recepcion_recalcula_solo_el_calendario_de_cobranza(self):
        today = fields.Date.context_today(self.env["account.move"].with_context(tz="America/Lima"))
        issue = today - timedelta(days=40)
        invoice = self.init_invoice("out_invoice", amounts=[10000], taxes=[], invoice_date=issue).sudo()
        invoice.invoice_payment_term_id = self.env["account.payment.term"].create({
            "name": "Dos cuotas",
            "line_ids": [
                Command.create({"value": "percent", "value_amount": 50, "nb_days": 10}),
                Command.create({"value": "percent", "value_amount": 50, "nb_days": 30}),
            ],
        })
        invoice.action_post()
        receivable_lines = invoice.line_ids.filtered(lambda line: line.account_type == "asset_receivable")
        original_due = invoice.invoice_date_due
        original_maturities = receivable_lines.mapped("date_maturity")
        with patch.object(type(invoice), "_fdc_accepted", return_value=True):
            invoice._fdc_sync()
            collection = invoice.cobranza_current_id
            self.assertEqual(collection.reception_state, "red")
            self.assertEqual(collection.collection_due_date, original_due)
            self.assertTrue(collection.is_overdue)
            original_sync_date = invoice.fdc_sync_date

            action = collection.action_reception()
            wizard_model = self.env[action["res_model"]].sudo().with_context(**action["context"])
            yellow = wizard_model.create({"state": "yellow", "missing_documents": "Acta de servicio"})
            yellow.action_apply()
            self.assertEqual(collection.reception_state, "yellow")
            self.assertEqual(collection.reception_missing_documents, "Acta de servicio")
            self.assertEqual(collection.collection_due_date, original_due)
            with self.assertRaises(ValidationError):
                wizard_model.create({"state": "green"}).action_apply()

            conformity = today - timedelta(days=15)
            green = wizard_model.create({"state": "green", "confirmation_date": conformity})
            self.assertEqual(green.payment_term_id, invoice.invoice_payment_term_id)
            self.assertEqual(green.due_date, conformity + timedelta(days=30))
            green.action_apply()
            self.assertEqual(collection.reception_state, "green")
            self.assertEqual(collection.confirmation_date, conformity)
            self.assertEqual(collection.collection_due_date, conformity + timedelta(days=30))
            self.assertFalse(collection.is_overdue)

            dashboard = self.env["fdc.cobranza.dashboard"].sudo().new({
                "company_id": invoice.company_id.id, "currency_id": invoice.currency_id.id,
            })
            self.assertEqual(dashboard.amount_overdue, 5000)
            self.assertEqual(dashboard.amount_future, 5000)
            self.assertEqual(dashboard.bucket_30, 5000)

            green.confirmation_date = today
            green.action_apply()
            self.assertEqual(collection.collection_due_date, today + timedelta(days=30))
            self.assertEqual(invoice.invoice_date_due, original_due)
            self.assertEqual(receivable_lines.mapped("date_maturity"), original_maturities)
            self.assertEqual(invoice.fdc_sync_date, original_sync_date)
            self.assertEqual(invoice.amount_residual, 10000)

    def test_panel_prefiere_dolares_como_moneda_inicial(self):
        self.env.user.sudo().group_ids = [Command.link(self.env.ref("custom_cobranzas_fdc.group_supervisor").id)]
        dashboard = self.env["fdc.cobranza.dashboard"].sudo()
        usd = self.env.ref("base.USD").sudo()
        usd.active = True
        self.assertEqual(dashboard.get_dashboard_data()["currency_id"], usd.id)
        other = self.env.ref("base.EUR").sudo()
        other.active = True
        self.assertEqual(dashboard.get_dashboard_data(currency_id=other.id)["currency_id"], other.id)
