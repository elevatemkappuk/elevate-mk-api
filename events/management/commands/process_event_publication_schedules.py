from django.core.management.base import BaseCommand

from events.services import process_due_publication_schedules


class Command(BaseCommand):
    help = "Process due Events publication schedules with bounded retries."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *args, **options):
        schedules = process_due_publication_schedules(limit=max(1, min(options["limit"], 200)))
        self.stdout.write(self.style.SUCCESS(f"Processed {len(schedules)} event publication schedule(s)."))
