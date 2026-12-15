# Copyright (c) 2025, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils.data import comma_and


class FacebookLeadForm(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		from crm.lead_syncing.doctype.facebook_lead_form_default_value.facebook_lead_form_default_value import (
			FacebookLeadFormDefaultValue,
		)
		from crm.lead_syncing.doctype.facebook_lead_form_question.facebook_lead_form_question import (
			FacebookLeadFormQuestion,
		)

		default_values: DF.Table[FacebookLeadFormDefaultValue]
		form_name: DF.Data | None
		id: DF.Data | None
		page: DF.Link
		questions: DF.Table[FacebookLeadFormQuestion]
	# end: auto-generated types

	def validate(self):
		self.check_mandatory_crm_fields_mapped()
		self.validate_default_values()

	def check_mandatory_crm_fields_mapped(self):
		# right now only first name is mandatory
		# later this can be elaborated to use doctype meta
		mandatory_crm_lead_fields = [{"label": "First Name", "fieldname": "first_name"}]
		mandatory_crm_lead_fieldnames = set(f["fieldname"] for f in mandatory_crm_lead_fields)

		if self.is_new():
			return

		mapped_fields = set(q.mapped_to_crm_field for q in self.questions)
		not_mapped = list(mandatory_crm_lead_fieldnames.difference(mapped_fields))

		if not_mapped:
			not_mapped_labels = [
				f["label"] for f in mandatory_crm_lead_fields if f["fieldname"] in not_mapped
			]
			formatted_fields_list = frappe.bold(comma_and(not_mapped_labels))
			frappe.throw(frappe._("Mandatory field(s) {0} must be mapped").format(formatted_fields_list))

	def validate_default_values(self):
		"""Validate default CRM field values: no duplicates, and link field values must exist."""
		seen_fields = set()
		for row in self.default_values:
			if not row.crm_field:
				continue
			if row.crm_field in seen_fields:
				frappe.throw(
					frappe._("Duplicate default value configured for CRM field: {0}").format(
						frappe.bold(row.crm_field)
					)
				)
			seen_fields.add(row.crm_field)
			_validate_link_field_default_value(row.crm_field, row.value)


def _validate_link_field_default_value(crm_field: str, value: str) -> None:
	"""Raise if a Link-type CRM field's default value does not exist in the linked DocType."""
	crm_lead_meta = frappe.get_meta("CRM Lead")
	field_meta = crm_lead_meta.get_field(crm_field)
	if not field_meta:
		frappe.throw(
			frappe._("CRM field {0} does not exist in CRM Lead").format(frappe.bold(crm_field))
		)
	if field_meta.fieldtype == "Link":
		linked_doctype = field_meta.options
		if not frappe.db.exists(linked_doctype, value):
			frappe.throw(
				frappe._(
					"Default value {0} does not exist in {1} (for CRM field {2})"
				).format(frappe.bold(value), frappe.bold(linked_doctype), frappe.bold(crm_field))
			)
