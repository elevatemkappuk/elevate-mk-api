from rest_framework import serializers


class CommunityParticipationProjectionSerializer(serializers.Serializer):
    event = serializers.DictField()
    participation_state = serializers.CharField()
    participation = serializers.DictField(allow_null=True)
    registration = serializers.DictField()
    actions = serializers.DictField()
