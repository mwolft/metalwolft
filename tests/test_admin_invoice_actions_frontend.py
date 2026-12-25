import re
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
ADMIN_SOURCE = (ROOT_DIR / "src/api/admin.py").read_text(encoding="utf-8")
MODELS_SOURCE = (ROOT_DIR / "src/api/models.py").read_text(encoding="utf-8")


def function_source(name):
    match = re.search(rf"(?m)^(?P<indent> *)def {re.escape(name)}\(", ADMIN_SOURCE)
    if match is None:
        raise AssertionError(f"Missing Flask-Admin action: {name}")
    following = re.search(rf"(?m)^{match.group('indent')}def \w+\(", ADMIN_SOURCE[match.end():])
    return ADMIN_SOURCE[match.start():match.end() + following.start()] if following else ADMIN_SOURCE[match.start():]


def class_source(name):
    start = ADMIN_SOURCE.index(f"class {name}(")
    end = ADMIN_SOURCE.find("\nclass ", start + 1)
    return ADMIN_SOURCE[start:end] if end != -1 else ADMIN_SOURCE[start:]


class AdminInvoiceActionsFrontendSourceTest(unittest.TestCase):
    def test_order_issue_button_is_visible_only_without_invoice(self):
        formatter = function_source("_format_order_invoice_detail")
        view = class_source("OrderAdminView")
        self.assertIn("if invoice:", formatter)
        self.assertIn("Factura emitida:", formatter)
        self.assertIn("Emitir factura", formatter)
        self.assertIn("'invoice_number': _format_order_invoice_detail", view)

    def test_order_issue_posts_empty_body_and_blocks_duplicate_issuance(self):
        formatter = function_source("_format_order_invoice_detail")
        endpoint = function_source("issue_invoice")
        self.assertIn('<form method="post"', formatter)
        self.assertIn('name="csrf_token"', formatter)
        self.assertEqual(formatter.count('<input type="hidden"'), 1)
        self.assertIn("_admin_invoice_action_has_unexpected_payload()", endpoint)
        self.assertIn("issue_invoice_for_order(", endpoint)
        self.assertIn("result.created", endpoint)

    def test_order_issue_confirms_notifies_and_returns_to_details(self):
        formatter = function_source("_format_order_invoice_detail")
        endpoint = function_source("issue_invoice")
        self.assertIn('onsubmit="return confirm(', formatter)
        self.assertIn("flash(_admin_issue_invoice_success_message(result)", endpoint)
        self.assertIn('self.get_url(".details_view"', endpoint)

    def test_invoice_pdf_action_uses_active_endpoint_and_server_regeneration(self):
        formatter = function_source("_format_admin_invoice_pdf_detail")
        endpoint = function_source("generate_pdf")
        view = class_source("InvoiceAdminView")
        self.assertIn('name="csrf_token"', formatter)
        self.assertIn("Regenerar PDF", formatter)
        self.assertIn("Generar PDF", formatter)
        self.assertIn("regenerate = bool(invoice.pdf_path)", endpoint)
        self.assertIn("generate_invoice_pdf(", endpoint)
        self.assertIn("@expose('/generate-pdf/<int:invoice_id>', methods=['POST'])", view)

    def test_accounting_action_is_idempotent_and_uses_empty_form(self):
        formatter = function_source("_format_admin_invoice_accounting_detail")
        endpoint = function_source("record_accounting")
        self.assertIn('name="csrf_token"', formatter)
        self.assertEqual(formatter.count('<input type="hidden"'), 1)
        self.assertIn("if entry:", formatter)
        self.assertIn("existing_entry = _find_invoice_sale_accounting_entry", endpoint)
        self.assertIn("create_accounting_entry(invoice", endpoint)

    def test_email_action_requires_issued_invoice_and_pdf(self):
        formatter = function_source("_format_admin_invoice_email_detail")
        endpoint = function_source("send_invoice_email")
        self.assertIn('name="csrf_token"', formatter)
        self.assertIn("Reenviar factura", formatter)
        self.assertIn("if not invoice.invoice_number or not invoice.issued_at:", endpoint)
        self.assertIn("if not invoice.pdf_path:", endpoint)
        self.assertIn("send_invoice_email_v2(", endpoint)

    def test_invoice_forms_do_not_send_fiscal_or_customer_payloads(self):
        for name in (
            "_format_order_invoice_detail", "_format_admin_invoice_pdf_detail",
            "_format_admin_invoice_accounting_detail", "_format_admin_invoice_email_detail",
        ):
            with self.subTest(name=name):
                form = function_source(name)
                self.assertIn('name="csrf_token"', form)
                for forbidden in ('name="taxable_base"', 'name="recipient"', 'name="invoice_snapshot"'):
                    self.assertNotIn(forbidden, form)
        for name in ("issue_invoice", "send_invoice_email", "record_accounting"):
            self.assertIn("_admin_invoice_action_has_unexpected_payload()", function_source(name))

    def test_invoice_list_shows_status_columns_and_actions(self):
        view = class_source("InvoiceAdminView")
        for expected in ("'pdf_path'", "'accounting_entries'", "'email_status'", "'invoice_type'"):
            self.assertIn(expected, view)
        self.assertIn("'pdf_path': _format_admin_invoice_pdf_detail", view)
        self.assertIn("'accounting_entries': _format_admin_invoice_accounting_detail", view)
        self.assertIn("'email_status': _format_admin_invoice_email_detail", view)

    def test_invoice_details_expose_status_fields_and_manual_actions(self):
        view = class_source("InvoiceAdminView")
        self.assertIn("can_view_details = True", view)
        self.assertIn("can_edit = False", view)
        for expected in ("'invoice_type'", "'email_status'", "'accounting_entries'", "'verifactu_records'"):
            self.assertIn(expected, view)
        self.assertIn("'verifactu_records': _format_admin_invoice_verifactu_detail", view)

    def test_backend_invoice_admin_serialization_exposes_required_fields(self):
        invoice_class = MODELS_SOURCE[MODELS_SOURCE.index("class Invoices(db.Model):"):MODELS_SOURCE.index("class InvoiceFiscalSubmission(db.Model):")]
        block = invoice_class[invoice_class.index("def serialize_admin(self):"):invoice_class.index("def serialize(self):")]
        for expected in (
            '"invoice_type": self.invoice_type',
            '"pdf_available": bool(self.pdf_path)',
            '"invoice_snapshot_schema_version": self.invoice_snapshot_schema_version',
            '"email_status": self.email_status',
            '"email_sent_at": self.email_sent_at.isoformat() if self.email_sent_at else None',
            '"email_attempts": self.email_attempts',
            '"accounting_entry_id": sale_accounting_entry.id if sale_accounting_entry else None',
            '"accounting_entry_status": sale_accounting_entry.status if sale_accounting_entry else None',
        ):
            self.assertIn(expected, block)

    def test_admin_actions_use_bootstrap_status_and_button_styles(self):
        self.assertIn('class="btn btn-success btn-sm"', function_source("_format_order_invoice_detail"))
        self.assertIn('class="btn btn-warning btn-sm"', function_source("_format_admin_invoice_pdf_detail"))
        self.assertIn("_format_admin_accounting_status_label(entry.status)", function_source("_format_admin_invoice_accounting_detail"))
        self.assertIn("_format_admin_invoice_nullable(status)", function_source("_format_admin_invoice_email_detail"))


if __name__ == "__main__":
    unittest.main()
