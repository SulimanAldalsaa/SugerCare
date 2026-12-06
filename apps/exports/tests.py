import csv
import io
import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User, VerificationCode
from apps.glucose.models import BloodGlucoseMeasurement, GlucosePreference, GlucoseUnit, MeasurementContext
from apps.profile.models import PatientHealthProfile

from .models import GlucoseExport, export_temp_dir
from .services import CSV_HEADERS, sanitize_csv_cell


class ExportsTests(TestCase):
    password = "SugarCare!98"

    def setUp(self):
        cache.clear()
        self.temp_dir = tempfile.mkdtemp(prefix="sugarcare_exports_test_")
        self.override = override_settings(EXPORT_TEMP_DIR=self.temp_dir)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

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
        self.assertEqual(
            self.client.post(
                "/api/exports/glucose-csv",
                {"start_date": "2026-12-01", "end_date": "2026-12-05"},
                content_type="application/json",
            ).status_code,
            401,
        )
        self.assertEqual(self.client.get("/api/exports/not-a-uuid/download").status_code, 401)
        self.assertEqual(
            self.client.get("/api/exports/00000000-0000-0000-0000-000000000000/download").status_code,
            401,
        )

        _, headers = self.create_patient()
        for method in ("get", "patch", "delete"):
            resp = getattr(self.client, method)("/api/exports/glucose-csv", {}, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 405)
        for method in ("post", "patch", "delete"):
            resp = getattr(self.client, method)(
                "/api/exports/00000000-0000-0000-0000-000000000000/download",
                {},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 405)

    def test_date_range_validation_and_twelve_month_limit(self):
        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)

        for payload, expected_field in (
            ({}, "start_date"),
            ({"start_date": "2026-12-01"}, "end_date"),
            ({"end_date": "2026-12-05"}, "start_date"),
            ({"start_date": "bad", "end_date": "2026-12-05"}, "start_date"),
            ({"start_date": "2026-12-05", "end_date": "2026-12-04"}, "end_date"),
            ({"start_date": "2025-12-05", "end_date": "2026-12-06"}, "end_date"),
            ({"start_date": "2024-02-29", "end_date": "2025-03-01"}, "end_date"),
        ):
            resp = self.client.post("/api/exports/glucose-csv", payload, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 400, msg=f"Accepted invalid payload {payload!r}")
            self.assertEqual(resp.json()["code"], "invalid_request")
            self.assertEqual(resp.json()["field"], expected_field)
        self.assertEqual(GlucoseExport.objects.count(), 0)
        self.assertEqual(list(Path(self.temp_dir).glob("*")), [])

        # Exact 12-month boundaries succeed cleanly (empty result without shortening).
        for valid_payload in (
            {"start_date": "2025-12-05", "end_date": "2026-12-05"},
            {"start_date": "2024-02-29", "end_date": "2025-02-28"},
        ):
            resp = self.client.post("/api/exports/glucose-csv", valid_payload, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(resp.json()["exported"])
            self.assertEqual(resp.json()["start_date"], valid_payload["start_date"])
            self.assertEqual(resp.json()["end_date"], valid_payload["end_date"])

    def test_empty_result_and_unset_preferred_unit_create_no_files(self):
        user, headers = self.create_patient()
        empty_resp = self.client.post(
            "/api/exports/glucose-csv",
            {"start_date": "2026-12-01", "end_date": "2026-12-05"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(empty_resp.status_code, 200)
        empty_data = empty_resp.json()
        self.assertFalse(empty_data["exported"])
        self.assertTrue(empty_data["empty_state"])
        self.assertIsNone(empty_data["export_id"])
        self.assertIsNone(empty_data["download_url"])
        self.assertEqual(GlucoseExport.objects.count(), 0)
        self.assertEqual(list(Path(self.temp_dir).glob("*")), [])

        # Non-empty period with unset preferred unit rejects cleanly without creating a file.
        BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("5.25"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 5, 8, 0, tzinfo=dt_timezone.utc),
        )
        unset_resp = self.client.post(
            "/api/exports/glucose-csv",
            {"start_date": "2026-12-01", "end_date": "2026-12-05"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(unset_resp.status_code, 400)
        self.assertEqual(unset_resp.json()["field"], "preferred_unit")
        self.assertEqual(GlucoseExport.objects.count(), 0)
        self.assertEqual(list(Path(self.temp_dir).glob("*")), [])

    def test_csv_content_units_timestamps_privacy_and_isolation(self):
        user_a, headers_a = self.create_patient("a@example.org", time_zone="Asia/Hebron")
        user_b, headers_b = self.create_patient("b@example.org", time_zone="Asia/Hebron")

        PatientHealthProfile.objects.create(
            account=user_a,
            diabetes_type="type_2",
            diagnosis_date="2020-01-15",
            height_cm=Decimal("175.00"),
            weight_kg=Decimal("78.50"),
            health_notes="Secret health note that must never be exported in CSV",
        )
        GlucosePreference.objects.create(account=user_a, preferred_unit=GlucoseUnit.MMOL_L)

        # User B reading in same range must not be exported.
        BloodGlucoseMeasurement.objects.create(
            account=user_b,
            value=Decimal("222.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 5, 9, 0, tzinfo=dt_timezone.utc),
        )

        # Outside before: 2026-12-04 21:59:59Z => 2026-12-04 23:59:59+02:00.
        BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("199.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 21, 59, 59, tzinfo=dt_timezone.utc),
        )
        # Included: 5.25 mmol/L with mmol/L preferred -> original 5.25 mmol/L, preferred 5.3 mmol/L (AC-070).
        m1 = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("5.25"),
            entered_unit=GlucoseUnit.MMOL_L,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 4, 22, 0, 0, tzinfo=dt_timezone.utc),
        )
        # Included: 100.00 mg/dL with mmol/L preferred -> 5.5499... -> 5.5 mmol/L.
        m2 = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("100.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.BEFORE_MEAL,
            event_time_utc=datetime(2026, 12, 5, 21, 59, 59, tzinfo=dt_timezone.utc),
        )
        # Deleted measurement must not appear in export (AC-117).
        m_deleted = BloodGlucoseMeasurement.objects.create(
            account=user_a,
            value=Decimal("333.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.AFTER_MEAL,
            event_time_utc=datetime(2026, 12, 5, 12, 0, 0, tzinfo=dt_timezone.utc),
        )
        self.assertEqual(self.client.delete(f"/api/glucose/{m_deleted.pk}", headers=headers_a).status_code, 200)

        with self.assertLogs("apps.exports", level="INFO") as export_logs:
            create_resp = self.client.post(
                "/api/exports/glucose-csv",
                {"start_date": "2026-12-05", "end_date": "2026-12-05", "account_id": user_b.pk},
                content_type="application/json",
                headers=headers_a,
            )
            self.assertEqual(create_resp.status_code, 201)
            meta = create_resp.json()
            self.assertTrue(meta["exported"])
            self.assertEqual(meta["record_count"], 2)
            self.assertEqual(meta["preferred_unit"], GlucoseUnit.MMOL_L)

            # Another patient cannot download User A's export.
            self.assertEqual(self.client.get(f"/api/exports/{meta['export_id']}/download", headers=headers_b).status_code, 404)

            download_resp = self.client.get(f"/api/exports/{meta['export_id']}/download", headers=headers_a)
            self.assertEqual(download_resp.status_code, 200)

        self.assertEqual(download_resp["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment; filename=", download_resp["Content-Disposition"])

        csv_text = download_resp.content.decode("utf-8")
        rows = list(csv.reader(io.StringIO(csv_text)))
        self.assertEqual(tuple(rows[0]), CSV_HEADERS)
        self.assertEqual(len(rows), 3)

        # Row 1: m1.
        self.assertEqual(rows[1][0], "2026-12-05T00:00:00+02:00")
        self.assertEqual(rows[1][1], "UTC+02:00")
        self.assertEqual(rows[1][2], "2026-12-04T22:00:00Z")
        self.assertEqual(rows[1][3], "Asia/Hebron")
        self.assertEqual(rows[1][4], "5.25")
        self.assertEqual(rows[1][5], GlucoseUnit.MMOL_L)
        self.assertEqual(rows[1][6], "5.3")
        self.assertEqual(rows[1][7], GlucoseUnit.MMOL_L)
        self.assertEqual(rows[1][8], "صائم")

        # Row 2: m2.
        self.assertEqual(rows[2][0], "2026-12-05T23:59:59+02:00")
        self.assertEqual(rows[2][2], "2026-12-05T21:59:59Z")
        self.assertEqual(rows[2][4], "100.00")
        self.assertEqual(rows[2][5], GlucoseUnit.MG_DL)
        self.assertEqual(rows[2][6], "5.5")
        self.assertEqual(rows[2][7], GlucoseUnit.MMOL_L)
        self.assertEqual(rows[2][8], "قبل الوجبة")

        # No profile notes, email, other user data, disclaimer, or clinical labels inside CSV (FR-116, UI-J, BRL-075).
        lower_csv = csv_text.lower()
        for excluded in ("a@example.org", "secret health note", "type_2", "222.00", "333.00", "199.00", "normal", "abnormal", "safe", "dangerous", "diagnosis", "تشخيص", "طبيعي", "خطر", "إخلاء"):
            self.assertNotIn(excluded, lower_csv)

        # Logs contain no sensitive health values or email addresses.
        joined_logs = "\n".join(export_logs.output)
        for sensitive in ("5.25", "100.00", "a@example.org", self.temp_dir):
            self.assertNotIn(sensitive, joined_logs)

        # Stored measurements remain untouched.
        m1.refresh_from_db()
        m2.refresh_from_db()
        self.assertEqual(m1.value, Decimal("5.25"))
        self.assertEqual(m2.entered_unit, GlucoseUnit.MG_DL)

    def test_csv_formula_safety_and_failure_cleanup(self):
        self.assertEqual(sanitize_csv_cell("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(sanitize_csv_cell(" +cmd"), "' +cmd")
        self.assertEqual(sanitize_csv_cell("\t-1+2"), "'\t-1+2")
        self.assertEqual(sanitize_csv_cell("@HYPERLINK"), "'@HYPERLINK")
        self.assertEqual(sanitize_csv_cell("5.25"), "5.25")
        self.assertEqual(sanitize_csv_cell("صائم"), "صائم")

        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)
        m = BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("120.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 5, 10, 0, tzinfo=dt_timezone.utc),
        )

        # Simulated file-write failure reports Arabic error, keeps no DB export or partial file, preserves readings (FR-124, AC-074).
        with patch("apps.exports.services._write_csv_atomically", side_effect=OSError("disk full")):
            fail_resp = self.client.post(
                "/api/exports/glucose-csv",
                {"start_date": "2026-12-05", "end_date": "2026-12-05"},
                content_type="application/json",
                headers=headers,
            )
        self.assertEqual(fail_resp.status_code, 503)
        self.assertEqual(fail_resp.json()["code"], "export_unavailable")
        self.assertEqual(GlucoseExport.objects.count(), 0)
        self.assertEqual(list(Path(self.temp_dir).glob("*")), [])
        self.assertTrue(BloodGlucoseMeasurement.objects.filter(pk=m.pk).exists())

    def test_link_expiry_deactivation_cleanup_and_account_deletion_brl_101(self):
        user, headers = self.create_patient()
        GlucosePreference.objects.create(account=user, preferred_unit=GlucoseUnit.MG_DL)
        BloodGlucoseMeasurement.objects.create(
            account=user,
            value=Decimal("115.00"),
            entered_unit=GlucoseUnit.MG_DL,
            context=MeasurementContext.FASTING,
            event_time_utc=datetime(2026, 12, 5, 10, 0, tzinfo=dt_timezone.utc),
        )

        created = self.client.post(
            "/api/exports/glucose-csv",
            {"start_date": "2026-12-05", "end_date": "2026-12-05"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(created.status_code, 201)
        exp_id = created.json()["export_id"]
        exp_obj = GlucoseExport.objects.get(pk=exp_id)
        temp_file = export_temp_dir() / exp_obj.file_name
        self.assertTrue(temp_file.exists())

        # Expired link denies download and removes file and record (AC-099).
        GlucoseExport.objects.filter(pk=exp_id).update(expires_at=timezone.now() - timedelta(seconds=1))
        expired_dl = self.client.get(f"/api/exports/{exp_id}/download", headers=headers)
        self.assertEqual(expired_dl.status_code, 404)
        self.assertFalse(temp_file.exists())
        self.assertFalse(GlucoseExport.objects.filter(pk=exp_id).exists())

        # Create fresh export; missing underlying file returns safe Arabic error without empty download.
        created2 = self.client.post(
            "/api/exports/glucose-csv",
            {"start_date": "2026-12-05", "end_date": "2026-12-05"},
            content_type="application/json",
            headers=headers,
        ).json()
        exp2_id = created2["export_id"]
        exp2_file = export_temp_dir() / GlucoseExport.objects.get(pk=exp2_id).file_name
        os.unlink(exp2_file)
        missing_dl = self.client.get(f"/api/exports/{exp2_id}/download", headers=headers)
        self.assertEqual(missing_dl.status_code, 503)
        self.assertEqual(missing_dl.json()["code"], "export_unavailable")

        # Create active export; requesting deletion OTP leaves download intact (BRL-101).
        created3 = self.client.post(
            "/api/exports/glucose-csv",
            {"start_date": "2026-12-05", "end_date": "2026-12-05"},
            content_type="application/json",
            headers=headers,
        ).json()
        exp3_id = created3["export_id"]
        exp3_file = export_temp_dir() / GlucoseExport.objects.get(pk=exp3_id).file_name
        with patch.object(VerificationCode, "issue_code", return_value=True):
            req_del = self.client.post(
                "/api/account/deletion/request",
                {"confirm": True},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(req_del.status_code, 202)
        self.assertEqual(self.client.get(f"/api/exports/{exp3_id}/download", headers=headers).status_code, 200)

        # Account deactivation blocks download immediately and cleanup_exports removes its temporary output.
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(f"/api/exports/{exp3_id}/download", headers=headers).status_code, 401)
        call_command("cleanup_exports", stdout=io.StringIO())
        self.assertFalse(exp3_file.exists())
        self.assertFalse(GlucoseExport.objects.filter(pk=exp3_id).exists())

        # Over-24h retention and orphan temp files are also purged by cleanup_exports.
        orphan_csv = export_temp_dir() / "orphan-stale.csv"
        orphan_csv.write_text("stale", encoding="utf-8")
        call_command("cleanup_exports", stdout=io.StringIO())
        self.assertFalse(orphan_csv.exists())

        # Re-activate for OTP deletion test: verifying deletion immediately removes export rows and temp file.
        user.is_active = True
        user.save(update_fields=["is_active"])
        created4 = self.client.post(
            "/api/exports/glucose-csv",
            {"start_date": "2026-12-05", "end_date": "2026-12-05"},
            content_type="application/json",
            headers=headers,
        ).json()
        exp4_id = created4["export_id"]
        exp4_file = export_temp_dir() / GlucoseExport.objects.get(pk=exp4_id).file_name
        self.assertTrue(exp4_file.exists())

        with patch.object(VerificationCode, "consume_code", return_value=True):
            del_resp = self.client.post(
                "/api/account/deletion/verify",
                {"otp": "123456"},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(exp4_file.exists())
        self.assertFalse(GlucoseExport.objects.filter(pk=exp4_id).exists())
        self.assertEqual(self.client.get(f"/api/exports/{exp4_id}/download", headers=headers).status_code, 401)

    def test_openapi_schema_includes_exports_endpoints(self):
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        paths = schema["paths"]
        self.assertIn("/api/exports/glucose-csv", paths)
        self.assertIn("post", paths["/api/exports/glucose-csv"])
        self.assertIn("/api/exports/{export_id}/download", paths)
        self.assertIn("get", paths["/api/exports/{export_id}/download"])
