import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION events_agenda_ownership_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_TABLE_NAME = 'events_eventagenda' AND OLD.event_id IS DISTINCT FROM NEW.event_id THEN
        RAISE EXCEPTION 'EventAgenda ownership is immutable' USING ERRCODE = 'check_violation';
    ELSIF TG_TABLE_NAME = 'events_eventagendaitem' AND OLD.agenda_id IS DISTINCT FROM NEW.agenda_id THEN
        RAISE EXCEPTION 'EventAgendaItem ownership is immutable' USING ERRCODE = 'check_violation';
    ELSIF TG_TABLE_NAME = 'events_eventspeaker' AND OLD.event_id IS DISTINCT FROM NEW.event_id THEN
        RAISE EXCEPTION 'EventSpeaker ownership is immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION events_agenda_item_speaker_same_event_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    agenda_event_id bigint;
    speaker_event_id bigint;
BEGIN
    SELECT event_id INTO agenda_event_id
    FROM events_eventagendaitem AS item
    JOIN events_eventagenda AS agenda ON agenda.id = item.agenda_id
    WHERE item.id = NEW.agenda_item_id;

    SELECT event_id INTO speaker_event_id
    FROM events_eventspeaker
    WHERE id = NEW.event_speaker_id;

    IF agenda_event_id IS NULL OR speaker_event_id IS NULL OR agenda_event_id <> speaker_event_id THEN
        RAISE EXCEPTION 'Agenda item and EventSpeaker must belong to the same Event' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER events_eventagenda_owner_immutable
BEFORE UPDATE OF event_id ON events_eventagenda
FOR EACH ROW EXECUTE FUNCTION events_agenda_ownership_guard();

CREATE TRIGGER events_eventagendaitem_owner_immutable
BEFORE UPDATE OF agenda_id ON events_eventagendaitem
FOR EACH ROW EXECUTE FUNCTION events_agenda_ownership_guard();

CREATE TRIGGER events_eventspeaker_owner_immutable
BEFORE UPDATE OF event_id ON events_eventspeaker
FOR EACH ROW EXECUTE FUNCTION events_agenda_ownership_guard();

CREATE CONSTRAINT TRIGGER events_agenda_item_speaker_same_event
AFTER INSERT OR UPDATE ON events_eventagendaitemspeaker
DEFERRABLE INITIALLY IMMEDIATE
FOR EACH ROW EXECUTE FUNCTION events_agenda_item_speaker_same_event_guard();
"""


REVERSE_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS events_agenda_item_speaker_same_event ON events_eventagendaitemspeaker;
DROP TRIGGER IF EXISTS events_eventspeaker_owner_immutable ON events_eventspeaker;
DROP TRIGGER IF EXISTS events_eventagendaitem_owner_immutable ON events_eventagendaitem;
DROP TRIGGER IF EXISTS events_eventagenda_owner_immutable ON events_eventagenda;
DROP FUNCTION IF EXISTS events_agenda_item_speaker_same_event_guard();
DROP FUNCTION IF EXISTS events_agenda_ownership_guard();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0015_event_completed_at_event_completed_by"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EventAgenda",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("publication_status", models.CharField(choices=[("DRAFT", "Draft"), ("PUBLISHED", "Published")], default="DRAFT", max_length=16)),
                ("revision", models.PositiveBigIntegerField(default=1, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_agendas_created", to=settings.AUTH_USER_MODEL)),
                ("event", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="agenda", to="events.event")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_agendas_updated", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="EventAgendaItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True, max_length=4000)),
                ("start_at", models.DateTimeField()),
                ("revision", models.PositiveBigIntegerField(default=1, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("agenda", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="items", to="events.eventagenda")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_agenda_items_created", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_agenda_items_updated", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["start_at", "id"]},
        ),
        migrations.CreateModel(
            name="EventAgendaItemSpeaker",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("agenda_item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="speaker_links", to="events.eventagendaitem")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_agenda_speaker_links_created", to=settings.AUTH_USER_MODEL)),
                ("event_speaker", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="agenda_item_links", to="events.eventspeaker")),
            ],
        ),
        migrations.AddConstraint(
            model_name="eventagenda",
            constraint=models.CheckConstraint(condition=models.Q(("publication_status__in", ["DRAFT", "PUBLISHED"])), name="event_agenda_publication_status_valid"),
        ),
        migrations.AddConstraint(
            model_name="eventagenda",
            constraint=models.CheckConstraint(condition=models.Q(("revision__gte", 1)), name="event_agenda_revision_positive"),
        ),
        migrations.AddConstraint(
            model_name="eventagendaitem",
            constraint=models.UniqueConstraint(deferrable=models.Deferrable.IMMEDIATE, fields=("agenda", "start_at"), name="event_agenda_item_start_unique"),
        ),
        migrations.AddConstraint(
            model_name="eventagendaitem",
            constraint=models.CheckConstraint(condition=models.Q(("revision__gte", 1)), name="event_agenda_item_revision_positive"),
        ),
        migrations.AddConstraint(
            model_name="eventagendaitemspeaker",
            constraint=models.UniqueConstraint(fields=("agenda_item", "event_speaker"), name="event_agenda_item_speaker_unique"),
        ),
        migrations.RunSQL(TRIGGER_SQL, REVERSE_TRIGGER_SQL),
    ]
