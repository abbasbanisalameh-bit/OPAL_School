from django.db import transaction
from django.utils import timezone

from core.models import Sequence

from .models import IssuedDocument


@transaction.atomic
def generate_document_number():
    """Return the next unique, year-prefixed document number atomically.

    The sequence is seeded from existing document numbers so installations that
    used the former count-based allocator keep their history and never restart
    at a number already issued. Cancelled documents remain in that history.
    """
    year = timezone.localdate().year
    prefix = f"DOC-{year}-"
    sequence, _created = Sequence.objects.select_for_update().get_or_create(
        key=f"issued_document_{year}",
        defaults={
            "prefix": prefix,
            "current_number": 0,
            "padding": 5,
            "yearly_reset": False,
        },
    )
    sequence.prefix = prefix
    sequence.padding = max(sequence.padding or 5, 5)

    existing_numbers = IssuedDocument.objects.filter(
        document_number__startswith=prefix
    ).values_list("document_number", flat=True)
    last_issued = max(
        (
            int(number[len(prefix):])
            for number in existing_numbers
            if number[len(prefix):].isdigit()
        ),
        default=0,
    )
    sequence.current_number = max(sequence.current_number, last_issued) + 1
    sequence.save(update_fields=["prefix", "padding", "current_number", "yearly_reset"])
    return f"{prefix}{sequence.current_number:0{sequence.padding}d}"
