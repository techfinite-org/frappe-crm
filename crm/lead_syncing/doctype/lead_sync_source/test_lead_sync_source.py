# Copyright (c) 2025, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from crm.lead_syncing.doctype.lead_sync_source.facebook import (
	FacebookSyncSource,
	LeadDataBuilder,
)

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []


class TestLeadDataBuilder(IntegrationTestCase):
	"""Unit tests for the LeadDataBuilder class (default CRM field values logic)."""

	def _make_field_data(self, entries: dict) -> list:
		"""Helper: convert {key: value} to Meta lead field_data format."""
		return [{"name": k, "values": [v]} for k, v in entries.items()]

	def test_maps_form_answers_to_crm_fields(self):
		"""Form-submitted answers are mapped to the correct CRM fields."""
		question_map = {"full_name": "first_name", "email_address": "email"}
		builder = LeadDataBuilder(question_map, {})
		field_data = self._make_field_data({"full_name": "Alice", "email_address": "alice@example.com"})

		result = builder.build(field_data, "FORM-001", "LEAD-001")

		self.assertEqual(result["first_name"], "Alice")
		self.assertEqual(result["email"], "alice@example.com")

	def test_defaults_applied_when_no_form_overlap(self):
		"""Configured default values are merged into the lead data."""
		question_map = {"full_name": "first_name"}
		defaults = {"lead_owner": "sales@example.com", "territory": "India"}
		builder = LeadDataBuilder(question_map, defaults)
		field_data = self._make_field_data({"full_name": "Bob"})

		result = builder.build(field_data, "FORM-001", "LEAD-002")

		self.assertEqual(result["first_name"], "Bob")
		self.assertEqual(result["lead_owner"], "sales@example.com")
		self.assertEqual(result["territory"], "India")

	def test_form_submitted_value_wins_over_default(self):
		"""Fill-in-blank: a configured default never overwrites a submitted value."""
		question_map = {"industry": "industry"}
		defaults = {"industry": "Technology"}
		builder = LeadDataBuilder(question_map, defaults)
		field_data = self._make_field_data({"industry": "Healthcare"})  # form says Healthcare

		result = builder.build(field_data, "FORM-001", "LEAD-003")

		# Submitted data wins (spec 1504 AC-5).
		self.assertEqual(result["industry"], "Healthcare")

	def test_default_fills_a_blank_form_value(self):
		"""A form answer submitted empty IS filled from the configured default."""
		question_map = {"industry": "industry"}
		defaults = {"industry": "Technology"}
		builder = LeadDataBuilder(question_map, defaults)
		field_data = self._make_field_data({"industry": ""})  # form left it blank

		result = builder.build(field_data, "FORM-001", "LEAD-006")

		self.assertEqual(result["industry"], "Technology")

	def test_default_fills_a_field_the_form_never_asked(self):
		"""A CRM field the form does not ask about is filled from the default."""
		question_map = {"full_name": "first_name"}
		defaults = {"industry": "Technology"}
		builder = LeadDataBuilder(question_map, defaults)
		field_data = self._make_field_data({"full_name": "Eve"})

		result = builder.build(field_data, "FORM-001", "LEAD-007")

		self.assertEqual(result["first_name"], "Eve")
		self.assertEqual(result["industry"], "Technology")

	def test_system_fields_always_set(self):
		"""source, facebook_lead_id, and facebook_form_id are always injected."""
		builder = LeadDataBuilder({}, {})
		result = builder.build([], "FORM-999", "LEAD-999")

		self.assertEqual(result["source"], "Facebook")
		self.assertEqual(result["facebook_lead_id"], "LEAD-999")
		self.assertEqual(result["facebook_form_id"], "FORM-999")

	def test_unmapped_form_questions_ignored(self):
		"""Form questions without a CRM field mapping are silently ignored."""
		question_map = {"full_name": "first_name"}  # phone_number has no mapping
		builder = LeadDataBuilder(question_map, {})
		field_data = self._make_field_data({"full_name": "Carol", "phone_number": "9999999999"})

		result = builder.build(field_data, "FORM-001", "LEAD-004")

		self.assertIn("first_name", result)
		self.assertNotIn("phone_number", result)

	def test_empty_defaults_do_not_error(self):
		"""Building lead data with no defaults configured does not raise."""
		builder = LeadDataBuilder({"full_name": "first_name"}, {})
		field_data = self._make_field_data({"full_name": "Dave"})

		result = builder.build(field_data, "FORM-001", "LEAD-005")
		self.assertIsInstance(result, dict)


class TestGetFormDefaultValues(IntegrationTestCase):
	"""Integration tests for FacebookSyncSource.get_form_default_values."""

	def test_returns_empty_dict_when_no_defaults_configured(self):
		"""No defaults configured returns an empty mapping."""
		sync = FacebookSyncSource("token", "NONEXISTENT-FORM-ID")
		result = sync.get_form_default_values()
		self.assertEqual(result, {})

	def test_caches_result_on_repeated_calls(self):
		"""get_form_default_values uses an instance cache to avoid extra DB hits."""
		sync = FacebookSyncSource("token", "NONEXISTENT-FORM-ID")
		with patch("frappe.db.get_all", return_value=[]) as mock_get_all:
			sync.get_form_default_values()
			sync.get_form_default_values()
			# DB should only be called once
			mock_get_all.assert_called_once()


class IntegrationTestLeadSyncSource(IntegrationTestCase):
	"""
	Integration tests for LeadSyncSource.
	Use this class for testing interactions between multiple components.
	"""

	pass
