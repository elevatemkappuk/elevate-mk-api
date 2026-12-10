from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Exists, F, OuterRef, Q, Sum

from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    ContributionType,
    ElevateCommitment,
    FulfilmentStatus,
    Sponsor,
    SponsorshipArrangement,
    SponsorshipContribution,
)


REPORTING_CLASSIFICATIONS = ("CURRENT", "UPCOMING", "FORMER", "PROSPECTIVE")
REPORTING_SEMANTICS = "Arrangement dates overlap the inclusive period; all is unbounded."


def resolve_reporting_period(params, today):
    key = params.get("period", "current_year")
    if key == "all":
        return {"key": key, "start_date": None, "end_date": None, "semantics": REPORTING_SEMANTICS}
    if key == "custom":
        start = params["start_date"]
        end = params["end_date"]
    elif key == "selected_year":
        start = date(params["year"], 1, 1)
        end = date(params["year"], 12, 31)
    else:
        start = date(today.year, 1, 1)
        end = date(today.year, 12, 31)
    return {"key": key, "start_date": start, "end_date": end, "semantics": REPORTING_SEMANTICS}


def _overlap_filter(period):
    if period["start_date"] is None:
        return Q()
    return Q(start_date__isnull=False, start_date__lte=period["end_date"]) & (
        Q(end_date__isnull=True) | Q(end_date__gte=period["start_date"])
    )


def _count_items(queryset, field, values):
    rows = queryset.values(field).annotate(count=Count("id")).order_by(field)
    counts = {row[field]: row["count"] for row in rows}
    return [{"value": value, "count": counts.get(value, 0)} for value in values]


def _money(value):
    return value if value is not None else Decimal("0.00")


def _classification_counts(today):
    active_sponsors = Sponsor.objects.filter(is_archived=False).order_by()
    related = SponsorshipArrangement.objects.filter(sponsor_id=OuterRef("pk")).exclude(
        status__in=(ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED)
    )
    current = related.filter(start_date__isnull=False, start_date__lte=today).filter(
        Q(end_date__isnull=True) | Q(end_date__gte=today)
    )
    upcoming = related.filter(start_date__gt=today)
    classified = active_sponsors.annotate(
        has_arrangement=Exists(related),
        is_current=Exists(current),
        is_upcoming=Exists(upcoming),
    )
    counts = {
        "CURRENT": classified.filter(is_current=True).count(),
        "UPCOMING": classified.filter(is_current=False, is_upcoming=True).count(),
        "FORMER": classified.filter(is_current=False, is_upcoming=False, has_arrangement=True).count(),
        "PROSPECTIVE": classified.filter(has_arrangement=False).count(),
    }
    return [{"value": value, "count": counts[value]} for value in REPORTING_CLASSIFICATIONS]


def sponsor_reporting(*, period, today, include_private):
    arrangements = SponsorshipArrangement.objects.filter(
        sponsor__is_archived=False,
    ).filter(_overlap_filter(period)).order_by()
    confirmed = arrangements.filter(status=ArrangementStatus.CONFIRMED)
    cash_confirmed = confirmed.filter(contribution_type__in=(ContributionType.FINANCIAL, ContributionType.MIXED))
    sponsors = Sponsor.objects.all()
    financial = None
    fulfilment = None
    expiry = None
    overdue = None
    non_financial = None
    if include_private:
        financial_values = cash_confirmed.aggregate(
            agreed_amount=Sum("agreed_amount"),
            received_amount=Sum("received_amount"),
        )
        agreed = _money(financial_values["agreed_amount"])
        received = _money(financial_values["received_amount"])
        financial = {
            "arrangement_count": cash_confirmed.count(),
            "agreed_amount": agreed,
            "received_amount": received,
            "outstanding_amount": agreed - received,
        }
        contributions = SponsorshipContribution.objects.filter(arrangement__in=confirmed).order_by()
        commitments = ElevateCommitment.objects.filter(arrangement__in=confirmed).order_by()
        contribution_value = contributions.exclude(status=FulfilmentStatus.CANCELLED).aggregate(total=Sum("estimated_value_gbp"))["total"]
        commitment_value = commitments.exclude(status=FulfilmentStatus.CANCELLED).aggregate(total=Sum("estimated_value_gbp"))["total"]
        fulfilment = {
            "contributions": _count_items(contributions, "status", tuple(value for value, _ in FulfilmentStatus.choices)),
            "elevate_commitments": _count_items(commitments, "status", tuple(value for value, _ in FulfilmentStatus.choices)),
            "contribution_estimated_value_gbp": _money(contribution_value),
            "commitment_estimated_value_gbp": _money(commitment_value),
        }
        expiring = cash_confirmed.filter(
            end_date__isnull=False,
            end_date__gte=today,
            end_date__lte=today + timedelta(days=30),
        )
        expiry = {
            "within_30_days": expiring.count(),
            "agreed_amount": _money(expiring.aggregate(total=Sum("agreed_amount"))["total"]),
        }
        overdue_balances = cash_confirmed.filter(
            payment_due_date__isnull=False,
            payment_due_date__lt=today,
            agreed_amount__isnull=False,
            received_amount__lt=F("agreed_amount"),
        )
        overdue_commitments = commitments.filter(
            target_date__isnull=False,
            target_date__lt=today,
        ).exclude(status__in=(FulfilmentStatus.FULFILLED, FulfilmentStatus.CANCELLED))
        overdue = {
            "balance_count": overdue_balances.count(),
            "balance_amount": _money(overdue_balances.annotate(
                outstanding=F("agreed_amount") - F("received_amount")
            ).aggregate(total=Sum("outstanding"))["total"]),
            "commitment_count": overdue_commitments.count(),
            "commitment_estimated_value_gbp": _money(overdue_commitments.aggregate(total=Sum("estimated_value_gbp"))["total"]),
        }
        non_financial_arrangements = confirmed.filter(contribution_type=ContributionType.NON_FINANCIAL)
        non_financial_contributions = contributions.filter(arrangement__in=non_financial_arrangements)
        non_financial = {
            "arrangement_count": non_financial_arrangements.count(),
            "contribution_count": non_financial_contributions.count(),
            "by_status": _count_items(non_financial_contributions, "status", tuple(value for value, _ in FulfilmentStatus.choices)),
            "estimated_value_gbp": _money(non_financial_contributions.exclude(status=FulfilmentStatus.CANCELLED).aggregate(total=Sum("estimated_value_gbp"))["total"]),
        }
    return {
        "period": period,
        "sponsors": {
            "total": sponsors.count(),
            "active": sponsors.filter(is_archived=False).count(),
            "archived": sponsors.filter(is_archived=True).count(),
            "classification_counts": _classification_counts(today) if include_private else None,
        },
        "arrangements": {
            "total": arrangements.count(),
            "by_status": _count_items(arrangements, "status", tuple(value for value, _ in ArrangementStatus.choices)),
            "by_scope": _count_items(arrangements, "scope", tuple(value for value, _ in ArrangementScope.choices)),
            "by_contribution_type": _count_items(arrangements, "contribution_type", tuple(value for value, _ in ContributionType.choices)),
        } if include_private else None,
        "financial": financial,
        "fulfilment": fulfilment,
        "expiry": expiry,
        "overdue": overdue,
        "non_financial": non_financial,
        "financial_data_available": bool(include_private),
    }
