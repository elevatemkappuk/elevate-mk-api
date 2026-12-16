from rest_framework import serializers


class CommunityReconfirmSerializer(serializers.Serializer):
    reconfirmation_version = serializers.IntegerField(min_value=1)
