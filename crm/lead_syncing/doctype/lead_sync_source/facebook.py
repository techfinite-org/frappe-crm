import frappe
from frappe.exceptions import ValidationError
from frappe.integrations.utils import make_get_request

FB_GRAPH_API_BASE = "https://graph.facebook.com"
FB_GRAPH_API_VERSION = "v23.0"


class DuplicateLeadError(ValidationError):
	pass


def get_fb_graph_api_url(endpoint: str) -> str:
	if endpoint.startswith("/"):
		endpoint = endpoint[1:]

	return f"{FB_GRAPH_API_BASE}/{FB_GRAPH_API_VERSION}/{endpoint}"


class LeadDataBuilder:
	"""Builds CRM Lead data from form-submitted values and configured form defaults.

	Defaults are fill-in-blank: a configured default is only used when the
	form submission left that CRM field empty. A value the user actually
	submitted always wins. (Spec: 1504-meta-lead-default-values AC-5.)

	This follows the Builder pattern to separate lead data construction from
	the sync orchestration logic in FacebookSyncSource.
	"""

	def __init__(self, question_to_field_map: dict, form_default_values: dict):
		self._question_to_field_map = question_to_field_map
		self._form_default_values = form_default_values

	def build(self, lead_field_data: list, form_id: str, lead_id: str) -> dict:
		"""Build the final CRM lead data dict.

		Steps:
		  1. Map form-submitted answers to CRM fields via the question mapping.
		  2. Fill any mapped field the submission left empty from the
		     configured form defaults (never overwriting a submitted value).
		  3. Inject system fields (source, facebook_lead_id, facebook_form_id).
		"""
		raw_answers = {item["name"]: item["values"][0] for item in lead_field_data}
		mapped_values = {
			self._question_to_field_map[k]: v
			for k, v in raw_answers.items()
			if k in self._question_to_field_map
		}

		# Fill-in-blank: submitted values are never overwritten.
		for fieldname, value in self._form_default_values.items():
			if mapped_values.get(fieldname) in (None, ""):
				mapped_values[fieldname] = value

		mapped_values.update(
			{
				"source": "Facebook",
				"facebook_lead_id": lead_id,
				"facebook_form_id": form_id,
			}
		)

		return mapped_values


class FacebookSyncSource:
	def __init__(
		self,
		access_token: str,
		form_id: str,
		source_name: str | None = None,
	):
		self.access_token = access_token
		self.form_id = form_id
		self.source_name = source_name
		self.form_questions_mapping = None

	def get_api_url(self, endpoint: str) -> str:
		return get_fb_graph_api_url(endpoint)

	def sync(self):
		leads = self.fetch_leads()
		for lead in leads:
			self.sync_single_lead(lead)
		self.update_last_synced_at()

	def sync_single_lead(self, lead, raise_exception=False):
		question_to_field_map = self.get_form_questions_mapping()
		form_default_values = self.get_form_default_values()

		builder = LeadDataBuilder(question_to_field_map, form_default_values)
		crm_lead_data = builder.build(lead["field_data"], self.form_id, lead["id"])

		try:
			self.validate_duplicate_lead(crm_lead_data, question_to_field_map)
			lead_doc = frappe.get_doc(
				{
					"doctype": "CRM Lead",
					**crm_lead_data,
				}
			).insert(ignore_permissions=True)
		except (frappe.UniqueValidationError, DuplicateLeadError):
			self.create_failure_log(lead, "Duplicate", applied_defaults=form_default_values)
			if raise_exception:
				raise
			return None
		except Exception:
			self.create_failure_log(
				lead,
				traceback=frappe.get_traceback(with_context=True),
				applied_defaults=form_default_values,
			)
			if raise_exception:
				raise
			return None

		# The lead is in the DB at this point, so the success log must not be
		# able to turn it into a reported failure.
		self._safe_create_sync_log(crm_lead_data, form_default_values)
		return lead_doc

	def fetch_leads(self):
		url = self.get_api_url(f"/{self.form_id}/leads")
		params = {
			"access_token": self.access_token,
			"fields": "id,created_time,field_data",
			"limit": 100000,  # TODO: pagination
		}

		filtering = []
		if self.last_synced_at:
			timestamp = frappe.utils.data.get_timestamp(self.last_synced_at)
			filtering.append({"field": "time_created", "operator": "GREATER_THAN", "value": timestamp})
			params["filtering"] = frappe.as_json(filtering)

		return make_get_request(
			url,
			params=params,
		).get("data", [])

	def get_form_questions_mapping(self):
		if self.form_questions_mapping:
			return self.form_questions_mapping

		form_questions = frappe.db.get_all(
			"Facebook Lead Form Question",
			filters={"parent": self.form_id, "parenttype": "Facebook Lead Form"},
			fields=["key", "mapped_to_crm_field"],
		)
		self.form_questions_mapping = {
			q["key"]: q["mapped_to_crm_field"] for q in form_questions if q["mapped_to_crm_field"]
		}

		return self.form_questions_mapping

	def get_form_default_values(self) -> dict:
		"""Return configured default CRM field values for this form, keyed by CRM field name.

		Results are cached per-instance so the DB is queried only once per sync run.
		"""
		if hasattr(self, "_cached_form_default_values"):
			return self._cached_form_default_values

		defaults = frappe.db.get_all(
			"Facebook Lead Form Default Value",
			filters={"parent": self.form_id, "parenttype": "Facebook Lead Form"},
			fields=["crm_field", "value"],
		)
		self._cached_form_default_values = {row["crm_field"]: row["value"] for row in defaults}
		return self._cached_form_default_values

	@property
	def last_synced_at(self):
		return frappe.db.get_value(
			"Lead Sync Source", self.source_name or {"facebook_lead_form": self.form_id}, "last_synced_at"
		)

	def create_failure_log(
		self,
		lead_data: dict | None = None,
		type: str = "Failure",
		traceback: str | None = None,
		applied_defaults: dict | None = None,
	):
		return frappe.get_doc(
			{
				"doctype": "Failed Lead Sync Log",
				"type": type,
				"lead_data": frappe.as_json(lead_data),
				"source": self.get_source_name(),
				"meta_form": self.form_id,
				"applied_defaults": frappe.as_json(applied_defaults) if applied_defaults else None,
				"traceback": traceback,
			}
		).insert(ignore_permissions=True)

	def create_sync_log(self, lead_data: dict, applied_defaults: dict) -> None:
		"""Log a successful lead sync, capturing the meta form, mapped values, and applied defaults."""
		frappe.get_doc(
			{
				"doctype": "Failed Lead Sync Log",
				"type": "Synced",
				"lead_data": frappe.as_json(lead_data),
				"source": self.get_source_name(),
				"meta_form": self.form_id,
				"applied_defaults": frappe.as_json(applied_defaults) if applied_defaults else None,
			}
		).insert(ignore_permissions=True)

	def _safe_create_sync_log(self, lead_data: dict, applied_defaults: dict) -> None:
		"""Best-effort success log: a logging failure must not fail the sync."""
		try:
			self.create_sync_log(lead_data, applied_defaults)
		except Exception:
			frappe.log_error(
				frappe.get_traceback(with_context=True),
				f"lead sync success log failed for form {self.form_id}",
			)

	def update_last_synced_at(self):
		frappe.db.set_value(
			"Lead Sync Source",
			self.source_name or {"facebook_lead_form": self.form_id},
			"last_synced_at",
			frappe.utils.now(),
		)

	def get_source_name(self):
		if self.source_name:
			return self.source_name

		return frappe.db.get_value("Lead Sync Source", {"facebook_lead_form": self.form_id}, "name")

	def validate_duplicate_lead(self, lead_data: dict, field_mapping: dict):
		validation_filters = {crm_field: lead_data[crm_field] for crm_field in field_mapping.values()}
		validation_filters["facebook_form_id"] = lead_data["facebook_form_id"]  # only for this campaign
		if frappe.db.exists("CRM Lead", validation_filters):
			raise DuplicateLeadError


@frappe.whitelist()
def fetch_and_store_pages_from_facebook(access_token: str) -> list[dict]:
	if not access_token:
		frappe.throw(frappe._("Access token is required"))

	account_details = get_fb_account_details(access_token)
	if not account_details.get("id"):
		frappe.throw(frappe._("Invalid access token provided for Facebook."))

	url = get_fb_graph_api_url("/me/accounts")
	pages = make_get_request(url, params={"access_token": access_token}).get("data", [])
	for page in pages:
		page_id = page["id"]
		already_synced = frappe.db.exists("Facebook Page", page_id)
		if not already_synced:
			create_facebook_page_in_db(page, account_details)
		forms = fetch_and_store_leadgen_forms_from_facebook(page_id, page["access_token"])
		page["forms"] = forms

	return pages


def get_fb_account_details(access_token: str) -> dict:
	url = get_fb_graph_api_url("me")
	try:
		response = make_get_request(url, params={"access_token": access_token})
	except Exception as _:
		frappe.throw(frappe._("Please check your access token"))
	return response


def create_facebook_page_in_db(page: dict, account_details: dict) -> None:
	frappe.get_doc(
		{
			"doctype": "Facebook Page",
			"page_name": page["name"],
			"id": page["id"],
			"category": page["category"],
			"access_token": page["access_token"],
			"account_id": account_details["id"],
		}
	).insert(ignore_permissions=True)


def fetch_and_store_leadgen_forms_from_facebook(page_id: str, page_access_token: str) -> list[dict]:
	fields = "id,name,questions"
	url = get_fb_graph_api_url(f"/{page_id}/leadgen_forms")
	forms = make_get_request(
		url,
		params={
			"access_token": page_access_token,
			"fields": fields,
			"limit": 15000,
		},
	).get("data", [])
	for form in forms:
		form_id = form["id"]
		already_synced = frappe.db.exists("Facebook Lead Form", form_id)
		if already_synced:
			continue
		create_facebook_lead_form_in_db(form, page_id)

	return forms


def create_facebook_lead_form_in_db(form: dict, page_id: str) -> None:
	form_doc = frappe.get_doc(
		{
			"doctype": "Facebook Lead Form",
			"form_name": form["name"],
			"id": form["id"],
			"page": page_id,
			"questions": form["questions"],
		}
	)
	form_doc.insert(ignore_permissions=True)


@frappe.whitelist()
def get_pages_with_forms() -> list[dict]:
	pages = frappe.db.get_all("Facebook Page", fields=["id", "name"])
	for page in pages:
		forms = frappe.db.get_all("Facebook Lead Form", filters={"page": page["id"]}, fields=["id", "name"])
		page["forms"] = forms
	return pages
