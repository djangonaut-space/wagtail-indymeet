from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from home.widgets import PreferenceGridWidget


class PreferenceField(forms.MultiValueField):
    """Pick choices in order of preference, cleaned to the picked choices in order.

    Only the first preference is required. A choice can be picked once and a
    preference can't be skipped, so position ``n`` of the cleaned list is
    preference ``n + 1``.
    """

    default_error_messages = {
        "incomplete": _("Pick your %(first)s."),
        "duplicate": _("You picked %(choice)s more than once."),
        "skipped": _("Pick your %(missing)s before your %(next)s."),
    }

    def __init__(
        self,
        *,
        choices: list[tuple[str, str]],
        preferences: list[tuple[int, str]],
        **kwargs,
    ) -> None:
        self.choices = list(choices)
        self.preference_labels = [label for preference, label in preferences]
        fields = [
            forms.ChoiceField(
                choices=self.choices if index == 0 else [*self.choices, ("", "")],
                required=index == 0,
            )
            for index in range(len(self.preference_labels))
        ]
        super().__init__(
            fields=fields,
            widget=PreferenceGridWidget(
                choices=self.choices,
                preferences=preferences,
                attrs={"class": "w-5 h-5"},
            ),
            require_all_fields=False,
            **kwargs,
        )
        self.fields[0].error_messages["incomplete"] = self.error_messages[
            "incomplete"
        ] % {"first": self.preference_labels[0]}

    def compress(self, data_list: list[str]) -> list[str]:
        labels = dict(self.choices)
        picked: list[str] = []
        for index, choice in enumerate(data_list):
            if not choice:
                continue
            if index > len(picked):
                raise ValidationError(
                    self.error_messages["skipped"],
                    code="skipped",
                    params={
                        "missing": self.preference_labels[len(picked)],
                        "next": self.preference_labels[index],
                    },
                )
            if choice in picked:
                raise ValidationError(
                    self.error_messages["duplicate"],
                    code="duplicate",
                    params={"choice": labels[choice]},
                )
            picked.append(choice)
        return picked
