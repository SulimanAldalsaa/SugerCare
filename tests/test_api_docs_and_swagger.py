import importlib
import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import clear_url_caches
from drf_spectacular.generators import SchemaGenerator

import config.urls as root_urls


class ApiDocsAndSwaggerTests(SimpleTestCase):
    """Verify Swagger UI, live OpenAPI endpoints, and exported docs/schema.* parity."""

    def test_exported_schemas_match_live_schema_generator(self):
        schema_json_path = Path(settings.BASE_DIR) / "docs" / "schema.json"
        schema_yaml_path = Path(settings.BASE_DIR) / "docs" / "schema.yaml"
        self.assertTrue(schema_json_path.exists())
        self.assertTrue(schema_yaml_path.exists())

        exported_json = json.loads(schema_json_path.read_text(encoding="utf-8"))
        live_schema = SchemaGenerator().get_schema(request=None, public=True)
        live_json = json.loads(json.dumps(live_schema))

        self.assertEqual(exported_json["info"]["title"], "SugarCare API")
        self.assertEqual(exported_json["paths"], live_json["paths"])
        self.assertEqual(exported_json["components"], live_json["components"])
        self.assertEqual([tag["name"] for tag in exported_json["tags"]], [
            "auth",
            "account",
            "profile",
            "glucose",
            "dashboard",
            "analytics",
            "exports",
        ])
        self.assertEqual(len(exported_json["paths"]), 24)
        self.assertNotIn("Given the *incoming* primitive data", schema_yaml_path.read_text(encoding="utf-8"))

    def test_swagger_ui_and_schema_endpoints_serve_when_debug_enabled(self):
        with override_settings(DEBUG=True, ALLOWED_HOSTS=[".trycloudflare.com", "localhost", "127.0.0.1"]):
            importlib.reload(root_urls)
            clear_url_caches()
            try:
                swagger_resp = self.client.get(
                    "/swagger/",
                    headers={"Host": "demo.trycloudflare.com", "X-Forwarded-Proto": "https"},
                )
                schema_yaml_resp = self.client.get(
                    "/api/schema/",
                    headers={"Host": "demo.trycloudflare.com", "X-Forwarded-Proto": "https"},
                )
                schema_json_resp = self.client.get(
                    "/api/schema/?format=json",
                    headers={"Host": "demo.trycloudflare.com", "X-Forwarded-Proto": "https"},
                )
            finally:
                importlib.reload(root_urls)
                clear_url_caches()

        self.assertEqual(swagger_resp.status_code, 200)
        html = swagger_resp.content.decode("utf-8")
        self.assertIn("<title>SugarCare API</title>", html)
        self.assertIn("persistAuthorization", html)
        self.assertIn("/api/schema/", html)

        self.assertEqual(schema_yaml_resp.status_code, 200)
        self.assertEqual(schema_json_resp.status_code, 200)
        spec = json.loads(schema_json_resp.content)
        self.assertEqual(spec["info"]["title"], "SugarCare API")
        self.assertEqual(len(spec["paths"]), 24)
