from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from sponsors.reporting_serializers import ReportingQuerySerializer, SponsorReportingSerializer
from sponsors.reporting_services import resolve_reporting_period, sponsor_reporting
from sponsors.services import can_manage
from sponsors.views import SponsorBaseView
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


class SponsorReportingView(SponsorBaseView):
    def get(self, request):
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return self.deny(operation="API_GET_SPONSOR_DASHBOARD", reason_code="EVENTS_READ_REQUIRED", detail="You do not have permission to view Sponsor dashboard data.")
        query = ReportingQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        period = resolve_reporting_period(query.validated_data, timezone.localdate())
        data = sponsor_reporting(
            period=period,
            today=timezone.localdate(),
            include_private=can_manage(request.user),
        )
        return Response(SponsorReportingSerializer(data).data, status=status.HTTP_200_OK)
