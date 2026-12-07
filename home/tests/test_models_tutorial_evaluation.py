"""Tests for the TutorialEvaluation model itself."""

from django.test import TestCase
from django.utils import timezone

from home.factories import (
    SessionFactory,
    SurveyFactory,
    UserSurveyResponseFactory,
    VolunteerApplicationSurveyFactory,
)
from home.models import TutorialEvaluation


def _evaluation(**kwargs):
    """An evaluation of a response to a session's Djangonaut application survey."""
    survey = SurveyFactory(session=None)
    SessionFactory(application_survey=survey)
    response = UserSurveyResponseFactory(survey=survey)
    return TutorialEvaluation.objects.create(user_survey_response=response, **kwargs)


class TutorialEvaluationTests(TestCase):
    def test_is_passing(self):
        """is_passing is true only for a CORRECT result."""
        response = UserSurveyResponseFactory(survey=SurveyFactory(session=None))
        evaluation = TutorialEvaluation.objects.create(
            user_survey_response=response, result=1
        )

        self.assertTrue(evaluation.is_passing)

    def test_is_passing_false(self):
        """Neither an unevaluated (null) result nor a failing one counts as passing."""
        response = UserSurveyResponseFactory(survey=SurveyFactory(session=None))
        evaluation = TutorialEvaluation.objects.create(user_survey_response=response)

        self.assertFalse(evaluation.is_passing)

        evaluation.result = -1
        self.assertFalse(evaluation.is_passing)


class TutorialEvaluationQuerySetTests(TestCase):
    def test_due(self):
        """due() only includes evaluations marked pending."""
        pending = _evaluation(pending=True)
        _evaluation(pending=False)

        self.assertEqual(list(TutorialEvaluation.objects.due()), [pending])

    def test_needing_reminder(self):
        """needing_reminder() only includes evaluated, non-passing, unreminded evaluations."""
        needs_reminder = _evaluation(result=-1, evaluated_at=timezone.now())
        _evaluation(result=1, evaluated_at=timezone.now())  # passing
        _evaluation(result=-1, evaluated_at=None)  # not yet evaluated
        _evaluation(
            result=-1, evaluated_at=timezone.now(), reminder_sent_at=timezone.now()
        )  # already reminded

        self.assertEqual(
            list(TutorialEvaluation.objects.needing_reminder()), [needs_reminder]
        )

    def test_only_djangonaut_applications(self):
        """due() and needing_reminder() skip responses to any survey that isn't
        a session's Djangonaut application."""
        djangonaut = _evaluation(pending=True, result=-1, evaluated_at=timezone.now())
        volunteer_survey = VolunteerApplicationSurveyFactory().survey
        other_session_survey = SurveyFactory(session=SessionFactory())
        for survey in [volunteer_survey, other_session_survey]:
            TutorialEvaluation.objects.create(
                user_survey_response=UserSurveyResponseFactory(survey=survey),
                pending=True,
                result=-1,
                evaluated_at=timezone.now(),
            )

        self.assertEqual(list(TutorialEvaluation.objects.due()), [djangonaut])
        self.assertEqual(
            list(TutorialEvaluation.objects.needing_reminder()), [djangonaut]
        )

    def test_only_djangonaut_applications_with_select_for_update(self):
        """The filter still works when the rows are locked, as the tasks do."""
        djangonaut = _evaluation(result=-1, evaluated_at=timezone.now())
        volunteer_survey = VolunteerApplicationSurveyFactory().survey
        TutorialEvaluation.objects.create(
            user_survey_response=UserSurveyResponseFactory(survey=volunteer_survey),
            result=-1,
            evaluated_at=timezone.now(),
        )

        self.assertEqual(
            list(TutorialEvaluation.objects.needing_reminder().select_for_update()),
            [djangonaut],
        )
