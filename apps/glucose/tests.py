import re
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User

from .models import BloodGlucoseMeasurement, GlucosePreference, GlucoseUnit, MeasurementContext
from .services import convert_glucose_raw


class GlucoseTests(TestCase):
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

    def otp_from_last_mail(self):
        return re.search(r"[0-9]{6}", mail.outbox[-1].body).group()

    def test_unauthenticated_access_denied(self):
        for method, path in (
            ("get", "/api/glucose"),
            ("post", "/api/glucose"),
            ("get", "/api/glucose/preferences"),
            ("patch", "/api/glucose/preferences"),
            ("get", "/api/glucose/1"),
            ("patch", "/api/glucose/1"),
            ("delete", "/api/glucose/1"),
        ):
            resp = getattr(self.client, method)(path, {}, content_type="application/json")
            self.assertEqual(resp.status_code, 401, msg=f"{method} {path} returned {resp.status_code}")

    def test_preferred_unit_unset_selection_change_and_invalid_rejected(self):
        user, headers = self.create_patient()
        self.assertFalse(GlucosePreference.objects.exists())

        pref_resp = self.client.get("/api/glucose/preferences", headers=headers)
        self.assertEqual(pref_resp.status_code, 200)
        self.assertIsNone(pref_resp.json()["preferred_unit"])

        empty_list = self.client.get("/api/glucose", headers=headers)
        self.assertEqual(empty_list.status_code, 200)
        self.assertIsNone(empty_list.json()["preferred_unit"])
        self.assertEqual(empty_list.json()["results"], [])

        # Missing or unsupported unit rejected with Arabic field error.
        for bad in ({}, {"preferred_unit": ""}, {"preferred_unit": None}, {"preferred_unit": "g/L"}, {"preferred_unit": True}):
            resp = self.client.patch("/api/glucose/preferences", bad, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["field"], "preferred_unit")
        self.assertFalse(GlucosePreference.objects.exists())

        # Create a reading before setting preference; stored values remain intact.
        event_iso = (timezone.now() - timedelta(hours=1)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        created = self.client.post(
            "/api/glucose",
            {"value": 5.25, "entered_unit": GlucoseUnit.MMOL_L, "context": MeasurementContext.FASTING, "event_time": event_iso},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(created.status_code, 201)
        self.assertIsNone(created.json()["measurement"]["display_value"])
        self.assertIsNone(created.json()["measurement"]["display_unit"])

        # Select mmol/L.
        set_mmol = self.client.patch(
            "/api/glucose/preferences",
            {"preferred_unit": GlucoseUnit.MMOL_L},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(set_mmol.status_code, 200)
        self.assertEqual(set_mmol.json()["preferred_unit"], GlucoseUnit.MMOL_L)

        # Invalid update preserves previous preference.
        self.assertEqual(
            self.client.patch(
                "/api/glucose/preferences",
                {"preferred_unit": "bad"},
                content_type="application/json",
                headers=headers,
            ).status_code,
            400,
        )
        self.assertEqual(GlucosePreference.objects.get(account=user).preferred_unit, GlucoseUnit.MMOL_L)

        # Change preference to mg/dL without changing stored value or entered unit.
        self.assertEqual(
            self.client.patch(
                "/api/glucose/preferences",
                {"preferred_unit": GlucoseUnit.MG_DL},
                content_type="application/json",
                headers=headers,
            ).status_code,
            200,
        )
        item = self.client.get("/api/glucose", headers=headers).json()["results"][0]
        self.assertEqual(item["value"], "5.25")
        self.assertEqual(item["entered_unit"], GlucoseUnit.MMOL_L)
        self.assertEqual(item["display_unit"], GlucoseUnit.MG_DL)
        self.assertEqual(item["display_value"], "95")

    def test_conversion_accuracy_and_half_up_rounding(self):
        self.assertEqual(convert_glucose_raw(Decimal("5.0"), GlucoseUnit.MMOL_L, GlucoseUnit.MG_DL), Decimal("90.0910"))
        self.assertAlmostEqual(float(convert_glucose_raw(Decimal("100"), GlucoseUnit.MG_DL, GlucoseUnit.MMOL_L)), 5.54994, places=4)

        _, headers = self.create_patient()
        t1 = (timezone.now() - timedelta(hours=3)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        t2 = (timezone.now() - timedelta(hours=2)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        t3 = (timezone.now() - timedelta(hours=1)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")

        self.client.post(
            "/api/glucose",
            {"value": "5.0", "entered_unit": GlucoseUnit.MMOL_L, "context": MeasurementContext.FASTING, "event_time": t1},
            content_type="application/json",
            headers=headers,
        )
        self.client.post(
            "/api/glucose",
            {"value": 100, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.BEFORE_MEAL, "event_time": t2},
            content_type="application/json",
            headers=headers,
        )
        self.client.post(
            "/api/glucose",
            {"value": 5.25, "entered_unit": GlucoseUnit.MMOL_L, "context": MeasurementContext.AFTER_MEAL, "event_time": t3},
            content_type="application/json",
            headers=headers,
        )

        # Display in mmol/L: 5.25 -> 5.3, 100 mg/dL -> 5.5, 5.0 -> 5.0.
        self.client.patch("/api/glucose/preferences", {"preferred_unit": GlucoseUnit.MMOL_L}, content_type="application/json", headers=headers)
        results_mmol = self.client.get("/api/glucose", headers=headers).json()["results"]
        self.assertEqual([r["display_value"] for r in results_mmol], ["5.3", "5.5", "5.0"])
        self.assertEqual(results_mmol[0]["value"], "5.25")
        self.assertEqual(results_mmol[0]["entered_unit"], GlucoseUnit.MMOL_L)

        # Display in mg/dL: 5.25 -> 95, 100 -> 100, 5.0 -> 90.
        self.client.patch("/api/glucose/preferences", {"preferred_unit": GlucoseUnit.MG_DL}, content_type="application/json", headers=headers)
        results_mgdl = self.client.get("/api/glucose", headers=headers).json()["results"]
        self.assertEqual([r["display_value"] for r in results_mgdl], ["95", "100", "90"])

    def test_value_context_unit_validation_and_boundaries(self):
        _, headers = self.create_patient()
        valid_time = (timezone.now() - timedelta(minutes=10)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")

        # Min and max inclusive boundaries succeed.
        for val in (0.01, 9999.99):
            resp = self.client.post(
                "/api/glucose",
                {"value": val, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, "event_time": valid_time},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 201)

        invalid_values = (0, -5, -0.01, 10000.00, 120.123, "120.120", "abc", True, "NaN", "Infinity", None, "")
        for val in invalid_values:
            resp = self.client.post(
                "/api/glucose",
                {"value": val, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, "event_time": valid_time},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400, msg=f"Accepted invalid value {val!r}")
            self.assertEqual(resp.json()["field"], "value")

        for bad_unit in ("mg/dl", "mmol", "", None, 123, True):
            resp = self.client.post(
                "/api/glucose",
                {"value": 100, "entered_unit": bad_unit, "context": MeasurementContext.FASTING, "event_time": valid_time},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["field"], "entered_unit")

        for bad_ctx in ("bedtime", "random", "", None, True):
            resp = self.client.post(
                "/api/glucose",
                {"value": 100, "entered_unit": GlucoseUnit.MG_DL, "context": bad_ctx, "event_time": valid_time},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["field"], "context")

        self.assertEqual(self.client.post("/api/glucose", "{", content_type="application/json", headers=headers).status_code, 400)
        self.assertEqual(self.client.post("/api/glucose", "[]", content_type="application/json", headers=headers).status_code, 400)

    def test_timezone_utc_storage_local_display_and_dst_handling(self):
        user, headers = self.create_patient(time_zone="America/New_York")

        # Skipped spring-forward DST wall time (2026-03-08 02:30 in America/New_York).
        for payload in (
            {"event_time": "2026-03-08T02:30:00"},
            {"event_time": "2026-03-08T02:30:00-05:00"},
            {"event_time": "2026-03-08T02:30:00-04:00"},
        ):
            resp = self.client.post(
                "/api/glucose",
                {"value": 110, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, **payload},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400, msg=f"Accepted skipped time {payload!r}")
            self.assertEqual(resp.json()["field"], "event_time")

        # Repeated fall-back DST time (2026-11-01 01:30 in America/New_York) requires offset choice.
        ambiguous = self.client.post(
            "/api/glucose",
            {"value": 110, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, "event_time": "2026-11-01T01:30:00"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(ambiguous.status_code, 400)
        self.assertEqual(ambiguous.json()["field"], "event_time")

        # Invalid offset or boolean fold rejected.
        self.assertEqual(
            self.client.post(
                "/api/glucose",
                {
                    "value": 110,
                    "entered_unit": GlucoseUnit.MG_DL,
                    "context": MeasurementContext.FASTING,
                    "event_time": "2026-11-01T01:30:00",
                    "utc_offset": "+02:00",
                },
                content_type="application/json",
                headers=headers,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/glucose",
                {
                    "value": 110,
                    "entered_unit": GlucoseUnit.MG_DL,
                    "context": MeasurementContext.FASTING,
                    "event_time": "2026-11-01T01:30:00",
                    "fold": True,
                },
                content_type="application/json",
                headers=headers,
            ).status_code,
            400,
        )

        # Choosing -04:00 and -05:00 stores exact distinct UTC instants.
        first_fold = self.client.post(
            "/api/glucose",
            {
                "value": 110,
                "entered_unit": GlucoseUnit.MG_DL,
                "context": MeasurementContext.FASTING,
                "event_time": "2026-11-01T01:30:00",
                "utc_offset": "-04:00",
            },
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(first_fold.status_code, 201)
        self.assertEqual(first_fold.json()["measurement"]["event_time_utc"], "2026-11-01T05:30:00Z")
        self.assertEqual(first_fold.json()["measurement"]["event_time_local"], "2026-11-01T01:30:00-04:00")

        second_fold = self.client.post(
            "/api/glucose",
            {
                "value": 115,
                "entered_unit": GlucoseUnit.MG_DL,
                "context": MeasurementContext.FASTING,
                "event_time": "2026-11-01T01:30:00",
                "fold": 1,
            },
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(second_fold.status_code, 201)
        self.assertEqual(second_fold.json()["measurement"]["event_time_utc"], "2026-11-01T06:30:00Z")
        self.assertEqual(second_fold.json()["measurement"]["event_time_local"], "2026-11-01T01:30:00-05:00")

        # Changing patient's time_zone updates local display without changing stored UTC.
        self.client.patch("/api/account/preferences", {"time_zone": "Asia/Hebron"}, content_type="application/json", headers=headers)
        detail = self.client.get(f"/api/glucose/{first_fold.json()['measurement']['id']}", headers=headers).json()["measurement"]
        self.assertEqual(detail["event_time_utc"], "2026-11-01T05:30:00Z")
        self.assertEqual(detail["event_time_local"], "2026-11-01T07:30:00+02:00")
        self.assertEqual(detail["time_zone"], "Asia/Hebron")

        # Future and malformed timestamps rejected.
        future_iso = (timezone.now() + timedelta(minutes=10)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        for bad_time in (future_iso, "2026-12-05", "not-a-timestamp", ""):
            resp = self.client.post(
                "/api/glucose",
                {"value": 110, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, "event_time": bad_time},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["field"], "event_time")

    def test_duplicate_detection_and_confirmation_on_create_and_edit(self):
        _, headers = self.create_patient()
        event_iso = (timezone.now() - timedelta(hours=1)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        base_payload = {
            "value": 120,
            "entered_unit": GlucoseUnit.MG_DL,
            "context": MeasurementContext.FASTING,
            "event_time": event_iso,
        }

        first = self.client.post("/api/glucose", base_payload, content_type="application/json", headers=headers)
        self.assertEqual(first.status_code, 201)

        # Unconfirmed duplicate warns with 409 without saving.
        warn = self.client.post("/api/glucose", base_payload, content_type="application/json", headers=headers)
        self.assertEqual(warn.status_code, 409)
        self.assertEqual(warn.json()["code"], "duplicate_reading")
        self.assertEqual(BloodGlucoseMeasurement.objects.count(), 1)

        # Confirmed duplicate saves.
        confirmed = self.client.post(
            "/api/glucose",
            {**base_payload, "confirm_duplicate": True},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(confirmed.status_code, 201)
        self.assertEqual(BloodGlucoseMeasurement.objects.count(), 2)

        # Different entered unit at same instant/context is not compared as duplicate.
        diff_unit = self.client.post(
            "/api/glucose",
            {"value": 6.66, "entered_unit": GlucoseUnit.MMOL_L, "context": MeasurementContext.FASTING, "event_time": event_iso},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(diff_unit.status_code, 201)
        diff_id = diff_unit.json()["measurement"]["id"]

        # Editing record into an exact match warns unless confirmed, and invalid edit preserves original.
        edit_warn = self.client.patch(
            f"/api/glucose/{diff_id}",
            {"value": 120, "entered_unit": GlucoseUnit.MG_DL},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(edit_warn.status_code, 409)
        self.assertEqual(BloodGlucoseMeasurement.objects.get(pk=diff_id).value, Decimal("6.66"))

        edit_bad = self.client.patch(f"/api/glucose/{diff_id}", {"value": -10}, content_type="application/json", headers=headers)
        self.assertEqual(edit_bad.status_code, 400)
        self.assertEqual(BloodGlucoseMeasurement.objects.get(pk=diff_id).value, Decimal("6.66"))

        edit_confirmed = self.client.patch(
            f"/api/glucose/{diff_id}",
            {"value": 120, "entered_unit": GlucoseUnit.MG_DL, "confirm_duplicate": True},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(edit_confirmed.status_code, 200)
        self.assertEqual(BloodGlucoseMeasurement.objects.get(pk=diff_id).value, Decimal("120.00"))

    def test_pagination_ordering_and_deletion(self):
        user, headers = self.create_patient()
        base_time = timezone.now() - timedelta(days=5)
        rows = [
            BloodGlucoseMeasurement(
                account=user,
                value=Decimal("100.00") + idx,
                entered_unit=GlucoseUnit.MG_DL,
                context=MeasurementContext.BEFORE_MEAL,
                event_time_utc=base_time + timedelta(minutes=idx if idx < 53 else 53),
            )
            for idx in range(55)
        ]
        BloodGlucoseMeasurement.objects.bulk_create(rows)

        page1 = self.client.get("/api/glucose?page_size=200", headers=headers)
        self.assertEqual(page1.status_code, 200)
        p1_data = page1.json()
        self.assertEqual(p1_data["count"], 55)
        self.assertEqual(len(p1_data["results"]), 50)
        # Tie on timestamp orders higher ID first.
        self.assertGreater(p1_data["results"][0]["id"], p1_data["results"][1]["id"])

        page2 = self.client.get("/api/glucose?page=2", headers=headers)
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.json()["results"]), 5)

        self.assertEqual(self.client.get("/api/glucose?page=999", headers=headers).status_code, 404)

        target_id = p1_data["results"][0]["id"]
        deleted = self.client.delete(f"/api/glucose/{target_id}", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get(f"/api/glucose/{target_id}", headers=headers).status_code, 404)
        self.assertEqual(BloodGlucoseMeasurement.objects.count(), 54)

    def test_ownership_isolation_and_account_deletion_cascade(self):
        user_a, headers_a = self.create_patient("a@example.org")
        user_b, headers_b = self.create_patient("b@example.org")
        event_iso = (timezone.now() - timedelta(hours=1)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")

        # Client-supplied account_id is ignored; JWT subject owns the created record.
        self.client.patch("/api/glucose/preferences", {"preferred_unit": GlucoseUnit.MG_DL}, content_type="application/json", headers=headers_a)
        created = self.client.post(
            "/api/glucose",
            {
                "account_id": user_b.pk,
                "account": user_b.pk,
                "value": 130,
                "entered_unit": GlucoseUnit.MG_DL,
                "context": MeasurementContext.AFTER_MEAL,
                "event_time": event_iso,
            },
            content_type="application/json",
            headers=headers_a,
        )
        self.assertEqual(created.status_code, 201)
        m_id = created.json()["measurement"]["id"]
        self.assertEqual(BloodGlucoseMeasurement.objects.get(pk=m_id).account_id, user_a.pk)

        # Create a separate reading for user B so B's list and delete isolation are verified.
        b_created = self.client.post(
            "/api/glucose",
            {"value": 95, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, "event_time": event_iso},
            content_type="application/json",
            headers=headers_b,
        )
        b_id = b_created.json()["measurement"]["id"]

        # User B cannot read, edit, or delete User A's measurement.
        self.assertEqual(self.client.get(f"/api/glucose/{m_id}", headers=headers_b).status_code, 404)
        self.assertEqual(
            self.client.patch(f"/api/glucose/{m_id}", {"value": 999}, content_type="application/json", headers=headers_b).status_code,
            404,
        )
        self.assertEqual(self.client.delete(f"/api/glucose/{m_id}", headers=headers_b).status_code, 404)
        self.assertEqual(BloodGlucoseMeasurement.objects.get(pk=m_id).value, Decimal("130.00"))
        self.assertEqual([item["id"] for item in self.client.get("/api/glucose", headers=headers_b).json()["results"]], [b_id])

        # Deleting User A removes User A's measurements and preference while preserving User B.
        self.assertEqual(
            self.client.post("/api/account/deletion/request", {"confirm": True}, content_type="application/json", headers=headers_a).status_code,
            202,
        )
        self.assertEqual(
            self.client.post(
                "/api/account/deletion/verify",
                {"otp": self.otp_from_last_mail()},
                content_type="application/json",
                headers=headers_a,
            ).status_code,
            200,
        )
        self.assertFalse(BloodGlucoseMeasurement.objects.filter(account_id=user_a.pk).exists())
        self.assertFalse(GlucosePreference.objects.filter(account_id=user_a.pk).exists())
        self.assertTrue(BloodGlucoseMeasurement.objects.filter(pk=b_id).exists())

    def test_no_clinical_labels_and_no_sensitive_values_in_logs(self):
        _, headers = self.create_patient()
        event_iso = (timezone.now() - timedelta(minutes=20)).astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        with self.assertLogs("apps.glucose", level="INFO") as logs:
            resp = self.client.post(
                "/api/glucose",
                {"value": 456.78, "entered_unit": GlucoseUnit.MG_DL, "context": MeasurementContext.FASTING, "event_time": event_iso},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 201)
        body_text = resp.content.decode("utf-8").lower()
        for forbidden in ("normal", "abnormal", "safe", "dangerous", "diagnosis", "طبيعي", "خطر", "تشخيص"):
            self.assertNotIn(forbidden, body_text)
        joined_logs = "\n".join(logs.output)
        for sensitive in ("456.78", "mg/dL", "fasting", event_iso[:10]):
            self.assertNotIn(sensitive, joined_logs)

    def test_history_filtering_date_context_validation_isolation_and_empty_state(self):
        user_a, headers_a = self.create_patient("filter_a@example.org", time_zone="Asia/Hebron")
        user_b, _ = self.create_patient("filter_b@example.org", time_zone="Asia/Hebron")
        GlucosePreference.objects.create(account=user_a, preferred_unit=GlucoseUnit.MG_DL)

        # User B record inside the same dates/context must never appear or leak.
        BloodGlucoseMeasurement.objects.create(
            account=user_b,
            value=Decimal("180.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 5, 6, 0, tzinfo=dt_timezone.utc),
        )

        # Patient in Asia/Hebron (+02:00 in Dec):
        # 2026-12-04 21:59:59Z -> 2026-12-04 23:59:59+02:00 (Dec 4 local).
        before_dec5 = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("101.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 21, 59, 59, tzinfo=dt_timezone.utc),
        )
        # 2026-12-04 22:00:00Z -> 2026-12-05 00:00:00+02:00 (Dec 5 local start).
        dec5_fasting = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("102.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 22, 0, 0, tzinfo=dt_timezone.utc),
        )
        dec5_before_meal = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("103.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.BEFORE_MEAL,
            event_time_utc=datetime(2026, 12, 5, 11, 0, 0, tzinfo=dt_timezone.utc),
        )
        # 2026-12-05 21:59:59Z -> 2026-12-05 23:59:59+02:00 (Dec 5 local end).
        dec5_late_fasting = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("104.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 5, 21, 59, 59, tzinfo=dt_timezone.utc),
        )
        # 2026-12-05 22:00:00Z -> 2026-12-06 00:00:00+02:00 (Dec 6 local).
        dec6_after = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("105.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=datetime(2026, 12, 5, 22, 0, 0, tzinfo=dt_timezone.utc),
        )

        # Date range filter only (AC-076, BRL-078).
        by_date = self.client.get("/api/glucose?start_date=2026-12-05&end_date=2026-12-05", headers=headers_a)
        self.assertEqual(by_date.status_code, 200)
        self.assertEqual(
            [row["id"] for row in by_date.json()["results"]],
            [dec5_late_fasting.pk, dec5_before_meal.pk, dec5_fasting.pk],
        )
        self.assertIsNone(by_date.json()["empty_state"])

        # Context filter only (AC-078).
        by_ctx = self.client.get("/api/glucose?context=fasting", headers=headers_a)
        self.assertEqual(by_ctx.status_code, 200)
        self.assertEqual(
            [row["id"] for row in by_ctx.json()["results"]],
            [dec5_late_fasting.pk, dec5_fasting.pk, before_dec5.pk],
        )

        # Combined date range and context filter with pagination (AC-136).
        combined_p1 = self.client.get(
            "/api/glucose?start_date=2026-12-05&end_date=2026-12-05&context=fasting&page=1&page_size=1",
            headers=headers_a,
        )
        self.assertEqual(combined_p1.status_code, 200)
        self.assertEqual(combined_p1.json()["count"], 2)
        self.assertEqual([row["id"] for row in combined_p1.json()["results"]], [dec5_late_fasting.pk])
        combined_p2 = self.client.get(
            "/api/glucose?start_date=2026-12-05&end_date=2026-12-05&context=fasting&page=2&page_size=1",
            headers=headers_a,
        )
        self.assertEqual(combined_p2.status_code, 200)
        self.assertEqual([row["id"] for row in combined_p2.json()["results"]], [dec5_fasting.pk])

        # Valid filter with no matching records shows descriptive Arabic empty state and no other patient data (AC-080, AC-081).
        empty_match = self.client.get(
            "/api/glucose?start_date=2026-12-05&end_date=2026-12-05&context=after-meal",
            headers=headers_a,
        )
        self.assertEqual(empty_match.status_code, 200)
        empty_data = empty_match.json()
        self.assertEqual(empty_data["count"], 0)
        self.assertEqual(empty_data["results"], [])
        self.assertEqual(empty_data["empty_state"], "لا توجد قراءات مطابقة لمعايير التصفية المحددة.")
        body_text = empty_match.content.decode("utf-8").lower()
        for forbidden in ("normal", "abnormal", "safe", "dangerous", "diagnosis", "طبيعي", "خطر", "تشخيص"):
            self.assertNotIn(forbidden, body_text)
        self.assertNotIn(dec6_after.pk, [row["id"] for row in empty_data["results"]])

        # Invalid date ranges, missing pair date, invalid context, and unsupported query attributes are rejected (AC-079).
        for query, expected_field in (
            ("start_date=2026-12-05&end_date=2026-12-04", "end_date"),
            ("start_date=2026-12-05", "end_date"),
            ("end_date=2026-12-05", "start_date"),
            ("start_date=bad&end_date=2026-12-05", "start_date"),
            ("start_date=&end_date=2026-12-05", "start_date"),
            ("context=bedtime", "context"),
            ("context=", "context"),
            ("search=abc", "search"),
            ("unit=mg/dL", "unit"),
            (f"account_id={user_b.pk}", "account_id"),
        ):
            bad_resp = self.client.get(f"/api/glucose?{query}", headers=headers_a)
            self.assertEqual(bad_resp.status_code, 400, msg=f"Accepted invalid query {query!r}")
            self.assertEqual(bad_resp.json()["code"], "invalid_request")
            self.assertEqual(bad_resp.json()["field"], expected_field)

    def test_openapi_schema_includes_glucose_endpoints(self):
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        paths = schema["paths"]
        self.assertIn("/api/glucose", paths)
        self.assertIn("get", paths["/api/glucose"])
        glucose_get_params = {param["name"] for param in paths["/api/glucose"]["get"]["parameters"]}
        self.assertEqual(glucose_get_params, {"start_date", "end_date", "context", "page", "page_size"})
        self.assertIn("post", paths["/api/glucose"])
        self.assertIn("/api/glucose/preferences", paths)
        self.assertIn("get", paths["/api/glucose/preferences"])
        self.assertIn("patch", paths["/api/glucose/preferences"])
        self.assertIn("/api/glucose/{id}", paths)
        self.assertIn("get", paths["/api/glucose/{id}"])
        self.assertIn("patch", paths["/api/glucose/{id}"])
        self.assertIn("delete", paths["/api/glucose/{id}"])
