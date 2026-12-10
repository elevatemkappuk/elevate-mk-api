from rest_framework import serializers


class PublicSponsorRecognitionSerializer(serializers.Serializer):
    sponsor_id = serializers.IntegerField()
    display_name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    website_url = serializers.URLField(allow_blank=True)
    linkedin_url = serializers.URLField(allow_blank=True, allow_null=True)
    recognition_order = serializers.IntegerField(allow_null=True)
    logo_url = serializers.CharField(allow_null=True)


class PublicRecognitionResponseSerializer(serializers.Serializer):
    results = PublicSponsorRecognitionSerializer(many=True)

