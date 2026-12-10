from rest_framework import serializers

from sponsors.models import ArrangementScope, ArrangementStatus, ContributionType, FulfilmentStatus


class ReportingQuerySerializer(serializers.Serializer):
    period = serializers.ChoiceField(
        choices=(
            ("current_year", "Current calendar year"),
            ("selected_year", "Selected calendar year"),
            ("custom", "Custom inclusive date range"),
            ("all", "All available dates"),
        ),
        default="current_year",
        required=False,
    )
    year = serializers.IntegerField(required=False, min_value=1900, max_value=2200)
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False)

    def validate(self, attrs):
        period = attrs.get("period", "current_year")
        has_dates = "start_date" in attrs or "end_date" in attrs
        has_year = "year" in attrs
        if period == "selected_year" and not has_year:
            raise serializers.ValidationError({"year": "Selected-year periods require year."})
        if period != "selected_year" and has_year:
            raise serializers.ValidationError({"year": "year is only valid with period=selected_year."})
        if period == "custom" and ("start_date" not in attrs or "end_date" not in attrs):
            raise serializers.ValidationError({"period": "Custom periods require start_date and end_date."})
        if period != "custom" and has_dates:
            raise serializers.ValidationError({"start_date": "start_date and end_date are only valid with period=custom."})
        if attrs.get("start_date") and attrs.get("end_date") and attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError({"end_date": "end_date cannot precede start_date."})
        return attrs


class ReportingPeriodSerializer(serializers.Serializer):
    key = serializers.CharField()
    start_date = serializers.DateField(allow_null=True)
    end_date = serializers.DateField(allow_null=True)
    semantics = serializers.CharField()


class CountItemSerializer(serializers.Serializer):
    value = serializers.CharField()
    count = serializers.IntegerField(min_value=0)


class SponsorReportingSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField(min_value=0)
    active = serializers.IntegerField(min_value=0)
    archived = serializers.IntegerField(min_value=0)
    classification_counts = CountItemSerializer(many=True, allow_null=True)


class ArrangementReportingSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField(min_value=0)
    by_status = CountItemSerializer(many=True)
    by_scope = CountItemSerializer(many=True)
    by_contribution_type = CountItemSerializer(many=True)


class FinancialReportingSerializer(serializers.Serializer):
    arrangement_count = serializers.IntegerField(min_value=0)
    agreed_amount = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)
    received_amount = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)
    outstanding_amount = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)


class FulfilmentReportingSerializer(serializers.Serializer):
    contributions = CountItemSerializer(many=True)
    elevate_commitments = CountItemSerializer(many=True)
    contribution_estimated_value_gbp = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)
    commitment_estimated_value_gbp = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)


class ExpiryReportingSerializer(serializers.Serializer):
    within_30_days = serializers.IntegerField(min_value=0)
    agreed_amount = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)


class OverdueReportingSerializer(serializers.Serializer):
    balance_count = serializers.IntegerField(min_value=0)
    balance_amount = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)
    commitment_count = serializers.IntegerField(min_value=0)
    commitment_estimated_value_gbp = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)


class NonFinancialReportingSerializer(serializers.Serializer):
    arrangement_count = serializers.IntegerField(min_value=0)
    contribution_count = serializers.IntegerField(min_value=0)
    by_status = CountItemSerializer(many=True)
    estimated_value_gbp = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=True)


class SponsorReportingSerializer(serializers.Serializer):
    period = ReportingPeriodSerializer()
    sponsors = SponsorReportingSummarySerializer()
    arrangements = ArrangementReportingSummarySerializer(allow_null=True)
    financial = FinancialReportingSerializer(allow_null=True)
    fulfilment = FulfilmentReportingSerializer(allow_null=True)
    expiry = ExpiryReportingSerializer(allow_null=True)
    overdue = OverdueReportingSerializer(allow_null=True)
    non_financial = NonFinancialReportingSerializer(allow_null=True)
    financial_data_available = serializers.BooleanField()


REPORTING_STATUS_VALUES = tuple(value for value, _ in ArrangementStatus.choices)
REPORTING_SCOPE_VALUES = tuple(value for value, _ in ArrangementScope.choices)
REPORTING_CONTRIBUTION_VALUES = tuple(value for value, _ in ContributionType.choices)
FULFILMENT_STATUS_VALUES = tuple(value for value, _ in FulfilmentStatus.choices)
