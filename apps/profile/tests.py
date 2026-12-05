import re
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User

from .models import DiabetesType, PatientHealthProfile, PatientSex


class ProfileTests(TestCase):
    password = "SugarCare!98"

    def setUp(self):
        cache.clear()

    def create_patient(self, email="patient@example.org", *, time_zone="Asia/Hebron"):
        user = User.objects.create_user(email, self.password, is_active=True, time_zone=time_zone)
        response = self.client.post(
            "/api/auth/login",
            {"email": email, "password": self.password},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        return user, {"Authorization": "Bearer " + response.json()["access"]}

    def otp_from_last_mail(self):
        return re.search(r"[0-9]{6}", mail.outbox[-1].body).group()

    def test_unauthenticated_and_ineligible_access_denied(self):
        for method in ("get", "post", "patch"):
            resp = getattr(self.client, method)("/api/profile", {}, content_type="application/json")
            self.assertEqual(resp.status_code, 401)
            self.assertEqual(resp.json()["code"], "unauthorized")

        bad_header = self.client.get("/api/profile", headers={"Authorization": "Bearer invalid"})
        self.assertEqual(bad_header.status_code, 401)

        User.objects.create_superuser("admin@example.org", self.password)
        # Admin cannot log in through patient login and has no patient access.
        staff = User.objects.get(email="admin@example.org")
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                {"email": staff.email, "password": self.password},
                content_type="application/json",
            ).status_code,
            401,
        )

    def test_create_view_and_update_profile_lifecycle(self):
        user, headers = self.create_patient()

        # Absent profile returns 404.
        absent = self.client.get("/api/profile", headers=headers)
        self.assertEqual(absent.status_code, 404)
        self.assertEqual(absent.json()["code"], "not_found")

        # Patch before creation returns 404.
        patch_absent = self.client.patch(
            "/api/profile",
            {"health_notes": "note"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(patch_absent.status_code, 404)

        # Create with mandatory fields only (optional fields omitted).
        created = self.client.post(
            "/api/profile",
            {"diabetes_type": DiabetesType.TYPE_1, "diagnosis_date": "2020-05-10"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(created.status_code, 201)
        payload = created.json()
        self.assertEqual(payload["diabetes_type"], DiabetesType.TYPE_1)
        self.assertEqual(payload["diagnosis_date"], "2020-05-10")
        self.assertIsNone(payload["date_of_birth"])
        self.assertEqual(payload["sex"], "")
        self.assertIsNone(payload["height_cm"])
        self.assertIsNone(payload["weight_kg"])
        self.assertEqual(payload["health_notes"], "")
        self.assertNotIn("account", payload)
        self.assertNotIn("account_id", payload)

        # Duplicate POST returns 409 Conflict.
        duplicate = self.client.post(
            "/api/profile",
            {"diabetes_type": DiabetesType.TYPE_2, "diagnosis_date": "2021-01-01"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["code"], "profile_exists")

        # Retrieve across a fresh login session.
        login_again = self.client.post(
            "/api/auth/login",
            {"email": user.email, "password": self.password},
            content_type="application/json",
        )
        fresh_headers = {"Authorization": "Bearer " + login_again.json()["access"]}
        fetched = self.client.get("/api/profile", headers=fresh_headers)
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["diagnosis_date"], "2020-05-10")

        # Update with all optional fields.
        updated = self.client.patch(
            "/api/profile",
            {
                "date_of_birth": "1995-03-15",
                "sex": PatientSex.MALE,
                "height_cm": 175.5,
                "weight_kg": "72.25",
                "health_notes": "ملاحظات متابعة شخصية",
            },
            content_type="application/json",
            headers=fresh_headers,
        )
        self.assertEqual(updated.status_code, 200)
        updated_data = updated.json()
        self.assertEqual(updated_data["date_of_birth"], "1995-03-15")
        self.assertEqual(updated_data["sex"], PatientSex.MALE)
        self.assertEqual(updated_data["height_cm"], "175.50")
        self.assertEqual(updated_data["weight_kg"], "72.25")
        self.assertEqual(updated_data["health_notes"], "ملاحظات متابعة شخصية")

        # Clear optional fields with "" and null.
        cleared = self.client.patch(
            "/api/profile",
            {
                "date_of_birth": "",
                "sex": None,
                "height_cm": None,
                "weight_kg": "",
                "health_notes": "",
            },
            content_type="application/json",
            headers=fresh_headers,
        )
        self.assertEqual(cleared.status_code, 200)
        cleared_data = cleared.json()
        self.assertIsNone(cleared_data["date_of_birth"])
        self.assertEqual(cleared_data["sex"], "")
        self.assertIsNone(cleared_data["height_cm"])
        self.assertIsNone(cleared_data["weight_kg"])
        self.assertEqual(cleared_data["health_notes"], "")

        # Unsupported HTTP methods return 405.
        self.assertEqual(self.client.put("/api/profile", {}, content_type="application/json", headers=fresh_headers).status_code, 405)
        self.assertEqual(self.client.delete("/api/profile", headers=fresh_headers).status_code, 405)

    def test_approved_diabetes_types_and_sex_choices(self):
        for idx, dtype in enumerate(DiabetesType.values):
            _, headers = self.create_patient(f"p{idx}@example.org")
            resp = self.client.post(
                "/api/profile",
                {"diabetes_type": dtype, "diagnosis_date": "2020-01-01", "sex": PatientSex.FEMALE},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 201, msg=f"Failed for diabetes_type={dtype}")

        _, headers = self.create_patient("badchoices@example.org")
        for bad_dtype in ("Type 1", "type_3", "", None, 123, True):
            resp = self.client.post(
                "/api/profile",
                {"diabetes_type": bad_dtype, "diagnosis_date": "2020-01-01"},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["field"], "diabetes_type")

        for bad_sex in ("other", "Male", 1, True):
            resp = self.client.post(
                "/api/profile",
                {"diabetes_type": DiabetesType.TYPE_2, "diagnosis_date": "2020-01-01", "sex": bad_sex},
                content_type="application/json",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["field"], "sex")
        self.assertFalse(PatientHealthProfile.objects.filter(account__email="badchoices@example.org").exists())

    def test_validation_boundaries_and_preserves_existing_profile(self):
        _, headers = self.create_patient()
        today = timezone.localdate()
        future_date = (today + timedelta(days=2)).isoformat()

        # Missing mandatory fields on create.
        missing_dtype = self.client.post(
            "/api/profile",
            {"diagnosis_date": "2020-01-01"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(missing_dtype.status_code, 400)
        self.assertEqual(missing_dtype.json()["field"], "diabetes_type")

        missing_date = self.client.post(
            "/api/profile",
            {"diabetes_type": DiabetesType.TYPE_1},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(missing_date.status_code, 400)
        self.assertEqual(missing_date.json()["field"], "diagnosis_date")
        self.assertFalse(PatientHealthProfile.objects.exists())

        # Valid boundaries 0.01 and 999.99 succeed.
        ok_bounds = self.client.post(
            "/api/profile",
            {
                "diabetes_type": DiabetesType.GESTATIONAL,
                "diagnosis_date": today.isoformat(),
                "date_of_birth": today.isoformat(),
                "height_cm": 999.99,
                "weight_kg": 0.01,
            },
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(ok_bounds.status_code, 201)
        self.assertEqual(ok_bounds.json()["height_cm"], "999.99")
        self.assertEqual(ok_bounds.json()["weight_kg"], "0.01")

        # Invalid updates must preserve saved profile state.
        invalid_updates = [
            ({"diagnosis_date": future_date}, "diagnosis_date"),
            ({"date_of_birth": future_date}, "date_of_birth"),
            ({"diagnosis_date": ""}, "diagnosis_date"),
            ({"diagnosis_date": None}, "diagnosis_date"),
            ({"diabetes_type": ""}, "diabetes_type"),
            ({"diabetes_type": None}, "diabetes_type"),
            ({"height_cm": 0}, "height_cm"),
            ({"height_cm": -10}, "height_cm"),
            ({"height_cm": 1000.00}, "height_cm"),
            ({"height_cm": 170.123}, "height_cm"),
            ({"height_cm": "170.120"}, "height_cm"),
            ({"height_cm": "abc"}, "height_cm"),
            ({"height_cm": True}, "height_cm"),
            ({"weight_kg": 0}, "weight_kg"),
            ({"weight_kg": -0.01}, "weight_kg"),
            ({"weight_kg": 1000.00}, "weight_kg"),
            ({"weight_kg": 70.999}, "weight_kg"),
            ({"weight_kg": "NaN"}, "weight_kg"),
            ({"weight_kg": "Infinity"}, "weight_kg"),
            ({"health_notes": True}, "health_notes"),
        ]
        for payload, expected_field in invalid_updates:
            resp = self.client.patch("/api/profile", payload, content_type="application/json", headers=headers)
            self.assertEqual(resp.status_code, 400, msg=f"Unexpected status for {payload!r}: {resp.content}")
            self.assertEqual(resp.json()["code"], "invalid_request")
            self.assertEqual(resp.json().get("field"), expected_field, msg=f"Field mismatch for {payload!r}")

        profile = PatientHealthProfile.objects.get()
        self.assertEqual(profile.diabetes_type, DiabetesType.GESTATIONAL)
        self.assertEqual(profile.height_cm, Decimal("999.99"))
        self.assertEqual(profile.weight_kg, Decimal("0.01"))

        # Malformed or non-object JSON rejected cleanly.
        self.assertEqual(self.client.patch("/api/profile", "{", content_type="application/json", headers=headers).status_code, 400)
        self.assertEqual(self.client.patch("/api/profile", "[]", content_type="application/json", headers=headers).status_code, 400)

    def test_rejects_extra_fields_and_enforces_patient_isolation(self):
        user_a, headers_a = self.create_patient("a@example.org")
        user_b, headers_b = self.create_patient("b@example.org")

        # Reject extra medical or account-ownership fields on create and update.
        extra_payloads = [
            {"diabetes_type": DiabetesType.TYPE_1, "diagnosis_date": "2020-01-01", "blood_pressure": "120/80"},
            {"diabetes_type": DiabetesType.TYPE_1, "diagnosis_date": "2020-01-01", "account_id": user_b.pk},
            {"diabetes_type": DiabetesType.TYPE_1, "diagnosis_date": "2020-01-01", "account": user_b.pk},
        ]
        for body in extra_payloads:
            resp = self.client.post("/api/profile", body, content_type="application/json", headers=headers_a)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["code"], "invalid_request")
        self.assertFalse(PatientHealthProfile.objects.exists())

        # Create profile for user A only.
        self.assertEqual(
            self.client.post(
                "/api/profile",
                {"diabetes_type": DiabetesType.TYPE_1, "diagnosis_date": "2020-01-01", "health_notes": "A private"},
                content_type="application/json",
                headers=headers_a,
            ).status_code,
            201,
        )

        # User B cannot read or modify User A's profile.
        self.assertEqual(self.client.get("/api/profile", headers=headers_b).status_code, 404)
        self.assertEqual(
            self.client.patch("/api/profile", {"health_notes": "tampered"}, content_type="application/json", headers=headers_b).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                "/api/profile",
                {"account_id": user_b.pk, "health_notes": "tampered"},
                content_type="application/json",
                headers=headers_a,
            ).status_code,
            400,
        )
        profile_a = PatientHealthProfile.objects.get(account=user_a)
        self.assertEqual(profile_a.health_notes, "A private")

    def test_account_deletion_removes_profile_and_allows_clean_reregister(self):
        email = "delete-me@example.org"
        _, headers = self.create_patient(email)
        self.assertEqual(
            self.client.post(
                "/api/profile",
                {
                    "diabetes_type": DiabetesType.TYPE_2,
                    "diagnosis_date": "2019-08-01",
                    "health_notes": "Sensitive note",
                },
                content_type="application/json",
                headers=headers,
            ).status_code,
            201,
        )
        self.assertEqual(PatientHealthProfile.objects.count(), 1)

        req = self.client.post(
            "/api/account/deletion/request",
            {"confirm": True},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(req.status_code, 202)
        delete_resp = self.client.post(
            "/api/account/deletion/verify",
            {"otp": self.otp_from_last_mail()},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(delete_resp.status_code, 200)
        self.assertFalse(PatientHealthProfile.objects.exists())
        self.assertEqual(self.client.get("/api/profile", headers=headers).status_code, 401)

        # Re-registering with the same email starts with no former profile data.
        self.assertEqual(
            self.client.post(
                "/api/auth/register",
                {"email": email, "password": self.password},
                content_type="application/json",
            ).status_code,
            202,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/verify-email",
                {"email": email, "otp": self.otp_from_last_mail()},
                content_type="application/json",
            ).status_code,
            200,
        )
        new_login = self.client.post(
            "/api/auth/login",
            {"email": email, "password": self.password},
            content_type="application/json",
        )
        self.assertEqual(new_login.status_code, 200)
        self.assertEqual(
            self.client.get("/api/profile", headers={"Authorization": "Bearer " + new_login.json()["access"]}).status_code,
            404,
        )

    def test_logs_do_not_expose_sensitive_profile_fields(self):
        _, headers = self.create_patient()
        with self.assertLogs("apps.profile", level="INFO") as logs:
            self.assertEqual(
                self.client.post(
                    "/api/profile",
                    {
                        "diabetes_type": DiabetesType.TYPE_1,
                        "diagnosis_date": "2020-05-10",
                        "height_cm": 180.5,
                        "weight_kg": 75.25,
                        "health_notes": "SecretPatientNoteXYZ",
                    },
                    content_type="application/json",
                    headers=headers,
                ).status_code,
                201,
            )
        joined = "\n".join(logs.output)
        for sensitive in ("SecretPatientNoteXYZ", "180.5", "75.25", "2020-05-10", "type_1"):
            self.assertNotIn(sensitive, joined)

    def test_openapi_schema_includes_profile_endpoint(self):
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        profile_path = schema["paths"]["/api/profile"]
        self.assertIn("get", profile_path)
        self.assertIn("post", profile_path)
        self.assertIn("patch", profile_path)
        self.assertNotIn("put", profile_path)
        self.assertNotIn("delete", profile_path)
