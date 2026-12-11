"""Requeue a failed VMI file delivery for the worker."""

import logging
from typing import cast

from django.core.management.base import BaseCommand, CommandError, CommandParser
from ivaas_core.api import LogField

from dpw_vmi_adapter.services import requeue_failed_file

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    """Reset one terminal file failure after its cause has been resolved."""

    help = "Requeue a VMI delivery in FAILED_FILE by delivery ID."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("delivery_id", type=int)

    def handle(self, *args: object, **options: object) -> None:
        delivery_id = cast(int, options["delivery_id"])
        if not requeue_failed_file(delivery_id):
            raise CommandError(f"No VMI delivery with ID '{delivery_id}' is has FAILED_FILE status.")
        logger.info(
            "DPW VMI file delivery requeued.",
            extra={
                LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.requeued",
                LogField.DELIVERY_ID.value: delivery_id,
            },
        )
        self.stdout.write(f"Requeued VMI delivery {delivery_id}.")
