from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase

from apps.accounts.models import User
from apps.glucose.models import BloodGlucoseMeasurement, GlucosePreference, GlucoseUnit, MeasurementContext
from apps.glucose.services import convert_glucose_raw, round_glucose_for_display


class AnalyticsTests(TestCase):
    password = "SugarCare!98"

    def setUp(self):
        cache.clear()

    def create_patient(self, email="patient@example.org", *, time_zone="Asia/Hebron"):
        user = User.objects.create_user(email, self.password, is_active=True, time_zone=time_zone)
        resp = self.client.post(
            "/api/auth/login",
            {"email": email, "password": self.password},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        return user, {"Authorization": "Bearer " + resp.json()["access"]}

    def test_unauthenticated_and_unsupported_methods_denied(self):
        self.assertEqual(self.client.get("/api/analytics?start_date=2026-12-01&end_date=2026-12-05").status_code, 401)
        self.assertEqual(
            self.client.get("/api/analytics?start_date=2026-12-01&end_date=2026-12-05", headers={"Authorization": "Bearer bad"}).status_code,
            401,
        )
        _, headers = self.create_patient()
        for method in ("post", "patch", "delete"):
            resp = getattr(self.client, method)("/api/analytics", {}, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 405)

    def test_date_range_validation_and_six_month_boundary(self):
        _, headers = self.create_patient()

        for query, expected_field in (
            ("", "start_date"),
            ("start_date=2026-12-01", "end_date"),
            ("end_date=2026-12-05", "start_date"),
            ("start_date=bad&end_date=2026-12-05", "start_date"),
            ("start_date=2026-12-05&end_date=2026-12-04", "end_date"),
            ("start_date=2026-06-05&end_date=2026-12-06", "end_date"),
            ("start_date=2026-08-31&end_date=2027-03-01", "end_date"),
        ):
            resp = self.client.get(f"/api/analytics?{query}", headers=headers)
            self.assertEqual(resp.status_code, 400, msg=f"Accepted invalid query {query!r}")
            self.assertEqual(resp.json()["code"], "invalid_request")
            self.assertEqual(resp.json()["field"], expected_field)

        # Exact 6-month boundaries and single-day ranges succeed.
        for valid_query in (
            "start_date=2026-06-05&end_date=2026-12-05",
            "start_date=2026-08-31&end_date=2027-02-28",
            "start_date=2026-12-05&end_date=2026-12-05",
        ):
            resp = self.client.get(f"/api/analytics?{valid_query}", headers=headers)
            self.assertEqual(resp.status_code, 200, msg=f"Rejected valid query {valid_query!r}: {resp.content}")

    def test_empty_period_shows_empty_state_with_no_chart_average_or_comparison(self):
        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)
        BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("110.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 11, 1, 10, 0, tzinfo=dt_timezone.utc),
        )

        resp = self.client.get("/api/analytics?start_date=2026-12-01&end_date=2026-12-05", headers=headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["empty_state"])
        self.assertEqual(data["total_readings"], 0)
        self.assertIsNone(data["period_average"])
        self.assertIsNone(data["context_comparisons"])
        self.assertIsNone(data["chart"])
        body_text = resp.content.decode("utf-8").lower()
        for forbidden in ("normal", "abnormal", "safe", "dangerous", "diagnosis", "طبيعي", "خطر", "تشخيص"):
            self.assertNotIn(forbidden, body_text)

    def test_local_date_boundaries_mixed_units_context_comparisons_and_unit_switch(self):
        # Patient in Asia/Hebron (+02:00 in December).
        user, headers = self.create_patient(time_zone="Asia/Hebron")
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)

        # Outside before: 2026-12-04 21:59:59Z => 2026-12-04 23:59:59+02:00 (excluded from 2026-12-05..2026-12-05).
        before_local = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("250.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 21, 59, 59, tzinfo=dt_timezone.utc),
        )
        # Included start boundary: 2026-12-04 22:00:00Z => 2026-12-05 00:00:00+02:00.
        m1 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("5.00"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 22, 0, 0, tzinfo=dt_timezone.utc),
        )
        # Included duplicate in fasting + mixed unit reading in before-meal (leave after-meal empty).
        m2 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("5.00"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 22, 0, 0, tzinfo=dt_timezone.utc),
        )
        m3 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("100.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.BEFORE_MEAL,
            event_time_utc=datetime(2026, 12, 5, 21, 59, 59, tzinfo=dt_timezone.utc),
        )
        # Outside after: 2026-12-05 22:00:00Z => 2026-12-06 00:00:00+02:00.
        after_local = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("300.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=datetime(2026, 12, 5, 22, 0, 0, tzinfo=dt_timezone.utc),
        )

        resp = self.client.get("/api/analytics?start_date=2026-12-05&end_date=2026-12-05", headers=headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        self.assertIsNone(data["empty_state"])
        self.assertEqual(data["time_zone"], "Asia/Hebron")
        self.assertEqual(data["preferred_unit"], GlucoseUnit.MG_DL)
        self.assertEqual(data["total_readings"], 3)

        point_ids = [p["id"] for p in data["chart"]["points"]]
        self.assertEqual(point_ids, [m1.pk, m2.pk, m3.pk])
        self.assertNotIn(before_local.pk, point_ids)
        self.assertNotIn(after_local.pk, point_ids)
        self.assertIn(GlucoseUnit.MG_DL, data["chart"]["y_axis_label"])
        self.assertEqual(data["chart"]["unit"], GlucoseUnit.MG_DL)
        self.assertIn(GlucoseUnit.MG_DL, data["chart"]["text_summary"])

        # Mixed-unit period average without intermediate rounding: (90.091 + 90.091 + 100) / 3 = 93.394 -> 93.
        raw_avg_mgdl = (
            convert_glucose_raw(Decimal("5.00"), GlucoseUnit.MMOL_L, GlucoseUnit.MG_DL) * 2
            + Decimal("100.00")
        ) / Decimal("3")
        self.assertEqual(data["period_average"]["unit"], GlucoseUnit.MG_DL)
        self.assertEqual(data["period_average"]["mean_value"], f"{round_glucose_for_display(raw_avg_mgdl, GlucoseUnit.MG_DL):f}")

        # Context comparisons: fasting=90, before-meal=100, after-meal=empty (no data).
        by_ctx = {row["context"]: row for row in data["context_comparisons"]}
        self.assertEqual(set(by_ctx.keys()), set(MeasurementContext.values))
        self.assertTrue(by_ctx[MeasurementContext.FASTING]["has_data"])
        self.assertEqual(by_ctx[MeasurementContext.FASTING]["mean_value"], "90")
        self.assertEqual(by_ctx[MeasurementContext.FASTING]["unit"], GlucoseUnit.MG_DL)
        self.assertTrue(by_ctx[MeasurementContext.BEFORE_MEAL]["has_data"])
        self.assertEqual(by_ctx[MeasurementContext.BEFORE_MEAL]["mean_value"], "100")
        self.assertFalse(by_ctx[MeasurementContext.AFTER_MEAL]["has_data"])
        self.assertIsNone(by_ctx[MeasurementContext.AFTER_MEAL]["mean_value"])
        self.assertEqual(by_ctx[MeasurementContext.AFTER_MEAL]["empty_message"], "لا توجد بيانات")

        # Switch preferred unit to mmol/L and verify everything updates cleanly without mutating stored values (AC-124).
        self.assertEqual(
            self.client.patch(
                "/api/glucose/preferences",
                {"preferred_unit": GlucoseUnit.MMOL_L},
                content_type="application/json",
                headers=headers,
            ).status_code,
            200,
        )
        mmol_data = self.client.get("/api/analytics?start_date=2026-12-05&end_date=2026-12-05", headers=headers).json()
        self.assertEqual(mmol_data["preferred_unit"], GlucoseUnit.MMOL_L)
        self.assertEqual(mmol_data["chart"]["unit"], GlucoseUnit.MMOL_L)
        self.assertIn(GlucoseUnit.MMOL_L, mmol_data["chart"]["y_axis_label"])
        raw_avg_mmol = (
            Decimal("10.00") + convert_glucose_raw(Decimal("100.00"), GlucoseUnit.MG_DL, GlucoseUnit.MMOL_L)
        ) / Decimal("3")
        self.assertEqual(
            mmol_data["period_average"]["mean_value"],
            f"{round_glucose_for_display(raw_avg_mmol, GlucoseUnit.MMOL_L):f}",
        )
        by_ctx_mmol = {row["context"]: row for row in mmol_data["context_comparisons"]}
        self.assertEqual(by_ctx_mmol[MeasurementContext.FASTING]["mean_value"], "5.0")
        self.assertEqual(by_ctx_mmol[MeasurementContext.BEFORE_MEAL]["mean_value"], "5.5")
        m1.refresh_from_db()
        m3.refresh_from_db()
        self.assertEqual(m1.value, Decimal("5.00"))
        self.assertEqual(m3.entered_unit, GlucoseUnit.MG_DL)

    def test_unset_preferred_unit_and_patient_isolation(self):
        user_a, _ = self.create_patient("a@example.org")
        user_b, headers_b = self.create_patient("b@example.org")
        t_inside = datetime(2026, 12, 5, 10, 0, tzinfo=dt_timezone.utc)

        BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("220.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=t_inside,
        )
        m_b = BloodGlucoseMeasurement.objects.create(
            account=user_b,
            value=Decimal("98.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=t_inside,
        )

        # Unset preferred unit leaves averages/unit null while isolating User A's readings even if account_id is passed.
        resp = self.client.get(
            f"/api/analytics?start_date=2026-12-05&end_date=2026-12-05&account_id={user_a.pk}",
            headers=headers_b,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["preferred_unit"])
        self.assertIsNone(data["period_average"]["mean_value"])
        self.assertEqual([p["id"] for p in data["chart"]["points"]], [m_b.pk])

        # Deleting User B's record leaves an empty period.
        self.assertEqual(self.client.delete(f"/api/glucose/{m_b.pk}", headers=headers_b).status_code, 200)
        after_del = self.client.get("/api/analytics?start_date=2026-12-05&end_date=2026-12-05", headers=headers_b).json()
        self.assertEqual(after_del["total_readings"], 0)
        self.assertIsNone(after_del["chart"])

    def test_openapi_schema_includes_analytics_endpoint(self):
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        path_item = schema["paths"]["/api/analytics"]
        self.assertIn("get", path_item)
        param_names = {p["name"] for p in path_item["get"]["parameters"]}
        self.assertEqual(param_names, {"start_date", "end_date"})
        self.assertNotIn("post", path_item)
