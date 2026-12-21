from django.test import TestCase
from django.utils import timezone

from documents.models import IssuedDocument
from documents.utils import generate_document_number


class IssuedDocumentNumberingTests(TestCase):
    def test_allocator_keeps_existing_numbers_and_returns_unique_sequential_values(self):
        prefix = f"DOC-{timezone.localdate().year}-"
        IssuedDocument.objects.create(
            document_number=f"{prefix}00042",
            title="سجل سابق",
            content="محتوى سابق",
        )

        first_number = generate_document_number()
        self.assertEqual(first_number, f"{prefix}00043")
        IssuedDocument.objects.create(
            document_number=first_number,
            title="وثيقة جديدة",
            content="محتوى جديد",
        )
        self.assertEqual(generate_document_number(), f"{prefix}00044")
