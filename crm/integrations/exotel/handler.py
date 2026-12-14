import frappe
from frappe.utils import cint
import requests
from frappe import _
from frappe.integrations.utils import create_request_log

from crm.integrations.api import get_contact_by_phone_number

# Endpoints for webhook

# Incoming Call:
# <site>/api/method/crm.integrations.exotel.handler.handle_request?key=<exotel-webhook-verify-token>

# Exotel Reference:
# https://developer.exotel.com/api/
# https://support.exotel.com/support/solutions/articles/48283-working-with-passthru-applet


# Incoming Call
@frappe.whitelist(allow_guest=True)
def handle_request(**kwargs):
	validate_request()
	if not is_integration_enabled():
		return

	request_log = create_request_log(
		kwargs,
		request_description="Exotel Call",
		service_name="Exotel",
		request_headers=frappe.request.headers,
		is_remote_request=1,
	)

	try:
		request_log.status = "Completed"
		exotel_settings = get_exotel_settings()
		if not exotel_settings.enabled:
			return

		call_payload = kwargs

		frappe.publish_realtime("exotel_call", call_payload)
		status = call_payload.get("Status")
		if status == "free":
			return

		if call_log := get_call_log(call_payload):
			update_call_log(call_payload, call_log=call_log)
		else:
			create_call_log(
				call_id=call_payload.get("CallSid"),
				from_number=call_payload.get("CallFrom"),
				to_number=call_payload.get("DialWhomNumber"),
				medium=call_payload.get("To"),
				status=get_call_log_status(call_payload),
				agent=call_payload.get("AgentEmail"),
			)
	except Exception:
		request_log.status = "Failed"
		request_log.error = frappe.get_traceback()
		frappe.db.rollback()
		frappe.log_error(title="Error while creating/updating call record")
		frappe.db.commit()
	finally:
		request_log.save(ignore_permissions=True)
		frappe.db.commit()


# Outgoing Call
@frappe.whitelist()
def make_a_call(to_number: str, from_number: str | None = None, caller_id: str | None = None):
	if not is_integration_enabled():
		frappe.throw(_("Please setup Exotel intergration"), title=_("Integration Not Enabled"))

	endpoint = get_exotel_endpoint("Calls/connect.json?details=true")

	if not from_number:
		from_number = frappe.get_value("CRM Telephony Agent", {"user": frappe.session.user}, "mobile_no")

	if not caller_id:
		caller_id = frappe.get_value("CRM Telephony Agent", {"user": frappe.session.user}, "exotel_number")

	if not caller_id:
		frappe.throw(
			_("You do not have Exotel Number set in your Telephony Agent"), title=_("Exotel Number Missing")
		)

	if caller_id and caller_id not in get_all_exophones():
		frappe.throw(_("Exotel Number {0} is not valid").format(caller_id), title=_("Invalid Exotel Number"))

	if not from_number:
		frappe.throw(
			_("You do not have mobile number set in your Telephony Agent"), title=_("Mobile Number Missing")
		)

	record_call = frappe.db.get_single_value("CRM Exotel Settings", "record_call")

	try:
		response = requests.post(
			endpoint,
			data={
				"From": from_number,
				"To": to_number,
				"CallerId": caller_id,
				"Record": "true" if record_call else "false",
				"StatusCallback": get_status_updater_url(),
				"StatusCallbackEvents[0]": "terminal",
				"StatusCallbackEvents[1]": "answered",
			},
		)
		response.raise_for_status()
	except requests.exceptions.ConnectionError as e:
		frappe.throw(_("Could not reach Exotel API. Check your server\'s internet connection."), title=_("Network Error"))
	except requests.exceptions.HTTPError:
		if exc := response.json().get("RestException"):
			frappe.throw(exc.get("Message"), title=_("Exotel Exception"))
	else:
		res = response.json()
		call_payload = res.get("Call", {})

		create_call_log(
			call_id=call_payload.get("Sid"),
			from_number=call_payload.get("From"),
			to_number=call_payload.get("To"),
			medium=call_payload.get("PhoneNumberSid"),
			call_type="Outgoing",
			agent=frappe.session.user,
		)

	call_details = response.json().get("Call", {})
	call_details["CallSid"] = call_details.get("Sid", "")
	return call_details


def get_exotel_endpoint(action=None, version="v1"):
	settings = get_exotel_settings()
	return "https://{api_key}:{api_token}@{subdomain}/{version}/Accounts/{sid}/{action}".format(
		api_key=settings.api_key,
		api_token=settings.get_password("api_token"),
		subdomain=settings.subdomain,
		version=version,
		sid=settings.account_sid,
		action=action,
	)


def get_all_exophones():
	try:
		endpoint = get_exotel_endpoint("IncomingPhoneNumbers", "v2_beta")
		response = requests.get(endpoint, timeout=5)
		return [phone.get("friendly_name") for phone in response.json().get("incoming_phone_numbers", [])]
	except Exception:
		return []


def get_status_updater_url():
	from frappe.utils.data import get_url

	webhook_verify_token = frappe.db.get_single_value("CRM Exotel Settings", "webhook_verify_token")
	return get_url(f"api/method/crm.integrations.exotel.handler.handle_request?key={webhook_verify_token}")


def get_exotel_settings():
	return frappe.get_single("CRM Exotel Settings")


def validate_request():
	# workaround security since exotel does not support request signature
	# /api/method/<exotel-integration-method>?key=<exotel-webhook=verify-token>
	webhook_verify_token = frappe.db.get_single_value("CRM Exotel Settings", "webhook_verify_token")
	key = frappe.request.args.get("key")
	is_valid = key and key == webhook_verify_token

	if not is_valid:
		frappe.throw(_("Unauthorized request"), exc=frappe.PermissionError)


@frappe.whitelist()
def is_integration_enabled():
	return frappe.db.get_single_value("CRM Exotel Settings", "enabled", True)


# Call Log Functions
def create_call_log(
	call_id,
	from_number,
	to_number,
	medium,
	agent,
	status="Ringing",
	call_type="Incoming",
):
	call_log = frappe.new_doc("CRM Call Log")
	call_log.id = call_id
	call_log.to = to_number
	call_log.medium = medium
	call_log.type = call_type
	call_log.status = status
	call_log.telephony_medium = "Exotel"
	setattr(call_log, "from", from_number)

	if call_type == "Incoming":
		call_log.receiver = agent
	else:
		call_log.caller = agent

	# link call log with lead/deal
	contact_number = from_number if call_type == "Incoming" else to_number
	link(contact_number, call_log)

	call_log.save(ignore_permissions=True)
	frappe.db.commit()
	return call_log


def link(contact_number, call_log):
	contact = get_contact_by_phone_number(contact_number)
	if contact.get("name"):
		doctype = "Contact"
		docname = contact.get("name")
		if contact.get("lead"):
			doctype = "CRM Lead"
			docname = contact.get("lead")
		elif contact.get("deal"):
			doctype = "CRM Deal"
			docname = contact.get("deal")
		call_log.link_with_reference_doc(doctype, docname)


def get_call_log(call_payload):
	call_log_id = call_payload.get("CallSid")
	if frappe.db.exists("CRM Call Log", call_log_id):
		return frappe.get_doc("CRM Call Log", call_log_id)


def get_call_log_status(call_payload, direction="inbound"):
	if direction == "outbound-api" or direction == "outbound-dial":
		status = call_payload.get("Status")
		if status == "completed":
			return "Completed"
		elif status == "in-progress":
			return "In Progress"
		elif status == "busy":
			return "Ringing"
		elif status == "no-answer":
			return "No Answer"
		elif status == "failed":
			return "Failed"

	call_type = call_payload.get("CallType")
	status = call_payload.get("DialCallStatus") or call_payload.get("Status")

	if call_type == "incomplete" and status == "no-answer":
		status = "No Answer"
	elif call_type == "client-hangup" and status == "canceled":
		status = "Canceled"
	elif call_type == "incomplete" and status == "failed":
		status = "Failed"
	elif call_type == "completed":
		status = "Completed"
	elif status == "busy":
		status = "Ringing"

	return status


def update_call_log(call_payload, status="Ringing", call_log=None):
	direction = call_payload.get("Direction")
	call_log = call_log or get_call_log(call_payload)
	status = get_call_log_status(call_payload, direction)
	try:
		if call_log:
			call_log.status = status
			# resetting this because call might be redirected to other number
			call_log.to = call_payload.get("DialWhomNumber") or call_payload.get("To")
			call_log.duration = (
				call_payload.get("DialCallDuration") or call_payload.get("ConversationDuration") or 0
			)

			call_log.recording_url = (
				call_payload.get("RecordingUrl") if call_payload.get("RecordingUrl") else ""
			)

			call_log.start_time = call_payload.get("StartTime")
			call_log.end_time = call_payload.get("EndTime")

			if direction == "incoming" and call_payload.get("AgentEmail"):
				call_log.receiver = call_payload.get("AgentEmail")

			call_log.save(ignore_permissions=True)
			frappe.db.commit()
			return call_log
	except Exception:
		frappe.log_error(title="Error while updating call record")
		frappe.db.commit()

@frappe.whitelist(allow_guest=True)
def inbound_routing(**kwargs):
	"""
	Called by Exotel Connect applet (dynamic Primary URL) when a customer calls
	the Exotel virtual number. Returns JSON telling Exotel which agent(s) to dial.

	Exotel sends: CallSid, From (customer), To (virtual number), Direction, etc.
	"""
	import json
	from frappe.utils import now_datetime, add_days

	caller = kwargs.get("From") or kwargs.get("from") or ""
	# Strip country code prefix if present (Exotel sends 0XXXXXXXXXX or +91XXXXXXXXXX)
	if caller.startswith("+91"):
		caller = caller[3:]
	elif caller.startswith("0") and len(caller) == 11:
		caller = caller[1:]

	settings = get_exotel_settings()
	# Read optional fields with safe fallbacks (fields may not exist in older schema)
	def _safe_get(field, default=None):
		try:
			return frappe.db.get_single_value("CRM Exotel Settings", field)
		except Exception:
			return default

	sticky_days = cint(_safe_get("sticky_agent_duration") or 30)
	enable_sticky = _safe_get("enable_sticky_agent", default=1)
	record_call = _safe_get("record_call", default=0)
	ringing_duration = cint(_safe_get("ringing_duration") or 40)

	agent_numbers = []

	# 1. Sticky agent: find the agent who last spoke to this caller within sticky_days
	if enable_sticky and caller:
		cutoff = add_days(now_datetime(), -sticky_days)
		last_log = frappe.db.get_all(
			"CRM Call Log",
			filters={
				"from": ["like", f"%{caller}%"],
				"creation": [">", cutoff],
			},
			fields=["receiver"],
			order_by="creation desc",
			limit=1,
		)
		if last_log and last_log[0].get("receiver"):
			agent_email = last_log[0]["receiver"]
			mobile = frappe.db.get_value("CRM Telephony Agent", {"user": agent_email}, "mobile_no")
			if mobile:
				agent_numbers.append(mobile)

	# 2. Fall back to all active telephony agents (round-robin: order by last call asc)
	all_agents = frappe.db.get_all(
		"CRM Telephony Agent",
		filters={"default_medium": "Exotel"},
		fields=["mobile_no", "user"],
		order_by="creation asc",
	)
	for agent in all_agents:
		if agent.get("mobile_no") and agent["mobile_no"] not in agent_numbers:
			agent_numbers.append(agent["mobile_no"])

	import json as _json

	# 3. Create / update CRM Call Log for the inbound call
	call_sid = kwargs.get("CallSid") or kwargs.get("callsid") or ""
	call_status = kwargs.get("CallStatus") or kwargs.get("callstatus") or "in-progress"
	dial_whom = kwargs.get("DialWhomNumber") or ""
	terminal_statuses = {"completed", "busy", "no-answer", "failed", "canceled"}
	try:
		_handle_inbound_call_log(
			call_sid=call_sid,
			caller=caller,
			virtual_number=kwargs.get("To", ""),
			agent_numbers=agent_numbers,
			all_agents=all_agents,
			dial_whom=dial_whom,
			call_status=call_status,
			kwargs=kwargs,
		)
	except Exception:
		pass

	# 4. FCM push so Flutter shows incoming call banner
	_notify_agents_of_inbound_call(
		caller, kwargs.get("To", ""),
		frappe.db.get_all("CRM Telephony Agent", filters={"default_medium": "Exotel"}, fields=["user"]),
	)

	payload = {
		"fetch_after_attempt": False,
		"destination": {
			"type": "number",
			"numbers": agent_numbers,
			"strategy": "simultaneous",
		},
		"record": bool(record_call),
		"max_ringing_duration": ringing_duration,
		"max_conversation_duration": 3600,
	}

	# Return raw JSON to Exotel — bypass Frappe's {"message":...} wrapper.
	# DO NOT return payload here: returning a value causes Frappe to re-add
	# the "message" key, which breaks Exotel Connect applet parsing.
	frappe.local.response.clear()
	frappe.local.response.update({
		"http_status_code": 200,
		"fetch_after_attempt": payload["fetch_after_attempt"],
		"destination": payload["destination"],
		"record": payload["record"],
		"max_ringing_duration": payload["max_ringing_duration"],
		"max_conversation_duration": payload["max_conversation_duration"],
	})
	# Debug: log what we returned so we can verify format in web.log
	import frappe as _f
	_f.logger(__name__).info(
		"inbound_routing response: caller=%s numbers=%s", caller, agent_numbers
	)


def _handle_inbound_call_log(call_sid, caller, virtual_number, agent_numbers, all_agents, dial_whom, call_status, kwargs):
	"""Create or update a CRM Call Log for inbound Exotel calls."""
	if not call_sid:
		return

	# Map Exotel status to CRM status
	status_map = {
		"completed": "Completed",
		"in-progress": "In Progress",
		"busy": "Ringing",
		"no-answer": "No Answer",
		"failed": "Failed",
		"canceled": "Canceled",
	}
	crm_status = status_map.get(call_status, "In Progress")

	# Find agent whose number was dialed (if known)
	agent_user = None
	if dial_whom:
		# Strip country code
		dn = dial_whom.lstrip("0+")
		if dn.startswith("91") and len(dn) > 10:
			dn = dn[2:]
		for ag in all_agents:
			mob = (ag.get("mobile_no") or "").lstrip("0+")
			if mob.startswith("91") and len(mob) > 10:
				mob = mob[2:]
			if mob and mob == dn:
				agent_user = ag.get("user")
				break

	if frappe.db.exists("CRM Call Log", call_sid):
		call_log = frappe.get_doc("CRM Call Log", call_sid)
		call_log.status = crm_status
		if agent_user:
			call_log.receiver = agent_user
		duration = kwargs.get("DialCallDuration") or kwargs.get("ConversationDuration") or ""
		if duration:
			try:
				call_log.duration = int(duration)
			except Exception:
				pass
		call_log.save(ignore_permissions=True)
		frappe.db.commit()
	else:
		# Initial creation
		call_log = create_call_log(
			call_id=call_sid,
			from_number=caller,
			to_number=virtual_number,
			medium=virtual_number,
			call_type="Incoming",
			agent=agent_user,
			status=crm_status,
		)
		frappe.db.commit()


def _notify_agents_of_inbound_call(caller, virtual_number, agents):
	"""Notify all Exotel agents of an inbound call via Desk popup + FCM. Best-effort."""
	display = caller if caller else "Unknown"
	for agent in agents:
		user_id = agent.get("user")
		if not user_id:
			continue
		# Frappe Desk notification (bell icon) — uses HTTP polling so it works
		# even without a live SocketIO connection.
		try:
			# Look up the CRM Call Log for this caller so the notification
			# links to it — without document_type/document_name Frappe Desk
			# navigates to /undefined when the user clicks the bell entry.
			call_log_id = frappe.db.get_value(
				"CRM Call Log",
				{"from": ["like", f"%{caller}%"], "type": "Incoming"},
				"name",
				order_by="creation desc",
			)
			notif = frappe.get_doc({
				"doctype": "Notification Log",
				"subject": "Incoming Call from " + display,
				"email_content": "Customer " + display + " is calling " + (virtual_number or ""),
				"type": "Alert",
				"for_user": user_id,
				"from_user": "Administrator",
				"document_type": "CRM Call Log",
				"document_name": call_log_id or "",
			})
			notif.insert(ignore_permissions=True)
			frappe.db.commit()
		except Exception:
			pass

		# Also publish realtime for browsers with working SocketIO
		try:
			frappe.publish_realtime(
				event="exotel_call",
				message={
					"EventType": "Dial",
					"Direction": "incoming",
					"Status": "busy",
					"From": caller,
					"CallFrom": caller,
					"To": virtual_number,
					"AgentEmail": user_id,
				},
				user=user_id,
			)
		except Exception:
			pass
		# FCM push (mobile)
		try:
			from frappe.push_notification import PushNotification
			pn = PushNotification("Default")
			if pn.is_enabled():
				pn.send_notification_to_user(
					user_id=user_id,
					title="Incoming Call",
					body="Call from " + display,
					data={"type": "incoming_call", "from": caller, "caller_id": virtual_number},
				)
		except Exception:
			pass
