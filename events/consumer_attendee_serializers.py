from rest_framework import serializers


class CommunityAttendeeQuerySerializer(serializers.Serializer):
    q = serializers.CharField(required=False, allow_blank=True, max_length=100, trim_whitespace=True)
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=100, default=20)

    def validate(self, attrs):
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError({field: ["This query parameter is not supported."] for field in sorted(unknown)})
        attrs["q"] = attrs.get("q", "").strip()
        return attrs


class CommunityAttendeeProfessionalSerializer(serializers.Serializer):
    job_title = serializers.CharField()
    company = serializers.CharField()


class CommunityAttendeeSerializer(serializers.Serializer):
    directory_id = serializers.UUIDField()
    profile_url = serializers.CharField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    photo_url = serializers.URLField(allow_null=True)
    professional = CommunityAttendeeProfessionalSerializer()


class CommunityAttendeePreviewSerializer(serializers.Serializer):
    discovery_enabled = serializers.BooleanField()
    confirmed_count = serializers.IntegerField(allow_null=True)
    community_confirmed_count = serializers.IntegerField(allow_null=True)
    attendees = CommunityAttendeeSerializer(many=True)
    has_more = serializers.BooleanField()


class CommunityAttendeeListSerializer(serializers.Serializer):
    discovery_enabled = serializers.BooleanField()
    confirmed_count = serializers.IntegerField(allow_null=True)
    community_confirmed_count = serializers.IntegerField(allow_null=True)
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = CommunityAttendeeSerializer(many=True)
