from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from admissions.models import StudentRegistration, TransportRoute
from core.models import School
from parent_portal.models import Family, FamilyStudent
from students.models import Student

from .models import TransportAssignment, TransportDriver, TransportTrip
from .services import active_trip_for_parent
from .views import _transport_trip_payload


class ParentTransportSchoolScopeTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة الأسرة")
        self.external_school = School.objects.create(name="مدرسة خارجية")
        self.parent = User.objects.create_user("transport-parent")
        self.family = Family.objects.create(
            school=self.school,
            user=self.parent,
            guardian_name="ولي أمر النقل",
        )
        self.student = Student.objects.create(
            student_number="TRANSPORT-EXTERNAL-1",
            full_name="طالب مدرسة خارجية",
            grade="الصف الأول",
        )
        self.registration = StudentRegistration.objects.create(
            school=self.external_school,
            registration_number="TRANSPORT-REG-EXTERNAL-1",
            student=self.student,
            first_name="طالب",
            full_name=self.student.full_name,
            transport_type="both",
        )
        FamilyStudent.objects.create(family=self.family, student=self.student)

        driver_user = User.objects.create_user("transport-driver-external")
        self.driver = TransportDriver.objects.create(
            user=driver_user,
            name="سائق المدرسة الخارجية",
            phone="0790000000",
        )
        external_route = TransportRoute.objects.create(
            school=self.external_school,
            name="مسار خارجي",
        )
        self.external_trip = TransportTrip.objects.create(
            school=self.external_school,
            route=external_route,
            driver=self.driver,
            service_date=date(2026, 12, 19),
            direction=TransportTrip.MORNING,
            vehicle_type=TransportTrip.VEHICLE_BUS,
            status=TransportTrip.ACTIVE,
        )
        self.assignment = TransportAssignment.objects.create(
            registration=self.registration,
            driver=self.driver,
            morning_trip=self.external_trip,
        )

    def test_parent_cannot_discover_another_schools_active_trip(self):
        self.assertIsNone(active_trip_for_parent(self.parent))

        self.client.force_login(self.parent)
        response = self.client.get(reverse("transport:tracking-api"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["trips"], [])

    def test_trip_payload_excludes_registrations_owned_by_another_school(self):
        driver_user = User.objects.create_user("transport-driver-local")
        local_driver = TransportDriver.objects.create(
            user=driver_user,
            name="سائق المدرسة الحالية",
            phone="0790000001",
        )
        local_route = TransportRoute.objects.create(
            school=self.school,
            name="مسار المدرسة الحالية",
        )
        local_trip = TransportTrip.objects.create(
            school=self.school,
            route=local_route,
            driver=local_driver,
            service_date=date(2026, 12, 19),
            direction=TransportTrip.MORNING,
            vehicle_type=TransportTrip.VEHICLE_BUS,
            status=TransportTrip.ACTIVE,
        )
        self.assignment.morning_trip = local_trip
        self.assignment.driver = local_driver
        self.assignment.save(update_fields=["morning_trip", "driver", "updated_at"])

        payload = _transport_trip_payload(
            local_trip,
            allowed_family_ids={self.family.pk},
        )

        self.assertEqual(payload["students"], [])
