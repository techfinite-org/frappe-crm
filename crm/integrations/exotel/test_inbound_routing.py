"""Unit and regression tests for crm.integrations.exotel.handler (inbound routing).

Covers:
  - _normalise_phone
  - inbound_routing: sticky-agent path, all-agents fallback, FCM notify trigger
  - _handle_inbound_call_log: create vs update paths

Run with:
    cd /home/developer/sleepqure-dev
    bench run-tests --app frappe-crm --module crm.integrations.exotel.test_inbound_routing
"""

import unittest
from unittest.mock import MagicMock, patch, call

MODULE = "crm.integrations.exotel.handler"


# ---------------------------------------------------------------------------
# _normalise_phone — pure-ish helper
# ---------------------------------------------------------------------------

class TestNormalisePhone(unittest.TestCase):
    def _fn(self, number):
        with patch(f"{MODULE}.frappe"):
            from crm.integrations.exotel.handler import _normalise_phone
            return _normalise_phone(number)

    def test_strips_plus91_prefix(self):
        result = self._fn("+919876543210")
        # Should be digits only or E.164 canonical — either way does not start with '+'
        self.assertNotIn("+", result)

    def test_handles_empty_string(self):
        result = self._fn("")
        self.assertEqual(result, "")

    def test_handles_none(self):
        result = self._fn(None)
        self.assertEqual(result, "")

    def test_preserves_local_ten_digit(self):
        result = self._fn("9876543210")
        self.assertIn("9876543210", result)


# ---------------------------------------------------------------------------
# inbound_routing — sticky agent path
# ---------------------------------------------------------------------------

def _make_frappe_mock(
    sticky_days=30,
    enable_sticky=1,
    record_call=0,
    ringing_duration=40,
    sticky_log=None,     # list of dicts returned by get_all for sticky lookup
    all_agents=None,     # list of dicts returned by get_all for agents
):
    """Return a configured frappe mock for inbound_routing tests."""
    mock = MagicMock()

    mock.db.get_single_value.side_effect = lambda doctype, field: {
        "sticky_agent_duration": sticky_days,
        "enable_sticky_agent": enable_sticky,
        "record_call": record_call,
        "ringing_duration": ringing_duration,
    }.get(field)

    all_agents = all_agents or []
    sticky_log = sticky_log or []

    # get_all calls: first call is sticky lookup, subsequent calls return agents
    sticky_agents = [{"user": a["user"]} for a in all_agents]
    mock.db.get_all.side_effect = [sticky_log, all_agents, sticky_agents]

    mock.db.get_value.side_effect = lambda doctype, filters, field: (
        all_agents[0].get("mobile_no") if all_agents else None
    )
    mock.db.exists.return_value = False
    mock.local = MagicMock()
    mock.local.response = MagicMock()

    return mock


class TestInboundRoutingSticky(unittest.TestCase):
    def test_sticky_agent_placed_first_in_numbers(self):
        sticky_mobile = "+910000000001"
        all_agents_mobile = "+910000000002"

        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days") as mock_add_days, \
             patch(f"{MODULE}.now_datetime") as mock_now, \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call"):

            mock_now.return_value = "2026-01-01 00:00:00"
            mock_add_days.return_value = "2025-12-02 00:00:00"

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 1,
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            mock_frappe.db.get_all.side_effect = [
                # sticky lookup → found
                [{"receiver": "agent1@example.com"}],
                # all agents fallback
                [{"mobile_no": all_agents_mobile, "user": "agent2@example.com"}],
                # FCM notify agents
                [{"user": "agent2@example.com"}],
            ]
            mock_frappe.db.get_value.return_value = sticky_mobile
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(
                CallSid="CALL001",
                From="+919876543210",
                To="+912345678901",
                CallStatus="in-progress",
            )

            numbers = mock_frappe.local.response["destination"]["numbers"]
            self.assertEqual(numbers[0], sticky_mobile)
            self.assertIn(all_agents_mobile, numbers)

    def test_no_sticky_match_uses_all_agents(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days"), \
             patch(f"{MODULE}.now_datetime"), \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call"):

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 1,
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            mock_frappe.db.get_all.side_effect = [
                [],  # sticky lookup → empty
                [{"mobile_no": "+910000000002", "user": "agent2@example.com"}],
                [{"user": "agent2@example.com"}],
            ]
            mock_frappe.db.get_value.return_value = None
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(
                CallSid="CALL002",
                From="+919876543211",
                To="+912345678901",
                CallStatus="in-progress",
            )

            numbers = mock_frappe.local.response["destination"]["numbers"]
            self.assertIn("+910000000002", numbers)

    def test_sticky_disabled_skips_sticky_lookup(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days"), \
             patch(f"{MODULE}.now_datetime"), \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call"):

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 0,  # disabled
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            mock_frappe.db.get_all.side_effect = [
                [{"mobile_no": "+910000000002", "user": "agent2@example.com"}],
                [{"user": "agent2@example.com"}],
            ]
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(
                CallSid="CALL003",
                From="+919876543212",
                To="+912345678901",
                CallStatus="in-progress",
            )

            # With sticky disabled, only one get_all for agents (not two for sticky+agents)
            self.assertEqual(mock_frappe.db.get_all.call_count, 2)

    def test_fcm_notify_called_for_all_exotel_agents(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days"), \
             patch(f"{MODULE}.now_datetime"), \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call") as mock_notify:

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 0,
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            agents = [
                {"mobile_no": "+910000000003", "user": "agent3@example.com"},
                {"mobile_no": "+910000000004", "user": "agent4@example.com"},
            ]
            mock_frappe.db.get_all.side_effect = [
                agents,
                [{"user": a["user"]} for a in agents],
            ]
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(CallSid="CALL004", From="+919876543213", To="+912345678901")

            mock_notify.assert_called_once()

    def test_response_uses_simultaneous_strategy(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days"), \
             patch(f"{MODULE}.now_datetime"), \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call"):

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 0,
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            mock_frappe.db.get_all.side_effect = [
                [{"mobile_no": "+910000000005", "user": "agent5@example.com"}],
                [{"user": "agent5@example.com"}],
            ]
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(CallSid="CALL005", From="+919876543214", To="+912345678901")

            dest = mock_frappe.local.response["destination"]
            self.assertEqual(dest["strategy"], "simultaneous")

    def test_response_does_not_have_message_wrapper(self):
        """Exotel breaks if Frappe wraps response in {'message': ...}."""
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days"), \
             patch(f"{MODULE}.now_datetime"), \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call"):

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 0,
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            mock_frappe.db.get_all.side_effect = [
                [{"mobile_no": "+910000000006", "user": "agent6@example.com"}],
                [{"user": "agent6@example.com"}],
            ]
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(CallSid="CALL006", From="+919876543215", To="+912345678901")

            # The raw response dict must NOT contain a 'message' key
            self.assertNotIn("message", mock_frappe.local.response)


# ---------------------------------------------------------------------------
# _handle_inbound_call_log
# ---------------------------------------------------------------------------

class TestHandleInboundCallLog(unittest.TestCase):
    def _base_mock(self):
        mock = MagicMock()
        mock.db.exists.return_value = False
        return mock

    def test_no_call_sid_returns_early(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.get_call_log_status"), \
             patch(f"{MODULE}.create_call_log") as mock_create:

            from crm.integrations.exotel.handler import _handle_inbound_call_log
            _handle_inbound_call_log(
                call_sid="",
                caller="+919876543210",
                virtual_number="+912345678901",
                agent_numbers=[],
                all_agents=[],
                dial_whom="",
                call_status="in-progress",
                kwargs={},
            )
            mock_create.assert_not_called()

    def test_creates_new_call_log_when_not_exists(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.get_call_log_status", return_value="In Progress"), \
             patch(f"{MODULE}.create_call_log") as mock_create:

            mock_frappe.db.exists.return_value = False

            from crm.integrations.exotel.handler import _handle_inbound_call_log
            _handle_inbound_call_log(
                call_sid="CALL-NEW",
                caller="+919876543210",
                virtual_number="+912345678901",
                agent_numbers=[],
                all_agents=[],
                dial_whom="",
                call_status="in-progress",
                kwargs={},
            )
            mock_create.assert_called_once()
            args = mock_create.call_args
            self.assertEqual(args.kwargs.get("call_id") or args[1].get("call_id"), "CALL-NEW")

    def test_updates_existing_call_log_when_exists(self):
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.get_call_log_status", return_value="Completed"), \
             patch(f"{MODULE}.create_call_log") as mock_create:

            mock_frappe.db.exists.return_value = True
            mock_doc = MagicMock()
            mock_frappe.get_doc.return_value = mock_doc

            from crm.integrations.exotel.handler import _handle_inbound_call_log
            _handle_inbound_call_log(
                call_sid="CALL-EXIST",
                caller="+919876543210",
                virtual_number="+912345678901",
                agent_numbers=[],
                all_agents=[],
                dial_whom="",
                call_status="completed",
                kwargs={"DialCallDuration": "120"},
            )

            mock_create.assert_not_called()
            mock_doc.save.assert_called_once_with(ignore_permissions=True)
            self.assertEqual(mock_doc.duration, 120)


# ---------------------------------------------------------------------------
# Regression
# ---------------------------------------------------------------------------

class TestInboundRegressions(unittest.TestCase):
    def test_duplicate_numbers_not_added_twice(self):
        """If sticky agent is already in all_agents list, the number must appear only once."""
        with patch(f"{MODULE}.frappe") as mock_frappe, \
             patch(f"{MODULE}.add_days"), \
             patch(f"{MODULE}.now_datetime"), \
             patch(f"{MODULE}.cint", side_effect=int), \
             patch(f"{MODULE}._handle_inbound_call_log"), \
             patch(f"{MODULE}._notify_agents_of_inbound_call"):

            mock_frappe.db.get_single_value.side_effect = lambda doctype, field: {
                "sticky_agent_duration": 30,
                "enable_sticky_agent": 1,
                "record_call": 0,
                "ringing_duration": 40,
            }.get(field)

            shared_mobile = "+910000000007"
            mock_frappe.db.get_all.side_effect = [
                [{"receiver": "agent7@example.com"}],  # sticky match
                [{"mobile_no": shared_mobile, "user": "agent7@example.com"}],  # all agents has same
                [{"user": "agent7@example.com"}],
            ]
            mock_frappe.db.get_value.return_value = shared_mobile
            mock_frappe.db.exists.return_value = False
            mock_frappe.local = MagicMock()
            mock_frappe.local.response = {}

            from crm.integrations.exotel.handler import inbound_routing
            inbound_routing(CallSid="CALL007", From="+919876543216", To="+912345678901")

            numbers = mock_frappe.local.response["destination"]["numbers"]
            self.assertEqual(numbers.count(shared_mobile), 1)


if __name__ == "__main__":
    unittest.main()
