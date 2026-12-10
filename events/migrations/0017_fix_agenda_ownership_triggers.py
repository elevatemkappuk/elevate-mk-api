from django.db import migrations


FORWARD_SQL = """
DROP TRIGGER IF EXISTS events_eventagenda_owner_immutable ON events_eventagenda;
DROP TRIGGER IF EXISTS events_eventagendaitem_owner_immutable ON events_eventagendaitem;
DROP TRIGGER IF EXISTS events_eventspeaker_owner_immutable ON events_eventspeaker;
DROP FUNCTION IF EXISTS events_agenda_ownership_guard();
DROP FUNCTION IF EXISTS events_eventagenda_ownership_guard();
DROP FUNCTION IF EXISTS events_eventagendaitem_ownership_guard();
DROP FUNCTION IF EXISTS events_eventspeaker_ownership_guard();

CREATE FUNCTION events_eventagenda_ownership_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.event_id IS DISTINCT FROM NEW.event_id THEN
        RAISE EXCEPTION 'EventAgenda ownership is immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION events_eventagendaitem_ownership_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.agenda_id IS DISTINCT FROM NEW.agenda_id THEN
        RAISE EXCEPTION 'EventAgendaItem ownership is immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION events_eventspeaker_ownership_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.event_id IS DISTINCT FROM NEW.event_id THEN
        RAISE EXCEPTION 'EventSpeaker ownership is immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER events_eventagenda_owner_immutable
BEFORE UPDATE OF event_id ON events_eventagenda
FOR EACH ROW EXECUTE FUNCTION events_eventagenda_ownership_guard();

CREATE TRIGGER events_eventagendaitem_owner_immutable
BEFORE UPDATE OF agenda_id ON events_eventagendaitem
FOR EACH ROW EXECUTE FUNCTION events_eventagendaitem_ownership_guard();

CREATE TRIGGER events_eventspeaker_owner_immutable
BEFORE UPDATE OF event_id ON events_eventspeaker
FOR EACH ROW EXECUTE FUNCTION events_eventspeaker_ownership_guard();
"""


REVERSE_SQL = ""

# The pre-0017 shared trigger implementation is intentionally not restored on
# rollback: it references table-specific OLD/NEW columns and is defective.
# Keeping corrected triggers in place is safer than reintroducing that state.
LEGACY_REVERSE_SQL = """
DROP TRIGGER IF EXISTS events_eventspeaker_owner_immutable ON events_eventspeaker;
DROP TRIGGER IF EXISTS events_eventagendaitem_owner_immutable ON events_eventagendaitem;
DROP TRIGGER IF EXISTS events_eventagenda_owner_immutable ON events_eventagenda;
DROP FUNCTION IF EXISTS events_eventspeaker_ownership_guard();
DROP FUNCTION IF EXISTS events_eventagendaitem_ownership_guard();
DROP FUNCTION IF EXISTS events_eventagenda_ownership_guard();

CREATE FUNCTION events_agenda_ownership_guard()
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

CREATE TRIGGER events_eventagenda_owner_immutable
BEFORE UPDATE OF event_id ON events_eventagenda
FOR EACH ROW EXECUTE FUNCTION events_agenda_ownership_guard();

CREATE TRIGGER events_eventagendaitem_owner_immutable
BEFORE UPDATE OF agenda_id ON events_eventagendaitem
FOR EACH ROW EXECUTE FUNCTION events_agenda_ownership_guard();

CREATE TRIGGER events_eventspeaker_owner_immutable
BEFORE UPDATE OF event_id ON events_eventspeaker
FOR EACH ROW EXECUTE FUNCTION events_agenda_ownership_guard();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0016_event_agenda_foundation"),
    ]

    operations = [
        migrations.RunSQL(FORWARD_SQL, REVERSE_SQL),
    ]
