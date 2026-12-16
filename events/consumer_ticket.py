"""Owner-scoped Community ticket metadata and QR projections."""

from io import BytesIO
from pathlib import Path
import re

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A5
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from community.services import is_community_eligible_user
from events.consumer_participation import (
    CommunityParticipationUnavailable,
    build_community_participation_projection,
)
from events.models import EventParticipation, Ticket
from events.registration_services import render_ticket_qr, retrieve_ticket_credential
from events.registration_services import resend_community_ticket_notification


def _owned_current_ticket(*, event_id, user):
    """Return the owner's current native ticket without loading credentials."""
    return (
        Ticket.objects.select_related("participation", "participation__event", "participation__person")
        .filter(
            participation__event_id=event_id,
            participation__person_id=user.person_id,
            participation__registration_method__in=(
                EventParticipation.RegistrationMethod.NATIVE,
                EventParticipation.RegistrationMethod.STAFF,
            ),
            is_current=True,
        )
        .first()
    )


def build_community_ticket_projection(*, event_id, user, now=None):
    """Build current ticket metadata without exposing credential material."""
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    now = now or timezone.now()
    participation_projection = build_community_participation_projection(
        event_id=event_id, user=user, now=now
    )
    ticket = _owned_current_ticket(event_id=event_id, user=user)
    if ticket is None or participation_projection["participation"] is None:
        raise CommunityParticipationUnavailable
    ticket_projection = participation_projection["participation"]["ticket"]
    if ticket_projection is None:
        raise CommunityParticipationUnavailable
    return {
        "event": participation_projection["event"],
        "participation": {
            "status": participation_projection["participation"]["status"],
            "registration_lifecycle": participation_projection["participation"]["registration_lifecycle"],
            "registration_method": participation_projection["participation"]["registration_method"],
            "reconfirmation_required": participation_projection["participation"]["reconfirmation_required"],
            "reconfirmation_deadline": participation_projection["participation"]["reconfirmation_deadline"],
            "reconfirmation_version": participation_projection["participation"]["reconfirmation_version"],
        },
        "ticket": ticket_projection,
    }


def render_community_ticket_qr(*, event_id, user, request=None, now=None):
    """Render the current owned ticket QR in memory after service revalidation."""
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    now = now or timezone.now()
    projection = build_community_ticket_projection(event_id=event_id, user=user, now=now)
    if not projection["ticket"]["effective_valid"]:
        raise PermissionDenied("The ticket is not currently valid.")
    ticket = _owned_current_ticket(event_id=event_id, user=user)
    if ticket is None:
        raise CommunityParticipationUnavailable
    return render_ticket_qr(
        ticket_public_id=ticket.public_id,
        actor=user,
        request=request,
        now=now,
        materialize_expiry=False,
    )


def queue_community_ticket_resend(*, event_id, user, request=None, now=None):
    """Queue a resend for the owner's current native or Staff-created ticket."""
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    ticket = _owned_current_ticket(event_id=event_id, user=user)
    if ticket is None:
        raise CommunityParticipationUnavailable
    return resend_community_ticket_notification(
        participation_id=ticket.participation_id,
        actor=user,
        request=request,
        now=now or timezone.now(),
    )


def _safe_ticket_filename(event_name):
    normalized = re.sub(r"[^A-Za-z0-9]+", "-", str(event_name or "")).strip("-").lower()
    normalized = normalized[:70] or "event"
    return f"elevate-mk-{normalized}-ticket.pdf"


def _format_event_datetime(event, *, now):
    local_start = timezone.localtime(event.start_at)
    date_text = local_start.strftime("%A %d %B %Y")
    time_text = local_start.strftime("%H:%M")
    if event.end_at:
        local_end = timezone.localtime(event.end_at)
        time_text = f"{time_text} to {local_end.strftime('%H:%M')}"
    return f"{date_text} - {time_text} ({event.timezone})"


def _pdf_paragraph(text, style):
    return Paragraph(str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), style)


def _cropped_logo_flowable(*, logo_path, width, height):
    """Crop transparent logo padding in memory before placing it in the PDF."""
    with PILImage.open(logo_path).convert("RGBA") as logo:
        bbox = logo.getbbox()
        if bbox:
            logo = logo.crop(bbox)
        buffer = BytesIO()
        logo.save(buffer, format="PNG")
    buffer.seek(0)
    return Image(buffer, width=width, height=height, kind="proportional")


def render_community_ticket_pdf(*, event_id, user, request=None, now=None):
    """Render a current ticket PDF entirely in memory, with final revalidation."""
    now = now or timezone.now()
    projection = build_community_ticket_projection(event_id=event_id, user=user, now=now)
    if not projection["ticket"]["effective_valid"]:
        raise PermissionDenied("The ticket is not currently valid.")
    ticket = _owned_current_ticket(event_id=event_id, user=user)
    if ticket is None:
        raise CommunityParticipationUnavailable

    qr_bytes = render_ticket_qr(
        ticket_public_id=ticket.public_id,
        actor=user,
        request=request,
        now=now,
        materialize_expiry=False,
    )
    event = ticket.participation.event
    person = ticket.participation.person
    logo_path = Path(settings.BASE_DIR) / "assets" / "branding" / "elevate-mk-logo.png"
    if not logo_path.is_file():
        raise RuntimeError("Elevate MK ticket branding is unavailable.")

    styles = getSampleStyleSheet()
    ink = colors.HexColor("#24231f")
    black = colors.HexColor("#151515")
    gold = colors.HexColor("#edc64a")
    gold_deep = colors.HexColor("#b98200")
    gold_wash = colors.HexColor("#fff8dc")
    border = colors.HexColor("#e3c45d")
    muted = colors.HexColor("#716e66")
    styles.add(ParagraphStyle(name="TicketHeader", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=gold_deep, alignment=TA_RIGHT, tracking=1.1))
    styles.add(ParagraphStyle(name="TicketEvent", parent=styles["Heading1"], fontName="Helvetica-Bold", fontSize=20, leading=23, textColor=black, alignment=TA_LEFT, spaceBefore=4 * mm, spaceAfter=4 * mm))
    styles.add(ParagraphStyle(name="TicketLabel", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=gold_deep, spaceAfter=1 * mm))
    styles.add(ParagraphStyle(name="TicketValue", parent=styles["Normal"], fontName="Helvetica", fontSize=10.5, leading=14, textColor=ink, spaceAfter=2.5 * mm))
    styles.add(ParagraphStyle(name="TicketPerson", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=14, leading=17, textColor=black))
    styles.add(ParagraphStyle(name="TicketFree", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9, leading=11, textColor=gold_deep, alignment=TA_CENTER, tracking=0.7))
    styles.add(ParagraphStyle(name="TicketReference", parent=styles["Normal"], fontName="Helvetica", fontSize=7.5, leading=9, textColor=muted, alignment=TA_CENTER))
    styles.add(ParagraphStyle(name="TicketInstruction", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=11, textColor=ink, alignment=TA_CENTER))

    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A5,
        rightMargin=15 * mm,
        leftMargin=15 * mm,
        topMargin=9 * mm,
        bottomMargin=9 * mm,
        title="Elevate MK Event Ticket",
        author="Elevate MK",
    )
    story = []
    logo = _cropped_logo_flowable(logo_path=logo_path, width=54 * mm, height=17 * mm)
    header = Table([[logo, _pdf_paragraph("EVENT TICKET", styles["TicketHeader"])]], colWidths=[78 * mm, 40 * mm], rowHeights=[22 * mm])
    header.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), gold_wash),
        ("BOX", (0, 0), (-1, -1), 0.8, border),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm),
    ]))
    story.append(header)
    story.append(_pdf_paragraph(event.name, styles["TicketEvent"]))
    details = [
        [_pdf_paragraph("DATE & TIME", styles["TicketLabel"]), _pdf_paragraph(_format_event_datetime(event, now=now), styles["TicketValue"])],
        [_pdf_paragraph("VENUE", styles["TicketLabel"]), _pdf_paragraph(event.location_name or "Venue details to be confirmed", styles["TicketValue"])],
    ]
    table = Table(details, colWidths=[28 * mm, 90 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1 * mm),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E6E1DC")),
    ]))
    participant = Table([[_pdf_paragraph("TICKET HOLDER", styles["TicketLabel"])], [_pdf_paragraph(str(person), styles["TicketPerson"])]], colWidths=[118 * mm])
    participant.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f5f1e7")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#ddd8cb")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5 * mm),
    ]))
    free_badge = Table([[_pdf_paragraph("FREE ADMISSION", styles["TicketFree"])]], colWidths=[42 * mm], hAlign="CENTER")
    free_badge.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), gold_wash), ("BOX", (0, 0), (-1, -1), 0.7, border), ("LEFTPADDING", (0, 0), (-1, -1), 3 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 3 * mm), ("TOPPADDING", (0, 0), (-1, -1), 2 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 2 * mm)]))
    story.extend([table, Spacer(1, 2 * mm), participant, Spacer(1, 3 * mm), free_badge, Spacer(1, 2 * mm)])
    qr = Image(BytesIO(qr_bytes), width=58 * mm, height=58 * mm, kind="proportional")
    qr_table = Table([[qr]], colWidths=[118 * mm], rowHeights=[61 * mm], hAlign="CENTER")
    qr_table.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 3 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 3 * mm)]))
    reference = _pdf_paragraph(f"Ticket reference: {ticket.public_id}", styles["TicketReference"])
    story.extend([qr_table, reference, Spacer(1, 2 * mm), _pdf_paragraph("Show this QR code on arrival for admission.", styles["TicketInstruction"])])
    document.build(story)
    rendered = output.getvalue()

    # Revalidate after rendering and before releasing bytes. This locks and
    # decrypts only the current ticket; no database lock is held during PDF work.
    final_projection = build_community_ticket_projection(event_id=event_id, user=user, now=timezone.now())
    if (
        not final_projection["ticket"]["effective_valid"]
        or final_projection["ticket"]["reference"] != str(ticket.public_id)
    ):
        raise PermissionDenied("The ticket is no longer currently valid.")
    retrieve_ticket_credential(
        ticket_public_id=ticket.public_id,
        actor=user,
        request=request,
        now=timezone.now(),
        materialize_expiry=False,
    )
    return rendered
