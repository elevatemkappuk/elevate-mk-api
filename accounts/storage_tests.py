from django.test import SimpleTestCase

from config.storage import (
    StorageConfigurationError,
    build_storage_config,
    validate_railway_endpoint_url,
)


class StorageConfigurationTests(SimpleTestCase):
    def test_local_storage_keeps_filesystem_default_and_whitenoise_staticfiles(self):
        storage = build_storage_config(use_s3=False)

        self.assertEqual(
            storage["default"]["BACKEND"],
            "django.core.files.storage.FileSystemStorage",
        )
        self.assertEqual(
            storage["staticfiles"]["BACKEND"],
            "whitenoise.storage.CompressedManifestStaticFilesStorage",
        )

    def test_s3_storage_is_private_signed_and_keeps_whitenoise_staticfiles(self):
        storage = build_storage_config(
            use_s3=True,
            bucket_name="elevate-mk-assets-staging",
            region_name="eu-west-2",
            access_key_id="access-key",
            secret_access_key="secret-key",
            querystring_expire=600,
        )

        self.assertEqual(storage["default"]["BACKEND"], "storages.backends.s3.S3Storage")
        self.assertEqual(storage["default"]["OPTIONS"]["bucket_name"], "elevate-mk-assets-staging")
        self.assertEqual(storage["default"]["OPTIONS"]["region_name"], "eu-west-2")
        self.assertIsNone(storage["default"]["OPTIONS"]["default_acl"])
        self.assertTrue(storage["default"]["OPTIONS"]["querystring_auth"])
        self.assertEqual(storage["default"]["OPTIONS"]["querystring_expire"], 600)
        self.assertEqual(storage["default"]["OPTIONS"]["addressing_style"], "virtual")
        self.assertEqual(
            storage["default"]["OPTIONS"]["object_parameters"],
            {"CacheControl": "private, no-store"},
        )
        self.assertEqual(
            storage["staticfiles"]["BACKEND"],
            "whitenoise.storage.CompressedManifestStaticFilesStorage",
        )

    def test_s3_storage_accepts_path_addressing_style(self):
        storage = build_storage_config(
            use_s3=True,
            bucket_name="elevate-mk-assets-staging",
            region_name="eu-west-2",
            access_key_id="access-key",
            secret_access_key="secret-key",
            addressing_style="path",
        )

        self.assertEqual(storage["default"]["OPTIONS"]["addressing_style"], "path")

    def test_s3_storage_rejects_unknown_addressing_style(self):
        with self.assertRaisesMessage(
            StorageConfigurationError,
            "AWS_S3_ADDRESSING_STYLE must be one of: path, virtual",
        ):
            build_storage_config(
                use_s3=True,
                bucket_name="elevate-mk-assets-staging",
                region_name="eu-west-2",
                access_key_id="access-key",
                secret_access_key="secret-key",
                addressing_style="regional",
            )

    def test_enabled_s3_storage_fails_when_required_configuration_is_missing(self):
        with self.assertRaisesRegex(StorageConfigurationError, "AWS_SECRET_ACCESS_KEY"):
            build_storage_config(
                use_s3=True,
                bucket_name="elevate-mk-assets-staging",
                region_name="eu-west-2",
                access_key_id="access-key",
            )

    def test_explicit_local_backend_does_not_require_provider_credentials(self):
        storage = build_storage_config(backend="local")

        self.assertEqual(storage["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")

    def test_railway_backend_requires_complete_private_s3_configuration(self):
        storage = build_storage_config(
            backend="railway",
            endpoint_url="https://t3.storageapi.dev",
            bucket_name="railway-assets",
            region_name="auto",
            access_key_id="access-key",
            secret_access_key="secret-key",
            querystring_expire=900,
        )

        options = storage["default"]["OPTIONS"]
        self.assertEqual(storage["default"]["BACKEND"], "storages.backends.s3.S3Storage")
        self.assertEqual(options["endpoint_url"], "https://t3.storageapi.dev")
        self.assertTrue(options["querystring_auth"])
        self.assertIsNone(options["default_acl"])
        self.assertFalse(options["file_overwrite"])
        self.assertEqual(options["querystring_expire"], 900)
        self.assertEqual(options["object_parameters"], {"CacheControl": "private, no-store"})

    def test_railway_backend_fails_closed_when_endpoint_is_missing(self):
        with self.assertRaisesRegex(StorageConfigurationError, "MEDIA_STORAGE_ENDPOINT_URL"):
            build_storage_config(
                backend="railway",
                bucket_name="railway-assets",
                region_name="auto",
                access_key_id="access-key",
                secret_access_key="secret-key",
            )

    def test_unknown_provider_fails_closed(self):
        with self.assertRaisesRegex(StorageConfigurationError, "MEDIA_STORAGE_BACKEND"):
            build_storage_config(backend="gcs")

    def test_database_backup_namespace_is_not_accepted_for_media(self):
        with self.assertRaisesRegex(StorageConfigurationError, "database-backups/"):
            build_storage_config(backend="railway", media_namespace="database-backups/")

        for namespace in ("/database-backups", "database-backups/archive/", "database-backups\\archive"):
            with self.assertRaisesRegex(StorageConfigurationError, "database-backups/"):
                build_storage_config(backend="railway", media_namespace=namespace)

    def test_railway_endpoint_requires_https_and_storageapi_hostname(self):
        self.assertEqual(validate_railway_endpoint_url("https://t3.storageapi.dev/"), "https://t3.storageapi.dev")

        for endpoint in (
            "http://t3.storageapi.dev",
            "https://evil.example.test",
            "https://user:secret@t3.storageapi.dev",
            "https://t3.storageapi.dev?redirect=elsewhere",
            "https://t3.storageapi.dev/storage",
        ):
            with self.assertRaisesRegex(StorageConfigurationError, "MEDIA_STORAGE_ENDPOINT_URL"):
                validate_railway_endpoint_url(endpoint)
