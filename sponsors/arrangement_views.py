from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db.models import CharField, Q, Subquery
from django.db.models.functions import Cast
from django.db.models.functions import Lower
from django.http import Http404
from rest_framework import permissions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from audit.models import AuditEvent
from events.models import Event
from sponsors.arrangement_serializers import (
    ArrangementAmendSerializer,
    ArrangementActivitySerializer,
    ArrangementChildCreateSerializer,
    ArrangementChildPatchSerializer,
    ArrangementChildRepresentationSerializer,
    ArrangementConfirmSerializer,
    ArrangementCreateSerializer,
    ArrangementDraftPatchSerializer,
    ArrangementLifecycleSerializer,
    ArrangementQuerySerializer,
    ArrangementRepresentationSerializer,
    ArrangementRenewSerializer,
    ArrangementPublicRecognitionSerializer,
)
from sponsors.arrangement_services import (
    amend_arrangement,
    close_arrangement,
    confirm_arrangement,
    create_arrangement,
    create_child,
    record_arrangement_denial,
    renew_arrangement,
    set_arrangement_public_recognition,
    update_child,
    update_draft,
)
from sponsors.models import ElevateCommitment, HistoricalEventSponsorshipSource, SponsorshipArrangement, SponsorshipContribution
from sponsors.services import can_manage, classification, is_crm_user, private_projection


class ArrangementAdmissionPermission(permissions.BasePermission):
    message = "You do not have an active operational staff role."

    def has_permission(self, request, view):
        allowed = is_crm_user(getattr(request, "user", None))
        if not allowed:
            record_arrangement_denial(
                request=request,
                operation=f"API_{request.method}_SPONSOR_ARRANGEMENT_ADMISSION",
                reason_code="ACTIVE_CRM_ROLE_REQUIRED",
            )
        return allowed


class ArrangementBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [ArrangementAdmissionPermission]

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        response["Expires"] = "0"
        return response

    def deny(self, *, operation, arrangement_id=None, reason_code="SPONSOR_MANAGEMENT_REQUIRED", detail="You do not have permission to manage sponsorship agreements."):
        record_arrangement_denial(
            request=self.request,
            operation=operation,
            arrangement_id=arrangement_id,
            reason_code=reason_code,
        )
        return Response({"detail": detail}, status=status.HTTP_403_FORBIDDEN)

    @staticmethod
    def validation_error(exc):
        return Response(getattr(exc, "message_dict", {"detail": exc.messages}), status=status.HTTP_400_BAD_REQUEST)


class ArrangementPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def _arrangement_queryset():
    return SponsorshipArrangement.objects.select_related("sponsor", "event", "event_series").prefetch_related(
        "contributions", "elevate_commitments"
    )


def _renewal_lineage(arrangements):
    current = list(arrangements)
    current_ids = {str(item.pk) for item in current}
    if not current_ids:
        return {}
    renewal_events = AuditEvent.objects.filter(
        audit_domain=AuditEvent.Domain.OPERATIONAL,
        entity_type="SponsorshipArrangement",
        metadata__operation="SPONSOR_ARRANGEMENT_RENEWED",
    ).filter(
        Q(entity_id__in=current_ids)
        | Q(metadata__renewed_from_arrangement_id__in=current_ids)
        | Q(metadata__renewed_from_arrangement_id__in=[int(value) for value in current_ids])
    ).only("entity_id", "metadata")
    relation_ids = set()
    relations = []
    for event in renewal_events:
        metadata = event.metadata or {}
        successor_id = str(event.entity_id) if str(event.entity_id).isdigit() else None
        predecessor_id = metadata.get("renewed_from_arrangement_id")
        predecessor_id = str(predecessor_id) if predecessor_id is not None and str(predecessor_id).isdigit() else None
        if successor_id and predecessor_id:
            relation_ids.update((successor_id, predecessor_id))
            relations.append((successor_id, predecessor_id))
    related = {
        str(item.pk): item
        for item in SponsorshipArrangement.objects.select_related("sponsor").filter(pk__in=relation_ids)
    }
    current_by_id = {str(item.pk): item for item in current}
    result = {str(item.pk): {"predecessor": None, "successors": []} for item in current}
    for successor_id, predecessor_id in relations:
        successor = related.get(successor_id) or current_by_id.get(successor_id)
        predecessor = related.get(predecessor_id) or current_by_id.get(predecessor_id)
        if not successor or not predecessor or successor.sponsor_id != predecessor.sponsor_id:
            continue
        if successor_id in current_by_id:
            result[successor_id]["predecessor"] = predecessor
        if predecessor_id in current_by_id and successor not in result[predecessor_id]["successors"]:
            result[predecessor_id]["successors"].append(successor)
    return result


def _serialize(arrangement, request, lineage=None):
    return ArrangementRepresentationSerializer(
        arrangement,
        context={
            "request": request,
            "private_projection": private_projection(request.user),
            "classification_getter": classification,
            "renewal_lineage": lineage if lineage is not None else _renewal_lineage([arrangement]),
        },
    ).data


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangements_list"),
    post=extend_schema(operation_id="sponsor_arrangements_create"),
)
class ArrangementDirectoryView(ArrangementBaseView):
    def get(self, request):
        query = ArrangementQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        queryset = _arrangement_queryset()
        if params.get("sponsor_id"):
            queryset = queryset.filter(sponsor_id=params["sponsor_id"])
        if params.get("scope"):
            queryset = queryset.filter(scope=params["scope"])
        if params.get("status"):
            queryset = queryset.filter(status=params["status"])
        if params.get("contribution_type"):
            queryset = queryset.filter(contribution_type=params["contribution_type"])
        if params.get("event_id"):
            queryset = queryset.filter(event_id=params["event_id"])
        if params.get("event_series_id"):
            queryset = queryset.filter(event_series_id=params["event_series_id"])
        if params.get("q"):
            term = params["q"].strip()
            filters = Q(sponsor__organization_name__icontains=term)
            if private_projection(request.user):
                filters |= Q(agreement_summary__icontains=term)
                filters |= Q(sponsor__first_name__icontains=term) | Q(sponsor__last_name__icontains=term)
            queryset = queryset.filter(filters)
        ordering = params["ordering"]
        if ordering == "sponsor":
            queryset = queryset.order_by(Lower("sponsor__organization_name"), Lower("sponsor__last_name"), "sponsor_id", "id")
        elif ordering == "-sponsor":
            queryset = queryset.order_by(Lower("sponsor__organization_name").desc(), Lower("sponsor__last_name").desc(), "-sponsor_id", "-id")
        elif ordering == "start":
            queryset = queryset.order_by("start_date", "id")
        elif ordering == "created":
            queryset = queryset.order_by("created_at", "id")
        elif ordering == "-created":
            queryset = queryset.order_by("-created_at", "-id")
        else:
            queryset = queryset.order_by("-start_date", "-id")
        arrangements = list(queryset)
        if params.get("effective_status"):
            arrangements = [item for item in arrangements if item.effective_status == params["effective_status"]]
        paginator = ArrangementPagination()
        page = paginator.paginate_queryset(arrangements, request, view=self)
        lineage = _renewal_lineage(page)
        return paginator.get_paginated_response([_serialize(item, request, lineage) for item in page])

    def post(self, request):
        if not can_manage(request.user):
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENTS")
        serializer = ArrangementCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        sponsor = values.pop("sponsor")
        try:
            arrangement = create_arrangement(actor=request.user, request=request, sponsor_id=sponsor.pk, **values)
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENTS")
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_serialize(arrangement, request), status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangements_retrieve"),
    patch=extend_schema(operation_id="sponsor_arrangements_update"),
)
class ArrangementDetailView(ArrangementBaseView):
    def get_object(self, pk):
        try:
            return _arrangement_queryset().get(pk=pk)
        except SponsorshipArrangement.DoesNotExist:
            raise Http404

    def get(self, request, pk):
        return Response(_serialize(self.get_object(pk), request))

    def patch(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation="API_PATCH_SPONSOR_ARRANGEMENT", arrangement_id=pk)
        serializer = ArrangementDraftPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        revision = values.pop("expected_revision")
        try:
            arrangement = update_draft(arrangement_id=pk, actor=request.user, expected_revision=revision, request=request, **values)
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation="API_PATCH_SPONSOR_ARRANGEMENT", arrangement_id=pk)
        return Response(_serialize(arrangement, request))


class ArrangementActivityView(ArrangementBaseView):
    def get(self, request, pk):
        if not SponsorshipArrangement.objects.filter(pk=pk).exists():
            raise Http404

        child_targets = Q(
            entity_type="SponsorshipContribution",
            entity_id__in=Subquery(SponsorshipContribution.objects.filter(arrangement_id=pk).annotate(audit_id=Cast("pk", CharField())).values("audit_id")),
        ) | Q(
            entity_type="ElevateCommitment",
            entity_id__in=Subquery(ElevateCommitment.objects.filter(arrangement_id=pk).annotate(audit_id=Cast("pk", CharField())).values("audit_id")),
        )
        historical_targets = Q(
            entity_type="HistoricalEventSponsorRecognition",
            entity_id__in=Subquery(HistoricalEventSponsorshipSource.objects.filter(arrangement_id=pk).annotate(audit_id=Cast("recognition_id", CharField())).values("audit_id")),
        )
        arrangement_metadata = Q(metadata__arrangement_id=pk) | Q(metadata__arrangement_id=str(pk))
        renewal_metadata = Q(metadata__renewed_from_arrangement_id=pk) | Q(metadata__renewed_from_arrangement_id=str(pk))
        queryset = AuditEvent.objects.filter(
            Q(entity_type="SponsorshipArrangement", entity_id=str(pk))
            | child_targets
            | historical_targets
            | Q(entity_type="SponsorshipAgreementDocument") & arrangement_metadata
            | Q(entity_type__in=("EventSponsorshipExclusion", "EventRecognitionSuppression")) & arrangement_metadata
            | (Q(entity_type="SponsorshipArrangement") & renewal_metadata)
        ).filter(audit_domain=AuditEvent.Domain.OPERATIONAL).select_related("actor_user__person").order_by("-occurred_at", "-id")
        paginator = ArrangementPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        arrangement = SponsorshipArrangement.objects.select_related("event").get(pk=pk)
        event_ids = {str((event.metadata or {}).get("event_id")) for event in page if (event.metadata or {}).get("event_id")}
        events = {str(event.pk): event for event in Event.objects.filter(pk__in=event_ids)} if event_ids else {}
        return paginator.get_paginated_response(ArrangementActivitySerializer(
            list(page),
            many=True,
            context={"private_projection": private_projection(request.user), "request": request,
                     "arrangement": arrangement, "events": events,
                     "renewal_lineage": _renewal_lineage([arrangement])},
        ).data)


class ArrangementPublicRecognitionView(ArrangementBaseView):
    authorize = True

    def post(self, request, pk):
        operation = (
            "API_POST_SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZE"
            if self.authorize else
            "API_POST_SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_WITHDRAW"
        )
        if not can_manage(request.user):
            return self.deny(operation=operation, arrangement_id=pk)
        serializer = ArrangementPublicRecognitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            arrangement, recognitions, audit_operation = set_arrangement_public_recognition(
                arrangement_id=pk,
                actor=request.user,
                authorize=self.authorize,
                request=request,
                **serializer.validated_data,
            )
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation=operation, arrangement_id=pk)
        return Response({
            "arrangement_id": arrangement.pk,
            "revision": arrangement.revision,
            "operation": audit_operation,
            "arrangement": _serialize(arrangement, request),
            "recognition_count": len(recognitions),
            "recognitions": [
                {
                    "id": recognition.pk,
                    "revision": recognition.revision,
                    "public_recognition_authorized": recognition.public_recognition_authorized,
                    "recognition_withdrawn": recognition.recognition_withdrawn,
                }
                for recognition in recognitions
            ],
        })


class ArrangementPublicRecognitionWithdrawalView(ArrangementPublicRecognitionView):
    authorize = False


class ArrangementConfirmView(ArrangementBaseView):
    def post(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_CONFIRM", arrangement_id=pk)
        serializer = ArrangementConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            arrangement = confirm_arrangement(arrangement_id=pk, actor=request.user, request=request, **serializer.validated_data)
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_CONFIRM", arrangement_id=pk)
        return Response(_serialize(arrangement, request))


class ArrangementAmendView(ArrangementBaseView):
    def post(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_AMEND", arrangement_id=pk)
        serializer = ArrangementAmendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        reason = values.pop("reason")
        try:
            arrangement = amend_arrangement(arrangement_id=pk, actor=request.user, request=request, reason=reason, **values)
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_AMEND", arrangement_id=pk)
        return Response(_serialize(arrangement, request))


class ArrangementLifecycleView(ArrangementBaseView):
    forced_action = None

    def post(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_LIFECYCLE", arrangement_id=pk)
        data = request.data.copy()
        if self.forced_action:
            data["action"] = self.forced_action
        serializer = ArrangementLifecycleSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        try:
            arrangement = close_arrangement(arrangement_id=pk, actor=request.user, request=request, **serializer.validated_data)
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_LIFECYCLE", arrangement_id=pk)
        return Response(_serialize(arrangement, request))


class ArrangementTerminateView(ArrangementLifecycleView):
    forced_action = "TERMINATED"


class ArrangementCancelView(ArrangementLifecycleView):
    forced_action = "CANCELLED"


class ArrangementRenewView(ArrangementBaseView):
    def post(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_RENEW", arrangement_id=pk)
        serializer = ArrangementRenewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        revision = values.pop("expected_revision")
        reason = values.pop("reason")
        try:
            arrangement = renew_arrangement(arrangement_id=pk, actor=request.user, expected_revision=revision, reason=reason, request=request, **values)
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation="API_POST_SPONSOR_ARRANGEMENT_RENEW", arrangement_id=pk)
        return Response(_serialize(arrangement, request), status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_children_list"),
    post=extend_schema(operation_id="sponsor_arrangement_children_create"),
)
class ArrangementChildListView(ArrangementBaseView):
    kind = None
    child_model = None

    def _arrangement(self, pk):
        try:
            return SponsorshipArrangement.objects.get(pk=pk)
        except SponsorshipArrangement.DoesNotExist:
            raise Http404

    def get(self, request, pk):
        arrangement = self._arrangement(pk)
        queryset = self.child_model.objects.filter(arrangement=arrangement).order_by("id")
        paginator = ArrangementPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        context = {"private_projection": private_projection(request.user)}
        response = paginator.get_paginated_response(ArrangementChildRepresentationSerializer(page, many=True, context=context).data)
        return response

    def post(self, request, pk):
        if not can_manage(request.user):
            return self.deny(operation=f"API_POST_SPONSOR_ARRANGEMENT_{self.kind.upper()}", arrangement_id=pk)
        serializer = ArrangementChildCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        revision = values.pop("expected_revision")
        try:
            child = create_child(arrangement_id=pk, kind=self.kind, actor=request.user, expected_revision=revision, request=request, **values)
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation=f"API_POST_SPONSOR_ARRANGEMENT_{self.kind.upper()}", arrangement_id=pk)
        return Response(ArrangementChildRepresentationSerializer(child, context={"private_projection": True}).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_children_retrieve"),
    patch=extend_schema(operation_id="sponsor_arrangement_children_update"),
)
class ArrangementChildDetailView(ArrangementBaseView):
    kind = None
    child_model = None

    def get_object(self, pk, child_id):
        try:
            return self.child_model.objects.get(pk=child_id, arrangement_id=pk)
        except self.child_model.DoesNotExist:
            raise Http404

    def get(self, request, pk, child_id):
        child = self.get_object(pk, child_id)
        return Response(ArrangementChildRepresentationSerializer(child, context={"private_projection": private_projection(request.user)}).data)

    def patch(self, request, pk, child_id):
        if not can_manage(request.user):
            return self.deny(operation=f"API_PATCH_SPONSOR_ARRANGEMENT_{self.kind.upper()}", arrangement_id=pk)
        serializer = ArrangementChildPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        revision = values.pop("expected_revision")
        parent_revision = values.pop("expected_arrangement_revision", None)
        try:
            child = update_child(
                arrangement_id=pk, child_id=child_id, kind=self.kind, actor=request.user,
                expected_revision=revision, expected_arrangement_revision=parent_revision,
                request=request, **values,
            )
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}) or "expected_arrangement_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.validation_error(exc)
        except PermissionDenied:
            return self.deny(operation=f"API_PATCH_SPONSOR_ARRANGEMENT_{self.kind.upper()}", arrangement_id=pk)
        return Response(ArrangementChildRepresentationSerializer(child, context={"private_projection": True}).data)


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_contributions_list"),
    post=extend_schema(operation_id="sponsor_arrangement_contributions_create"),
)
class ArrangementContributionListView(ArrangementChildListView):
    kind = "contribution"
    child_model = SponsorshipContribution


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_contributions_retrieve"),
    patch=extend_schema(operation_id="sponsor_arrangement_contributions_update"),
)
class ArrangementContributionDetailView(ArrangementChildDetailView):
    kind = "contribution"
    child_model = SponsorshipContribution


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_commitments_list"),
    post=extend_schema(operation_id="sponsor_arrangement_commitments_create"),
)
class ArrangementCommitmentListView(ArrangementChildListView):
    kind = "commitment"
    child_model = ElevateCommitment


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_commitments_retrieve"),
    patch=extend_schema(operation_id="sponsor_arrangement_commitments_update"),
)
class ArrangementCommitmentDetailView(ArrangementChildDetailView):
    kind = "commitment"
    child_model = ElevateCommitment


@extend_schema_view(
    get=extend_schema(operation_id="sponsorship_arrangements_list"),
    post=extend_schema(operation_id="sponsorship_arrangements_create"),
)
class SponsorshipArrangementDirectoryView(ArrangementDirectoryView):
    pass


@extend_schema_view(
    get=extend_schema(operation_id="sponsorship_arrangements_retrieve"),
    patch=extend_schema(operation_id="sponsorship_arrangements_update"),
)
class SponsorshipArrangementDetailView(ArrangementDetailView):
    pass


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_commitments_alias_list"),
    post=extend_schema(operation_id="sponsor_arrangement_commitments_alias_create"),
)
class SponsorArrangementCommitmentAliasListView(ArrangementCommitmentListView):
    pass


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_arrangement_commitments_alias_retrieve"),
    patch=extend_schema(operation_id="sponsor_arrangement_commitments_alias_update"),
)
class SponsorArrangementCommitmentAliasDetailView(ArrangementCommitmentDetailView):
    pass
