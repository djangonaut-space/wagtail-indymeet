from datetime import datetime

from django.test import Client
from django.test import TestCase
from django.urls import reverse
import time_machine

from accounts.factories import UserFactory
from home.factories import SessionFactory
from home.factories import SurveyFactory
from home.factories import UserSurveyResponseFactory


@time_machine.travel("2023-11-16", tick=False)
class SessionViewTests(TestCase):
    def setUp(self):
        super().setUp()
        self.client = Client()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.session_application_open = SessionFactory.create(
            application_start_date=datetime(2023, 10, 16).date(),
            application_end_date=datetime(2023, 11, 15).date(),
        )
        cls.survey = SurveyFactory.create(name="Application Survey")
        cls.session_application_open_with_survey = SessionFactory.create(
            application_start_date=datetime(2023, 10, 16).date(),
            application_end_date=datetime(2023, 11, 15).date(),
            application_url=None,
            application_survey=cls.survey,
        )
        cls.survey_url = reverse(
            "survey_response_create", kwargs={"slug": cls.survey.slug}
        )
        cls.session_application_closed = SessionFactory.create(
            invitation_date=datetime(2023, 6, 30).date(),
            application_start_date=datetime(2023, 6, 1).date(),
            application_end_date=datetime(2023, 6, 20).date(),
        )
        cls.session_application_future = SessionFactory.create(
            application_start_date=datetime(2023, 12, 1).date(),
            application_end_date=datetime(2023, 12, 31).date(),
        )
        cls.session_application_future_url = reverse(
            "session_detail", kwargs={"slug": cls.session_application_future.slug}
        )

    def test_session_list(self):
        response = self.client.get(reverse("session_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_list.html")
        self.assertContains(response, self.session_application_open.application_url)
        self.assertContains(response, self.survey_url)
        self.assertNotContains(
            response, self.session_application_closed.application_url
        )
        self.assertNotContains(response, "Your email is not confirmed!")
        self.assertNotContains(response, "You may not be able to apply for sessions")

    def test_session_list_no_application_target(self):
        """A session with no survey or URL shows no Apply link, not one to None."""
        SessionFactory.create(
            application_start_date=datetime(2023, 10, 16).date(),
            application_end_date=datetime(2023, 11, 15).date(),
            application_url=None,
        )

        response = self.client.get(reverse("session_list"))

        self.assertNotContains(response, 'href="None" target="_blank"')

    def test_session_list_email_not_confirmed(self):
        user = UserFactory.create()
        self.client.force_login(user)
        response = self.client.get(reverse("session_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_list.html")
        self.assertContains(response, self.session_application_open.application_url)
        self.assertNotContains(response, self.survey_url)
        self.assertNotContains(
            response, self.session_application_closed.application_url
        )
        self.assertContains(response, "Your email is not confirmed!")
        self.assertContains(response, "You may not be able to apply for sessions")

    def test_session_list_email_confirmed(self):
        user = UserFactory.create(email_confirmed=True)
        self.client.force_login(user)
        response = self.client.get(reverse("session_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_list.html")
        self.assertContains(response, self.session_application_open.application_url)
        self.assertContains(response, self.survey_url)
        self.assertNotContains(
            response, self.session_application_closed.application_url
        )
        self.assertNotContains(response, "Your email is not confirmed!")
        self.assertNotContains(response, "You may not be able to apply for sessions")

    def test_session_list_email_confirmed_already_applied(self):
        user = UserFactory.create(email_confirmed=True)
        survey_response = UserSurveyResponseFactory(survey=self.survey, user=user)
        self.client.force_login(user)
        response = self.client.get(reverse("session_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_list.html")
        self.assertContains(response, self.session_application_open.application_url)
        self.assertNotContains(response, self.survey_url)
        self.assertNotContains(
            response, self.session_application_closed.application_url
        )
        self.assertNotContains(response, "Your email is not confirmed!")
        self.assertNotContains(response, "You may not be able to apply for sessions")
        self.assertContains(response, "View Application")
        survey_detail_url = reverse(
            "user_survey_response", kwargs={"slug": self.survey.slug}
        )
        self.assertContains(response, survey_detail_url)

    def test_session_detail_open_application(self):
        url = reverse(
            "session_detail", kwargs={"slug": self.session_application_open.slug}
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_detail.html")
        self.assertContains(response, self.session_application_open.application_url)
        self.assertIn(
            "You have 11 hours, 59 minutes to submit your application",
            " ".join(
                response.rendered_content.split()
            ),  # Remove the non-breaking spaces
        )
        self.assertNotContains(response, "Your email is not confirmed!")
        self.assertNotContains(response, "You may not be able to apply for sessions")

    def test_session_detail_open_application_with_survey_email_not_confirmed(self):
        user = UserFactory.create()
        self.client.force_login(user)
        url = reverse(
            "session_detail",
            kwargs={"slug": self.session_application_open_with_survey.slug},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_detail.html")
        self.assertNotContains(response, self.survey_url)
        self.assertIn(
            "You have 11 hours, 59 minutes to submit your application",
            " ".join(
                response.rendered_content.split()
            ),  # Remove the non-breaking spaces
        )
        self.assertContains(response, "Your email is not confirmed!")
        self.assertContains(response, "You may not be able to apply for sessions")

    def test_session_detail_open_application_with_survey_email_confirmed(self):
        user = UserFactory.create(email_confirmed=True)
        self.client.force_login(user)
        url = reverse(
            "session_detail",
            kwargs={"slug": self.session_application_open_with_survey.slug},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_detail.html")
        self.assertContains(response, self.survey_url)
        self.assertIn(
            "You have 11 hours, 59 minutes to submit your application",
            " ".join(
                response.rendered_content.split()
            ),  # Remove the non-breaking spaces
        )
        self.assertNotContains(response, "Your email is not confirmed!")
        self.assertNotContains(response, "You may not be able to apply for sessions")

    def test_session_detail_open_application_with_survey_email_confirmed_already_applied(
        self,
    ):
        user = UserFactory.create(email_confirmed=True)
        UserSurveyResponseFactory(survey=self.survey, user=user)
        self.client.force_login(user)
        url = reverse(
            "session_detail",
            kwargs={"slug": self.session_application_open_with_survey.slug},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_detail.html")
        self.assertNotContains(response, self.survey_url)
        self.assertNotIn(
            "You have 11 hours, 59 minutes to submit your application",
            " ".join(
                response.rendered_content.split()
            ),  # Remove the non-breaking spaces
        )
        self.assertNotContains(response, "Your email is not confirmed!")
        self.assertNotContains(response, "You may not be able to apply for sessions")

    def test_session_detail_closed_application(self):
        url = reverse(
            "session_detail", kwargs={"slug": self.session_application_closed.slug}
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed("home/session/session_detail.html")
        self.assertNotContains(
            response, self.session_application_closed.application_url
        )

    def test_session_detail_future_application_anonymous(self):
        """An anonymous visitor is asked to sign up to hear when applications open."""
        response = self.client.get(self.session_application_future_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sign up to be notified when applications open")
        self.assertContains(
            response,
            f"{reverse('account_signup')}?next={self.session_application_future_url}",
        )
        self.assertNotContains(
            response, self.session_application_future.application_url
        )

    def test_session_detail_future_application_not_subscribed(self):
        """A signed-in user who isn't subscribed is sent to their email settings."""
        user = UserFactory.create(email_confirmed=True)
        self.client.force_login(user)
        response = self.client.get(self.session_application_future_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Get notified when applications open")
        self.assertContains(response, reverse("email_subscriptions"))
        self.assertNotContains(response, "Sign up to be notified")

    def test_session_detail_future_application_subscribed(self):
        """A subscribed user is told they will hear about it; no button is shown."""
        user = UserFactory.create(email_confirmed=True)
        user.profile.receiving_newsletter = True
        user.profile.save()
        self.client.force_login(user)
        response = self.client.get(self.session_application_future_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "you'll hear when applications open")
        self.assertNotContains(response, "Get notified when applications open")
        self.assertNotContains(response, "Sign up to be notified")

    def test_session_detail_open_application_has_no_notify_button(self):
        url = reverse(
            "session_detail", kwargs={"slug": self.session_application_open.slug}
        )
        response = self.client.get(url)
        self.assertNotContains(
            response, "Sign up to be notified when applications open"
        )
        self.assertNotContains(response, "Get notified when applications open")

    def test_session_detail_closed_application_has_no_notify_button(self):
        url = reverse(
            "session_detail", kwargs={"slug": self.session_application_closed.slug}
        )
        response = self.client.get(url)
        self.assertNotContains(
            response, "Sign up to be notified when applications open"
        )
        self.assertNotContains(response, "Get notified when applications open")
