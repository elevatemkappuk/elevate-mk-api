from rest_framework import serializers


class CommunityMyEventsSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=("upcoming", "past", "cancelled"))
    event = serializers.DictField()
    participation_state = serializers.CharField()
    participation = serializers.DictField()
    registration = serializers.DictField()
    actions = serializers.DictField()


class CommunityMyEventsResponseSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    results = CommunityMyEventsSerializer(many=True)
