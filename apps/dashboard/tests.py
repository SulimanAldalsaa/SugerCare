from datetime import timedelta, timezone as dt_timezone
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.glucose.models import BloodGlucoseMeasurement, GlucosePreference, GlucoseUnit, MeasurementContext
from apps.glucose.services import convert_glucose_raw, round_glucose_for_display


class DashboardTests(TestCase):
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
        unauth = self.client.get("/api/dashboard")
        self.assertEqual(unauth.status_code, 401)
        self.assertEqual(unauth.json()["code"], "unauthorized")

        bad = self.client.get("/api/dashboard", headers={"Authorization": "Bearer invalid"})
        self.assertEqual(bad.status_code, 401)

        _, headers = self.create_patient()
        for method in ("post", "patch", "delete"):
            resp = getattr(self.client, method)("/api/dashboard", {}, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 405)

    def test_empty_dashboard_state_and_no_clinical_labels(self):
        _, headers = self.create_patient()
        resp = self.client.get("/api/dashboard", headers=headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["preferred_unit"])
        self.assertTrue(data["empty_state"])
        self.assertEqual(data["recent_readings"], [])
        self.assertIsNone(data["summary"])
        body_text = resp.content.decode("utf-8").lower()
        for forbidden in ("normal", "abnormal", "safe", "dangerous", "diagnosis", "طبيعي", "خطر", "تشخيص"):
            self.assertNotIn(forbidden, body_text)

    def test_single_reading_shows_latest_and_mean_omits_trend(self):
        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)
        m = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("105.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=timezone.now() - timedelta(minutes=30),
        )

        resp = self.client.get("/api/dashboard", headers=headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["empty_state"])
        self.assertEqual(len(data["recent_readings"]), 1)
        self.assertEqual(data["summary"]["count"], 1)
        self.assertEqual(data["summary"]["unit"], GlucoseUnit.MG_DL)
        self.assertEqual(data["summary"]["latest_reading"]["id"], m.pk)
        self.assertEqual(data["summary"]["mean_value"], "105")
        self.assertIsNone(data["summary"]["trend"])

    def test_five_newest_tie_breaker_mixed_units_duplicates_and_chronological_trend(self):
        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)
        now = timezone.now().astimezone(dt_timezone.utc)
        t_tie = now - timedelta(hours=5)

        # Six valid readings with a timestamp tie for 5th/6th; higher ID must appear & count in mean (AC-042).
        low_tie = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("300.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=t_tie,
        )
        high_tie = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("100.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=t_tie,
        )
        # Confirmed duplicate readings at same instant/context/value/unit (D-047).
        dup1 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("5.00"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.BEFORE_MEAL,
            event_time_utc=now - timedelta(hours=3),
        )
        dup2 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("5.00"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.BEFORE_MEAL,
            event_time_utc=now - timedelta(hours=3),
        )
        mid = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("120.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=now - timedelta(hours=2),
        )
        newest = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("6.25"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=now - timedelta(hours=1),
        )

        resp = self.client.get("/api/dashboard", headers=headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        recent_ids = [r["id"] for r in data["recent_readings"]]
        self.assertEqual(recent_ids, [newest.pk, mid.pk, dup2.pk, dup1.pk, high_tie.pk])
        self.assertNotIn(low_tie.pk, recent_ids)

        self.assertEqual(data["summary"]["count"], 5)
        self.assertEqual(data["summary"]["unit"], GlucoseUnit.MG_DL)
        self.assertEqual(data["summary"]["latest_reading"]["id"], newest.pk)

        expected_raw_mean = (
            convert_glucose_raw(Decimal("100.00"), GlucoseUnit.MG_DL, GlucoseUnit.MG_DL)
            + convert_glucose_raw(Decimal("5.00"), GlucoseUnit.MMOL_L, GlucoseUnit.MG_DL)
            + convert_glucose_raw(Decimal("5.00"), GlucoseUnit.MMOL_L, GlucoseUnit.MG_DL)
            + convert_glucose_raw(Decimal("120.00"), GlucoseUnit.MG_DL, GlucoseUnit.MG_DL)
            + convert_glucose_raw(Decimal("6.25"), GlucoseUnit.MMOL_L, GlucoseUnit.MG_DL)
        ) / Decimal("5")
        expected_mean = f"{round_glucose_for_display(expected_raw_mean, GlucoseUnit.MG_DL):f}"
        self.assertEqual(data["summary"]["mean_value"], expected_mean)

        # Trend is reverse BRL-103 rank order (chronological oldest -> newest).
        trend_ids = [p["id"] for p in data["summary"]["trend"]]
        self.assertEqual(trend_ids, [high_tie.pk, dup1.pk, dup2.pk, mid.pk, newest.pk])
        self.assertTrue(all(p["display_unit"] == GlucoseUnit.MG_DL for p in data["summary"]["trend"]))

    def test_unit_change_updates_dashboard_without_modifying_stored_records(self):
        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)
        now = timezone.now().astimezone(dt_timezone.utc)
        m1 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("5.25"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.FASTING,
            event_time_utc=now - timedelta(hours=2),
        )
        m2 = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("100.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=now - timedelta(hours=1),
        )

        # Switch preferred unit to mmol/L.
        self.assertEqual(
            self.client.patch(
                "/api/glucose/preferences",
                {"preferred_unit": GlucoseUnit.MMOL_L},
                content_type="application/json",
                headers=headers,
            ).status_code,
            200,
        )

        data = self.client.get("/api/dashboard", headers=headers).json()
        self.assertEqual(data["preferred_unit"], GlucoseUnit.MMOL_L)
        self.assertEqual(data["summary"]["unit"], GlucoseUnit.MMOL_L)
        self.assertEqual([r["display_value"] for r in data["recent_readings"]], ["5.5", "5.3"])
        self.assertEqual([r["value"] for r in data["recent_readings"]], ["100.00", "5.25"])
        self.assertEqual([r["entered_unit"] for r in data["recent_readings"]], [GlucoseUnit.MG_DL, GlucoseUnit.MMOL_L])

        expected_mean = f"{round_glucose_for_display((Decimal('5.25') + convert_glucose_raw(Decimal('100.00'), GlucoseUnit.MG_DL, GlucoseUnit.MMOL_L)) / Decimal('2'), GlucoseUnit.MMOL_L):f}"
        self.assertEqual(data["summary"]["mean_value"], expected_mean)
        m1.refresh_from_db()
        m2.refresh_from_db()
        self.assertEqual(m1.value, Decimal("5.25"))
        self.assertEqual(m2.entered_unit, GlucoseUnit.MG_DL)

    def test_unset_preferred_unit_leaves_unit_and_summary_conversions_unset(self):
        user, headers = self.create_patient()
        BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("110.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=timezone.now() - timedelta(minutes=15),
        )
        data = self.client.get("/api/dashboard", headers=headers).json()
        self.assertIsNone(data["preferred_unit"])
        self.assertIsNone(data["summary"]["unit"])
        self.assertIsNone(data["summary"]["mean_value"])
        self.assertIsNone(data["summary"]["trend"])
        self.assertEqual(data["summary"]["latest_reading"]["value"], "110.00")
        self.assertIsNone(data["summary"]["latest_reading"]["display_value"])

    def test_ownership_isolation_and_deleted_reading_excluded(self):
        user_a, headers_a = self.create_patient("a@example.org")
        user_b, headers_b = self.create_patient("b@example.org")
        GlucosePreference.objects.create(account=user_a, preferred_unit=GlucoseUnit.MG_DL)
        GlucosePreference.objects.create(account=user_b, preferred_unit=GlucoseUnit.MG_DL)
        now = timezone.now().astimezone(dt_timezone.utc)

        BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("210.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=now - timedelta(minutes=20),
        )
        m_b1 = BloodGlucoseMeasurement.objects.create(
            account=user_b,
            value=Decimal("90.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=now - timedelta(minutes=30),
        )
        m_b2 = BloodGlucoseMeasurement.objects.create(
            account=user_b,
            value=Decimal("110.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=now - timedelta(minutes=10),
        )

        # User B passing account_id of User A still sees only User B's data.
        b_data = self.client.get(f"/api/dashboard?account_id={user_a.pk}", headers=headers_b).json()
        self.assertEqual([r["id"] for r in b_data["recent_readings"]], [m_b2.pk, m_b1.pk])
        self.assertEqual(b_data["summary"]["mean_value"], "100")

        # Deleting m_b2 updates User B's dashboard immediately.
        self.assertEqual(self.client.delete(f"/api/glucose/{m_b2.pk}", headers=headers_b).status_code, 200)
        b_after = self.client.get("/api/dashboard", headers=headers_b).json()
        self.assertEqual([r["id"] for r in b_after["recent_readings"]], [m_b1.pk])
        self.assertEqual(b_after["summary"]["mean_value"], "90")
        self.assertIsNone(b_after["summary"]["trend"])

    def test_openapi_schema_includes_dashboard_endpoint(self):
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        path_item = schema["paths"]["/api/dashboard"]
        self.assertIn("get", path_item)
        self.assertNotIn("post", path_item)
        self.assertNotIn("patch", path_item)
        self.assertNotIn("delete", path_item)
