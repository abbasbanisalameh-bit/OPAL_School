import hashlib
import hmac
import json
from decimal import Decimal

from django.test import TestCase, override_settings

from learning_platform.models import LearningAccount, LearningPaymentEvent, LearningPaymentOrder, LearningSubscriptionCard, LearningSubscriptionPlan
from learning_platform.payment_services import create_payment_order, process_payment_webhook


@override_settings(OPAL_LEARNING_PAYMENT_WEBHOOK_SECRET="webhook-test-secret")
class PaymentWebhookOrderingTests(TestCase):
    def setUp(self):
        self.learner = LearningAccount.objects.create(email="ordering@example.com", full_name="متعلم")
        self.plan = LearningSubscriptionPlan.objects.create(
            name="خطة", slug="webhook-order-plan", duration=LearningSubscriptionCard.Duration.MONTHLY,
            price=Decimal("10.000"), currency="JOD", grants_all_subjects=True,
        )
        self.order, _ = create_payment_order(self.learner, self.plan, idempotency_key="webhook-order-test")

    def send(self, event_id, event_type):
        payload = {
            "event_id": event_id, "event_type": event_type,
            "merchant_order_id": self.order.public_id, "reference": "provider-001",
            "amount": "10.000", "currency": "JOD",
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        signature = hmac.new(b"webhook-test-secret", raw, hashlib.sha256).hexdigest()
        return process_payment_webhook(raw, signature)

    def test_late_failure_does_not_reverse_paid_order_or_card(self):
        self.send("paid-first", "payment.paid")
        self.order.refresh_from_db()
        card_id = self.order.subscription_card_id
        self.send("failed-later", "payment.failed")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, LearningPaymentOrder.Status.PAID)
        self.assertEqual(self.order.subscription_card_id, card_id)
        self.assertEqual(LearningPaymentEvent.objects.count(), 2)
        self.assertEqual(LearningSubscriptionCard.objects.count(), 1)
        _, _, created = self.send("failed-later", "payment.failed")
        self.assertFalse(created)

    def test_failure_before_payment_can_be_reconciled_by_success(self):
        self.send("failed-first", "payment.failed")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, LearningPaymentOrder.Status.FAILED)
        self.send("paid-later", "payment.paid")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, LearningPaymentOrder.Status.PAID)
