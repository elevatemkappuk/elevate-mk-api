import logging

from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db.models import CharField, Q, Subquery
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.http import Http404
from rest_framework import permissions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from audit.models import AuditEvent
from events.models import Event
from sponsors.models import HistoricalEventSponsorRecognition, SponsorshipArrangement, Sponsor
from sponsors.serializers import (
    SponsorActivitySerializer, SponsorCreateSerializer, SponsorLifecycleSerializer,
    SponsorQuerySerializer, SponsorRepresentationSerializer, SponsorUpdateSerializer,
)
from sponsors.services import (
    can_archive, can_manage, change_lifecycle, classification, create_sponsor,
    duplicate_summaries, find_duplicate_candidates, is_crm_user, private_projection,
    record_sponsor_denial, update_sponsor,
)

logger = logging.getLogger(__name__)


class SponsorAdmissionPermission(permissions.BasePermission):
    message = "You do not have an active operational staff role."

    def has_permission(self, request, view):
        allowed = is_crm_user(getattr(request, "user", None))
        if not allowed:
            record_sponsor_denial(
                request=request,
                operation=f"API_{request.method}_SPONSOR_ADMISSION",
                reason_code="ACTIVE_CRM_ROLE_REQUIRED",
            )
        return allowed


class SponsorBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [SponsorAdmissionPermission]

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        response["Expires"] = "0"
        return response

    def deny(self, *, operation, sponsor_id=None, reason_code="CAPABILITY_REQUIRED", detail="You do not have permission to access Sponsors."):
        record_sponsor_denial(request=self.request, operation=operation, sponsor_id=sponsor_id, reason_code=reason_code)
        return Response({"detail": detail}, status=status.HTTP_403_FORBIDDEN)

    @staticmethod
    def error(exc):
        return Response(getattr(exc, "message_dict", {"detail": exc.messages}), status=status.HTTP_400_BAD_REQUEST)


class SponsorPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def _serialize(sponsor, user, request):
    return SponsorRepresentationSerializer(
        sponsor,
        context={"request": request, "private_projection": private_projection(user), "classification_getter": classification},
    ).data


@extend_schema_view(
    get=extend_schema(operation_id="sponsors_list"),
    post=extend_schema(operation_id="sponsors_create"),
)
class SponsorDirectoryView(SponsorBaseView):
    def get(self, request):
        query = SponsorQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        queryset = Sponsor.objects.all()
        if params["lifecycle"] == "active":
            queryset = queryset.filter(is_archived=False)
        elif params["lifecycle"] == "archived":
            queryset = queryset.filter(is_archived=True)
        if params.get("sponsor_type"):
            queryset = queryset.filter(sponsor_type=params["sponsor_type"])
        if params.get("q"):
            term = params["q"].strip()
            filters = Q(organization_name__icontains=term) | Q(description__icontains=term) | Q(industry__icontains=term) | Q(location__icontains=term)
            if private_projection(request.user):
                filters |= Q(first_name__icontains=term) | Q(last_name__icontains=term) | Q(individual_email__icontains=term) | Q(individual_phone__icontains=term) | Q(organization_representative_name__icontains=term) | Q(organization_contact_email__icontains=term)
            queryset = queryset.filter(filters)
        ordering = params["ordering"]
        if ordering == "name":
            queryset = queryset.order_by("organization_name", "last_name", "first_name", "id")
        elif ordering == "-name":
            queryset = queryset.order_by("-organization_name", "-last_name", "-first_name", "-id")
        elif ordering == "created":
            queryset = queryset.order_by("created_at", "id")
        else:
            queryset = queryset.order_by("-created_at", "-id")
        sponsors = list(queryset.prefetch_related("arrangements"))
        if params.get("classification"):
            sponsors = [s for s in sponsors if classification(s) == params["classification"]]
        paginator = SponsorPagination()
        page = paginator.paginate_queryset(sponsors, request, view=self)
        return paginator.get_paginated_response([_serialize(s, request.user, request) for s in page])

    def post(self, request):
        if not can_manage(request.user):
            return self.deny(operation="API_POST_SPONSORS", reason_code="SPONSOR_MANAGEMENT_REQUIRED", detail="You do not have permission to manage Sponsors.")
        serializer = SponsorCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        confirm = values.pop("confirm_distinct", False)
        token = values.pop("duplicate_confirmation", None)
        matches, review_token = find_duplicate_candidates(values)
        if matches and not confirm:
            return Response({"code": "DUPLICATE_REVIEW_REQUIRED", "detail": "Review possible duplicate Sponsors before creating.",
                             "candidates": duplicate_summaries(matches), "confirmation_token": review_token}, status=status.HTTP_409_CONFLICT)
        try:
            sponsor = create_sponsor(actor=request.user, request=request, confirm_distinct=confirm,
                                     duplicate_confirmation=token, **values)
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSORS", reason_code="SPONSOR_MANAGEMENT_REQUIRED", detail="You do not have permission to manage Sponsors.")
        except DjangoValidationError as exc:
            return self.error(exc)
        return Response(_serialize(sponsor, request.user, request), status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="sponsors_retrieve"),
    patch=extend_schema(operation_id="sponsors_update"),
)
class SponsorDetailView(SponsorBaseView):
    def get_object(self, pk):
        try:
            return Sponsor.objects.prefetch_related("arrangements").get(pk=pk)
        except Sponsor.DoesNotExist:
            raise Http404

    def get(self, request, pk):
        return Response(_serialize(self.get_object(pk), request.user, request))

    def patch(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation="API_PATCH_SPONSOR", sponsor_id=pk, reason_code="SPONSOR_MANAGEMENT_REQUIRED", detail="You do not have permission to manage Sponsors.")
        current = self.get_object(pk)
        serializer = SponsorUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        revision = values.pop("expected_revision")
        confirm = values.pop("confirm_distinct", False)
        token = values.pop("duplicate_confirmation", None)
        matches, review_token = find_duplicate_candidates({**current.__dict__, **values}, exclude_id=pk)
        if matches and not confirm:
            return Response({"code": "DUPLICATE_REVIEW_REQUIRED", "detail": "Review possible duplicate Sponsors before updating.", "candidates": duplicate_summaries(matches), "confirmation_token": review_token}, status=status.HTTP_409_CONFLICT)
        try:
            sponsor = update_sponsor(sponsor=current, actor=request.user, request=request,
                                     expected_revision=revision, confirm_distinct=confirm,
                                     duplicate_confirmation=token, **values)
        except Sponsor.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny(operation="API_PATCH_SPONSOR", sponsor_id=pk, reason_code="SPONSOR_MANAGEMENT_REQUIRED", detail="You do not have permission to manage Sponsors.")
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        return Response(_serialize(sponsor, request.user, request))


class SponsorLifecycleView(SponsorBaseView):
    def post(self, request, pk):
        if not can_archive(request.user):
            return self.deny(operation="API_POST_SPONSOR_LIFECYCLE", sponsor_id=pk, reason_code="CRM_ADMIN_REQUIRED", detail="Only CRM administrators may archive or restore Sponsors.")
        serializer = SponsorLifecycleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            sponsor = change_lifecycle(sponsor=Sponsor.objects.get(pk=pk), actor=request.user, request=request,
                                       **serializer.validated_data)
        except Sponsor.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSOR_LIFECYCLE", sponsor_id=pk, reason_code="CRM_ADMIN_REQUIRED", detail="Only CRM administrators may archive or restore Sponsors.")
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        return Response(_serialize(sponsor, request.user, request))


class SponsorActivityView(SponsorBaseView):
    def get(self, request, pk):
        if not Sponsor.objects.filter(pk=pk).exists():
            raise Http404
        # Sponsor branding is intentionally audited against the immutable
        # branding row so historical asset references retain their own audit
        # target. Include those events in the parent Sponsor projection using
        # the trusted sponsor_id written by the branding services. This keeps
        # the audit append-only and avoids fabricating duplicate Sponsor rows.
        # AuditEvent.entity_id is a varchar because audit events cover entities
        # with both numeric and non-numeric identifiers.  Keep the comparison
        # database-side, but cast owned model primary keys to that convention
        # before using them in entity_id subqueries.
        arrangement_ids = SponsorshipArrangement.objects.filter(sponsor_id=pk).annotate(
            audit_id=Cast("pk", output_field=CharField())
        ).values("audit_id")
        recognition_ids = HistoricalEventSponsorRecognition.objects.filter(sponsor_id=pk).annotate(
            audit_id=Cast("pk", output_field=CharField())
        ).values("audit_id")
        queryset = AuditEvent.objects.annotate(
            audit_arrangement_id=KeyTextTransform("arrangement_id", "metadata")
        ).filter(
            Q(entity_type="Sponsor", entity_id=str(pk))
            | Q(entity_type="SponsorBranding", metadata__sponsor_id=pk)
            | Q(entity_type="SponsorshipArrangement", entity_id__in=Subquery(arrangement_ids))
            | Q(audit_arrangement_id__in=Subquery(arrangement_ids))
            | Q(entity_type="HistoricalEventSponsorRecognition", entity_id__in=Subquery(recognition_ids))
        ).select_related("actor_user__person").order_by("-occurred_at", "-id").distinct()
        paginator = SponsorPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        page_items = list(page)
        arrangement_map = {
            str(item.pk): item for item in SponsorshipArrangement.objects.select_related("event").filter(
                pk__in={str((event.metadata or {}).get("arrangement_id")) for event in page_items if (event.metadata or {}).get("arrangement_id")}
                | {str(event.entity_id) for event in page_items if event.entity_type == "SponsorshipArrangement"}
                | {str((event.metadata or {}).get("renewed_from_arrangement_id")) for event in page_items if (event.metadata or {}).get("renewed_from_arrangement_id")}
            )
        }
        event_ids = {str((event.metadata or {}).get("event_id")) for event in page_items if (event.metadata or {}).get("event_id")}
        event_ids.update(str(item.event_id) for item in arrangement_map.values() if item.event_id)
        event_map = {str(item.pk): item for item in Event.objects.filter(pk__in=event_ids)}
        historical_map = {
            str(item.pk): item for item in HistoricalEventSponsorRecognition.objects.select_related("event").prefetch_related(
                "source_arrangements__arrangement"
            ).filter(pk__in={str(event.entity_id) for event in page_items if event.entity_type == "HistoricalEventSponsorRecognition"})
        }
        return paginator.get_paginated_response(SponsorActivitySerializer(
            page_items, many=True, context={"private_projection": private_projection(request.user), "request": request,
                                            "arrangements": arrangement_map, "events": event_map, "historical": historical_map}
        ).data)

