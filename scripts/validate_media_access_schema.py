"""Lightweight, database-free validation of the two additive media schemas."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.urls import path
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.validation import validate_schema

from events.views import EventMediaAccessView, EventSeriesMediaAccessView


schema = SchemaGenerator(patterns=[
    path("api/v1/events/<int:pk>/media/<int:media_id>/access/", EventMediaAccessView.as_view()),
    path("api/v1/event-series/<int:pk>/media/<int:media_id>/access/", EventSeriesMediaAccessView.as_view()),
]).get_schema(request=None, public=True)
validate_schema(schema)
for endpoint, definition in schema["paths"].items():
    operation = definition["get"]
    assert operation["security"], "Media access requires session security"
    assert {"200", "401", "403", "404", "503"}.issubset(operation["responses"])
    print(json.dumps({"path": endpoint, "security": operation["security"], "responses": sorted(operation["responses"])}))
projection = schema["components"]["schemas"]["EventMediaAccess"]
assert set(projection["properties"]) == {"delivery", "url", "expires_in"}
print(json.dumps({"validated_media_paths": len(schema["paths"]), "projection_fields": sorted(projection["properties"])}))
