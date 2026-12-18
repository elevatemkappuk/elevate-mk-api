from django.core.exceptions import ObjectDoesNotExist, PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from django.db.models import Count, Exists, F, OuterRef, Q, Window
from django.db.models.functions import RowNumber
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.views import APIView
from audit.models import AuditEvent
from audit.services import record_authorization_denial

from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.credentials import CredentialInfrastructureUnavailable
from events.registration_services import (
    cancel_registration, cancel_staff_participation, evaluate_ticket_validity, override_registration_lifecycle,
    register_staff_participation, replace_ticket, request_reconfirmation,
    resend_ticket_notification, registration_metrics, staff_reconfirm_contact, update_registration_config,
    preview_eligibility_policy_impact, confirm_eligibility_policy_impact,
    effective_registration_lifecycle,
    staff_registration_eligibility, staff_rejoin_action_eligibility,
    staff_reconfirmation_action_eligibility,
    cancellation_action_eligibility,
    override_registration_config,
)
from events.services import event_attendee_discovery_config_payload, update_event_attendee_discovery_config
from events.staff_registration_serializers import (
    EligibilityImpactConfirmSerializer, EligibilityImpactPreviewSerializer, EventAttendeeDiscoveryConfigResponseSerializer, EventAttendeeDiscoveryConfigSerializer, EventRegistrationConfigSerializer, EventRegistrationOverrideSerializer, ParticipationCommandSerializer,
    ParticipationProjectionSerializer, StaffParticipationCreateSerializer,
)
from events.views import EventsBaseView, permitted
from accounts.models import User
from people.models import Person
from people.querying import person_search_condition
from people.serializers import PersonDirectoryListSerializer
from staff_access.models import CapabilityDefinition
from notifications.models import TransactionalEmailJob


EVENT_NOTIFICATION_JOB_TYPES = (
    TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
    TransactionalEmailJob.JobType.EVENT_TICKET,
)
SAFE_NOTIFICATION_ERROR_CATEGORIES = {
    "EVENT_NOTIFICATION_NOT_ACTIVE": "event_delivery_disabled",
    "EVENT_NOTIFICATION_OBSOLETE": "obsolete_notification",
    "EVENT_NOTIFICATION_PARTICIPATION_MISSING": "participation_unavailable",
    "EVENT_NOTIFICATION_TICKET_NOT_CURRENT": "ticket_not_current",
    "EVENT_NOTIFICATION_VERSION_MISMATCH": "notification_version_obsolete",
    "EVENT_NOTIFICATION_RECIPIENT_MISSING": "recipient_unavailable",
    "EVENT_NOTIFICATION_RENDER_FAILED": "render_failed",
    "TRANSACTIONAL_EMAIL_CONFIGURATION": "provider_configuration",
    "TRANSACTIONAL_EMAIL_OUTCOME_UNCERTAIN": "delivery_uncertain",
    "STALE_PROCESSING": "delivery_uncertain",
}


def _notification_jobs_queryset():
    return TransactionalEmailJob.objects.filter(
        job_type__in=EVENT_NOTIFICATION_JOB_TYPES,
    ).select_related("ticket").order_by("created_at", "pk")


NOTIFICATION_HISTORY_DEFAULT_LIMIT = 100


def _notification_history_payload(participation, *, limit=NOTIFICATION_HISTORY_DEFAULT_LIMIT, offset=0):
    jobs = getattr(participation, "event_notification_jobs", None)
    if jobs is None:
        queryset = _notification_jobs_queryset().filter(participation=participation)
        total = queryset.count()
        jobs = list(queryset.order_by("-created_at", "-pk")[offset:offset + limit])
    else:
        total = getattr(participation, "event_notification_jobs_total", len(jobs))
        jobs = list(jobs)[offset:offset + limit]
    return [{
        "notification_id": job.pk,
        "notification_kind": job.notification_kind,
        "status": job.status,
        "resource_version": job.resource_version,
        "ticket_reference": str(job.ticket.public_id) if job.ticket_id and job.ticket is not None else None,
        "created_at": job.created_at,
        "processing_started_at": job.processing_started_at,
        "provider_accepted_at": job.sent_at,
        "completed_at": job.completed_at,
        "available_at": job.available_at if job.status == TransactionalEmailJob.Status.PENDING else None,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "failure_category": SAFE_NOTIFICATION_ERROR_CATEGORIES.get(
            job.last_error_code,
            "delivery_failed" if job.last_error_code else None,
        ),
    } for job in jobs], total


def _attach_bounded_notification_history(participations, *, limit=NOTIFICATION_HISTORY_DEFAULT_LIMIT):
    """Batch-load bounded history for a page without materializing all jobs."""
    participations = list(participations)
    participation_ids = [item.pk for item in participations]
    if not participation_ids:
        return participations
    jobs = TransactionalEmailJob.objects.filter(
        participation_id__in=participation_ids,
        job_type__in=EVENT_NOTIFICATION_JOB_TYPES,
    ).select_related("ticket").annotate(
        history_row=Window(
            expression=RowNumber(),
            partition_by=[F("participation_id")],
            order_by=[F("created_at").desc(), F("pk").desc()],
        )
    ).filter(history_row__lte=limit).order_by("participation_id", "-created_at", "-pk")
    totals = dict(TransactionalEmailJob.objects.filter(
        participation_id__in=participation_ids,
        job_type__in=EVENT_NOTIFICATION_JOB_TYPES,
    ).values("participation_id").annotate(total=Count("pk")).values_list("participation_id", "total"))
    grouped = {}
    for job in jobs:
        grouped.setdefault(job.participation_id, []).append(job)
    for item in participations:
        item.event_notification_jobs = grouped.get(item.pk, [])
        item.event_notification_jobs_total = totals.get(item.pk, 0)
    return participations


def _validation(exc):
    detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
    stale = isinstance(detail, dict) and any(key in detail for key in ("revision", "registration_version", "reconfirmation_version", "eligibility_impact"))
    return Response(detail, status=status.HTTP_409_CONFLICT if stale else status.HTTP_400_BAD_REQUEST)


def _credential_service_unavailable():
    """Return a safe response without exposing credential configuration details."""
    return Response(
        {
            "detail": "Ticket registration is temporarily unavailable. Please try again later.",
            "code": "ticket_credential_infrastructure_unavailable",
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _participation_denial(request, *, operation, entity_id=None):
    record_authorization_denial(
        request=request,
        actor=getattr(request, "user", None),
        entity_type="EventParticipation",
        entity_id=entity_id,
        operation=operation,
    )
    return Response({"detail": "You do not have the required capability."}, status=403)


def _attendee_discovery_denial(request, *, entity_id):
    record_authorization_denial(
        request=request,
        actor=getattr(request, "user", None),
        entity_type="EventAttendeeDiscoveryConfig",
        entity_id=entity_id,
        operation="attendee_discovery_config",
    )
    return Response({"detail": "You do not have the required capability."}, status=403)


def _config_payload(config):
    if config is None:
        return None
    return {
        "id": config.pk, "registration_method": config.registration_method,
        "eligibility_policy": config.eligibility_policy, "capacity": config.capacity,
        "registration_open_at": config.registration_open_at,
        "registration_close_at": config.registration_close_at,
        "cancellation_deadline": config.cancellation_deadline,
        "is_paused": config.is_paused, "revision": config.revision,
    }


def _ticket_payload(ticket):
    if ticket is None:
        return None
    # Dynamic validity belongs to the current ticket only.  Historical rows
    # retain their immutable terminal status and must not inherit the current
    # participation's reconfirmation, identity or Event restrictions.
    if ticket.is_current:
        validity = evaluate_ticket_validity(ticket=ticket)
        effective_valid = validity["valid"]
        invalidity_reasons = list(validity["reasons"])
    else:
        effective_valid = False
        invalidity_reasons = []
    effective_status = ticket.status
    if ticket.is_current and not effective_valid and ticket.status == Ticket.Status.ISSUED:
        effective_status = Ticket.Status.REVOKED

    recorded_reason = None
    if ticket.status == Ticket.Status.REPLACED:
        recorded_reason = "ticket_replaced"
    elif ticket.status == Ticket.Status.REVOKED:
        audits = AuditEvent.objects.filter(
            entity_type="EventParticipation",
            entity_id=str(ticket.participation_id),
            action=AuditEvent.Action.EVENT_TICKET_INVALIDATED,
        ).order_by("-occurred_at")[:20]
        for audit in audits:
            metadata = audit.metadata or {}
            if metadata.get("ticket_public_id") == str(ticket.public_id):
                recorded_reason = metadata.get("reason")
                break
        if recorded_reason is None and ticket.revoked_at is not None:
            # Compatibility for older audit rows created before the ticket
            # identifier was included in invalidation metadata.
            for audit in audits:
                if abs((audit.occurred_at - ticket.revoked_at).total_seconds()) <= 5:
                    recorded_reason = (audit.metadata or {}).get("reason")
                    break
    return {
        "public_id": str(ticket.public_id), "status": ticket.status,
        "effective_status": effective_status,
        "is_current": ticket.is_current, "effective_valid": effective_valid,
        "invalidity_reasons": invalidity_reasons,
        "recorded_reason": recorded_reason,
        "created_at": ticket.created_at, "replaced_at": ticket.replaced_at,
        "revoked_at": ticket.revoked_at,
    }


def _participation_payload(participation, *, include_contact=False):
    person = participation.person
    tickets = list(participation.tickets.all())
    current = next((ticket for ticket in tickets if ticket.is_current), None)
    history, history_total = _notification_history_payload(participation)
    return {
        "id": participation.pk, "event_id": participation.event_id,
        "event": {"id": participation.event_id, "name": participation.event.name, "start_at": participation.event.start_at, "status": participation.event.status},
        "person": {"id": person.pk, "first_name": person.first_name, "last_name": person.last_name, "primary_email": person.primary_email if include_contact else None, "community_profile_exists": _community_profile_exists(person)},
        "status": participation.status, "registration_lifecycle": effective_registration_lifecycle(participation=participation),
        "registration_method": participation.registration_method,
        "registration_version": participation.registration_version,
        "reconfirmation_version": participation.reconfirmation_version,
        "reconfirmation_deadline": None if participation.event.status == Event.Status.CANCELLED else participation.reconfirmation_deadline,
        "registered_at": participation.registered_at, "ticket": _ticket_payload(current),
        "ticket_history": [_ticket_payload(ticket) for ticket in tickets],
        "notification_history": history,
        "notification_history_total": history_total,
        "notification_history_truncated": history_total > len(history),
        "action_eligibility": {
            "staff_reconfirmation": staff_reconfirmation_action_eligibility(participation=participation),
            "cancellation": cancellation_action_eligibility(participation=participation),
            "rejoin": staff_rejoin_action_eligibility(participation=participation),
        },
    }


def _community_profile_exists(person):
    try:
        return person.community_profile is not None
    except ObjectDoesNotExist:
        return False


class StaffRegistrationConfigView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request):
            return _participation_denial(request, operation="registration_config_read", entity_id=pk)
        event = get_object_or_404(Event, pk=pk)
        config = EventRegistrationConfig.objects.filter(event=event).first()
        return Response({"event_id": event.pk, "config": _config_payload(config)})

    def patch(self, request, pk):
        serializer = EventRegistrationConfigSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            config = update_registration_config(event_id=pk, actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=pk, operation="registration_config_update")
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation(exc)
        return Response({"event_id": int(pk), "config": _config_payload(config)})


class StaffEventAttendeeDiscoveryConfigView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return _attendee_discovery_denial(request, entity_id=pk)
        event = get_object_or_404(Event, pk=pk)
        payload = event_attendee_discovery_config_payload(event=event)
        return Response(EventAttendeeDiscoveryConfigResponseSerializer(payload).data, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return _attendee_discovery_denial(request, entity_id=pk)
        serializer = EventAttendeeDiscoveryConfigSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            event, config = update_event_attendee_discovery_config(
                event_id=pk,
                actor=request.user,
                is_enabled=serializer.validated_data["is_enabled"],
                expected_revision=serializer.validated_data["revision"],
                request=request,
            )
        except DjangoPermissionDenied:
            return _attendee_discovery_denial(request, entity_id=pk)
        except DjangoValidationError as exc:
            return _validation(exc)
        payload = event_attendee_discovery_config_payload(event=event, config=config)
        return Response(EventAttendeeDiscoveryConfigResponseSerializer(payload).data, status=status.HTTP_200_OK)


class StaffEligibilityImpactPreviewView(EventsBaseView, APIView):
    def post(self, request, pk):
        serializer = EligibilityImpactPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = preview_eligibility_policy_impact(
                event_id=pk,
                actor=request.user,
                request=request,
                **serializer.validated_data,
            )
        except DjangoPermissionDenied as exc:
            return _participation_denial(request, operation="eligibility_impact_preview", entity_id=pk)
        except DjangoValidationError as exc:
            return _validation(exc)
        return Response(result)


class StaffEligibilityImpactConfirmView(EventsBaseView, APIView):
    def post(self, request, pk):
        serializer = EligibilityImpactConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = confirm_eligibility_policy_impact(
                event_id=pk,
                actor=request.user,
                request=request,
                **serializer.validated_data,
            )
        except DjangoPermissionDenied as exc:
            return _participation_denial(request, operation="eligibility_impact_confirm", entity_id=pk)
        except DjangoValidationError as exc:
            return _validation(exc)
        return Response(result)


class StaffRegistrationPersonSearchView(EventsBaseView, APIView):
    """Authoritative Person projection for staff registration selection."""

    class Pagination(PageNumberPagination):
        page_size = 25
        page_size_query_param = "page_size"
        max_page_size = 25

    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE, request):
            return _participation_denial(request, operation="registration_person_search", entity_id=pk)
        if not hasattr(request, "query_params"):
            request.query_params = request.GET
        get_object_or_404(Event, pk=pk)
        query = request.query_params.get("q", "").strip()
        queryset = Person.objects.select_related("membership", "professional_profile", "user", "community_profile").filter(
            archived_at__isnull=True,
        ).exclude(record_type=Person.RecordType.TECHNICAL)
        if query:
            queryset = queryset.filter(person_search_condition(
                query,
                allow_contact_search=permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request),
            ))
        queryset = queryset.order_by("last_name", "first_name", "pk")
        paginator = self.Pagination()
        page = list(paginator.paginate_queryset(queryset, request, view=self))
        participation_by_person = {
            participation.person_id: participation
            for participation in EventParticipation.objects.filter(
                event_id=pk,
                person_id__in=[person.pk for person in page],
            )
        }
        rows = PersonDirectoryListSerializer(page, many=True, context={"request": request}).data
        for row, person in zip(rows, page):
            row["registration_eligibility"] = staff_registration_eligibility(
                participation=participation_by_person.get(person.pk),
            )
        return paginator.get_paginated_response(rows)


class StaffRegistrationConfigOverrideView(EventsBaseView, APIView):
    def post(self, request, pk):
        serializer = EventRegistrationOverrideSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        justification = values.pop("justification")
        try:
            config = override_registration_config(event_id=pk, actor=request.user, request=request, justification=justification, **values)
        except DjangoPermissionDenied as exc:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=pk, operation="registration_config_override")
            return Response({"detail": str(exc)}, status=403)
        except (DjangoValidationError, ValueError) as exc:
            return _validation(exc)
        return Response({"event_id": int(pk), "config": _config_payload(config)})


class StaffEventParticipantsView(EventsBaseView, APIView):
    class Pagination(PageNumberPagination):
        page_size = 25
        page_size_query_param = "page_size"
        max_page_size = 100

    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request):
            return _participation_denial(request, operation="participants_read", entity_id=pk)
        if not hasattr(request, "query_params"):
            request.query_params = request.GET
        event = get_object_or_404(Event, pk=pk)
        base_queryset = EventParticipation.objects.select_related("person__user", "person__community_profile").prefetch_related(
            "tickets",
        ).filter(event=event)
        queryset = base_queryset
        query_params = getattr(request, "query_params", request.GET)
        query = query_params.get("q", "").strip()
        lifecycle = query_params.get("lifecycle")
        registration_method = query_params.get("registration_method")
        ticket_status = query_params.get("ticket_status")
        if query:
            queryset = queryset.filter(person_search_condition(
                query,
                prefix="person__",
                allow_contact_search=permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request),
            ))
        if lifecycle:
            now = timezone.now()
            if lifecycle == "HISTORICAL":
                queryset = queryset.filter(registration_lifecycle__isnull=True)
            elif lifecycle not in {value for value, _label in EventParticipation.RegistrationLifecycle.choices}:
                return Response({"detail": "Unsupported registration status filter."}, status=status.HTTP_400_BAD_REQUEST)
            elif lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
                queryset = queryset.filter(
                    registration_lifecycle=lifecycle,
                    reconfirmation_deadline__gt=now,
                )
            elif lifecycle == EventParticipation.RegistrationLifecycle.EXPIRED:
                queryset = queryset.filter(
                    Q(registration_lifecycle=EventParticipation.RegistrationLifecycle.EXPIRED)
                    | Q(registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION, reconfirmation_deadline__lte=now)
                )
            else:
                queryset = queryset.filter(registration_lifecycle=lifecycle)
        if registration_method:
            if registration_method not in {value for value, _label in EventParticipation.RegistrationMethod.choices}:
                return Response({"detail": "Unsupported registration source filter."}, status=status.HTTP_400_BAD_REQUEST)
            queryset = queryset.filter(registration_method=registration_method)
        if ticket_status:
            if ticket_status not in {"VALID", "SUSPENDED", "NONE"}:
                return Response({"detail": "Unsupported ticket status filter."}, status=status.HTTP_400_BAD_REQUEST)
            current_ticket = Ticket.objects.filter(participation_id=OuterRef("pk"), is_current=True)
            issued_ticket = current_ticket.filter(status=Ticket.Status.ISSUED)
            queryset = queryset.annotate(has_current_ticket=Exists(current_ticket), has_current_issued_ticket=Exists(issued_ticket))
            if ticket_status == "NONE":
                queryset = queryset.filter(has_current_ticket=False)
            else:
                valid_ids = queryset.none() if event.status in {Event.Status.CANCELLED, Event.Status.COMPLETED} or event.is_archived else queryset.filter(
                    has_current_issued_ticket=True,
                    registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
                ).filter(
                    Q(registration_expires_at__isnull=True) | Q(registration_expires_at__gt=timezone.now()),
                    Q(reconfirmation_deadline__isnull=True) | Q(reconfirmation_deadline__gt=timezone.now()),
                    Q(person__archived_at__isnull=True),
                    Q(person__user__isnull=True) | Q(person__user__is_active=True, person__user__account_lifecycle_state=User.AccountLifecycleState.ACTIVE),
                ).values("pk")
                queryset = queryset.filter(pk__in=valid_ids) if ticket_status == "VALID" else queryset.filter(has_current_ticket=True).exclude(pk__in=valid_ids)
        paginator = self.Pagination()
        page = paginator.paginate_queryset(queryset.order_by("person__last_name", "person__first_name", "pk"), request, view=self)
        include_contact = permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request)
        rows = [_participation_payload(item, include_contact=include_contact) for item in _attach_bounded_notification_history(page)]
        metrics = registration_metrics(event_id=event.pk)
        config = EventRegistrationConfig.objects.filter(event=event).first()
        occupied = metrics["occupied_capacity"]
        summary = {
            **metrics,
            "capacity": config.capacity if config else None,
            "remaining_capacity": None if event.status == Event.Status.CANCELLED else (
                max(config.capacity - occupied, 0) if config and config.capacity is not None else None
            ),
        }
        response = paginator.get_paginated_response(rows)
        response.data["summary"] = summary
        return response

    def post(self, request, pk):
        serializer = StaffParticipationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            participation, ticket = register_staff_participation(event_id=pk, actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=pk, operation="participants_create")
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation(exc)
        except CredentialInfrastructureUnavailable:
            return _credential_service_unavailable()
        participation = EventParticipation.objects.select_related("person", "person__community_profile").prefetch_related(
            "tickets",
        ).get(pk=participation.pk)
        return Response(_participation_payload(participation, include_contact=permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request)), status=201)


class StaffParticipationCommandView(EventsBaseView, APIView):
    def get(self, request, participation_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request):
            return _participation_denial(request, operation="participation_read", entity_id=participation_id)
        item = get_object_or_404(EventParticipation.objects.select_related("person__user", "person__community_profile").prefetch_related("tickets"), pk=participation_id)
        return Response(_participation_payload(item, include_contact=permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request)))

    def post(self, request, participation_id, action):
        serializer = ParticipationCommandSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            if action == "cancel":
                result = cancel_staff_participation(participation_id=participation_id, actor=request.user, request=request)
            elif action == "override-cancel":
                result = override_registration_lifecycle(participation_id=participation_id, target_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED, actor=request.user, request=request, justification=values.get("justification", ""))
            elif action == "reconfirm":
                result = staff_reconfirm_contact(participation_id=participation_id, actor=request.user, request=request, justification=values.get("justification", ""))
            elif action == "request-reconfirmation":
                result = request_reconfirmation(participation_id=participation_id, actor=request.user, request=request, expected_registration_version=values.get("expected_registration_version"))
            elif action == "replace-ticket":
                result = replace_ticket(participation_id=participation_id, actor=request.user, request=request, justification=values.get("justification", ""))
            elif action == "resend-ticket":
                result = resend_ticket_notification(participation_id=participation_id, actor=request.user, request=request)
            elif action == "override":
                result = override_registration_lifecycle(participation_id=participation_id, target_lifecycle=values.get("target_lifecycle", ""), actor=request.user, request=request, justification=values.get("justification", ""))
            else:
                return Response({"detail": "Unsupported participation action."}, status=404)
        except DjangoPermissionDenied as exc:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=participation_id, operation=f"participation_{action}")
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation(exc)
        except CredentialInfrastructureUnavailable:
            return _credential_service_unavailable()
        item = EventParticipation.objects.select_related("person").prefetch_related(
            "tickets",
        ).get(pk=participation_id)
        return Response(_participation_payload(item, include_contact=permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request)))


@extend_schema_view(post=extend_schema(operation_id="participations_command"))
class StaffParticipationActionView(StaffParticipationCommandView):
    pass


@extend_schema_view(get=extend_schema(operation_id="participations_retrieve"))
class StaffParticipationDetailView(StaffParticipationCommandView):
    pass


class StaffPersonEventParticipationView(EventsBaseView, APIView):
    def get(self, request, person_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request):
            return _participation_denial(request, operation="person_participations_read", entity_id=person_id)
        get_object_or_404(Person, pk=person_id)
        rows = EventParticipation.objects.select_related("event", "person__user").prefetch_related("tickets").filter(person_id=person_id).order_by("-event__start_at", "-pk")
        rows = _attach_bounded_notification_history(rows)
        include_contact = permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request)
        return Response({"results": [_participation_payload(item, include_contact=include_contact) for item in rows]})

