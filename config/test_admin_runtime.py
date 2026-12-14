from django.conf import settings
from django.test import Client, SimpleTestCase


class AdminRuntimeConfigurationTests(SimpleTestCase):
    def test_admin_login_renders_with_collected_static_manifest(self):
        response = Client().get("/admin/login/", secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("csrftoken", response.cookies)
        self.assertRegex(response.content.decode(), r"/static/admin/css/base(?:\.[a-f0-9]+)?\.css")

    def test_request_and_server_errors_are_emitted_to_process_logs(self):
        self.assertEqual(settings.LOGGING["loggers"]["django.request"]["level"], "ERROR")
        self.assertEqual(settings.LOGGING["loggers"]["django.server"]["level"], "INFO")
        self.assertEqual(settings.LOGGING["loggers"]["django.request"]["handlers"], ["console"])
        self.assertFalse(settings.LOGGING["loggers"]["django.request"]["propagate"])
