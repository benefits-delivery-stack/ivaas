"""Process due DPW VMI document deliveries in a separate scheduled process."""

from django.core.management.base import BaseCommand, CommandError, CommandParser

from dpw_vmi_adapter.worker import process_due_deliveries


class Command(BaseCommand):
    """Run due delivery batches and exit when the queue is drained."""

    help = "Process due DPW VMI document deliveries."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--batch-size", type=int, default=20)

    def handle(self, *args: object, **options: object) -> None:
        batch_size = options["batch_size"]
        if not isinstance(batch_size, int) or batch_size < 1:
            raise CommandError("--batch-size must be positive")
        while process_due_deliveries(batch_size=batch_size) == batch_size:
            pass
