from django import forms
from django.utils.translation import gettext_lazy as _


class TomSelectMultipleWidget(forms.SelectMultiple):
    """SelectMultiple widget enhanced with Tom Select for searchable multi-select UI."""

    template_name = "django/forms/widgets/tom_select_multiple.html"

    class Media:
        css = {"all": ("css/tom-select.min.css", "css/tom-select-theme.css")}
        js = ("js/tom-select.complete.min.js", "js/tom-select-init.js")

    def value_from_datadict(self, data, files, name):
        values = data.getlist(name)
        if len(values) == 1 and "," in values[0]:
            values = [v.strip() for v in values[0].split(",")]
        return values

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs)
        css_class = attrs.get("class", "")
        attrs["class"] = f"{css_class} tom-select".strip()
        return attrs


class CheckboxSelectMultipleSurvey(forms.CheckboxSelectMultiple):
    option_template_name = "home/surveys/widgets/checkbox_option.html"


class RadioSelectSurvey(forms.RadioSelect):
    option_template_name = "home/surveys/widgets/radio_option.html"


class DateSurvey(forms.DateTimeInput):
    template_name = "home/surveys/widgets/datepicker.html"


class RatingSurvey(forms.HiddenInput):
    template_name = "home/surveys/widgets/star_rating.html"
    stars = 8

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["num_ratings"] = self.num_ratings
        return context


class PreferenceGridWidget(forms.MultiWidget):
    """Pick choices in order of preference from a grid of radios.

    Each preference is its own radio group, shown as a column, so it holds one
    choice. Each choice is a row. Preferences after the first also offer "None"
    so they can be left empty.
    """

    template_name = "home/surveys/widgets/preference_grid.html"
    # The survey page styles this like its other radio questions.
    input_type = "radio"

    def __init__(
        self,
        choices: list[tuple[str, str]],
        preferences: list[tuple[int, str]],
        attrs: dict | None = None,
    ) -> None:
        self.choices = list(choices)
        self.preferences = list(preferences)
        widgets = {
            str(preference): forms.RadioSelect(
                choices=self.choices if index == 0 else self.choices_with_none
            )
            for index, (preference, label) in enumerate(self.preferences)
        }
        super().__init__(widgets, attrs)

    @property
    def choices_with_none(self) -> list[tuple[str, str]]:
        return [*self.choices, ("", _("None"))]

    def decompress(self, value: list[str] | None) -> list[str]:
        picked = [choice or "" for choice in value or []]
        return picked + [""] * (len(self.widgets) - len(picked))

    def get_context(self, name: str, value, attrs: dict | None) -> dict:
        context = super().get_context(name, value, attrs)
        columns = [
            {
                option["value"]: option
                for group_name, options, index in subwidget["optgroups"]
                for option in options
            }
            for subwidget in context["widget"]["subwidgets"]
        ]
        headers = [label for preference, label in self.preferences]
        context["widget"]["headers"] = headers
        context["widget"]["rows"] = [
            {
                "label": label,
                "cells": [
                    {"option": column.get(choice), "preference": header}
                    for column, header in zip(columns, headers)
                ],
            }
            for choice, label in self.choices_with_none
        ]
        return context
