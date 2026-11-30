from typing import Optional

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template import Context
from django.template.loader import get_template, render_to_string
from django.urls import reverse

# Backends that never deliver mail, so recipient filtering is unnecessary.
LOCAL_EMAIL_BACKENDS = {
    "django.core.mail.backends.console.EmailBackend",
    "home.email_backends.SubjectFileEmailBackend",
}


def render_plain_text(template_name: str, context: dict) -> str:
    """Render a plain text template without HTML autoescaping.

    Subjects and text bodies aren't HTML, so escaping would turn
    characters like quotes into entities such as ``&quot;``.
    """
    template = get_template(template_name).template
    return template.render(Context(context, autoescape=False))


def send(
    email_template,
    recipient_list,
    context=None,
    from_email=None,
    cc_list: list[str] | None = None,
    bcc_list: list[str] | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
):
    """Send a templated email, optionally with file attachments.

    Args:
        email_template: Name of the email template directory under email/.
        recipient_list: List of recipient email addresses.
        context: Template context dict.
        from_email: Sender address; defaults to DEFAULT_FROM_EMAIL.
        cc_list: Optional list of CC recipient email addresses.
        bcc_list: Optional list of BCC recipient email addresses.
        attachments: Optional list of (filename, content, mimetype) tuples
            to attach to the email.
    """
    # Only allow emails when:
    # - in production environments
    # - in local development (DEBUG), where mail goes to Mailpit or the console
    # - in other non-prod environments when the recipient is in allowed emails
    # - when the backend is sent to the console.
    # - when the backend is local (console or files).
    if (
        settings.ENVIRONMENT != "production"
        and not settings.DEBUG
        and settings.EMAIL_BACKEND not in LOCAL_EMAIL_BACKENDS
    ):
        # When sending emails in a non-production environment, only
        # allow them to be sent to people approved testing emails.
        recipient_list = [
            recipient
            for recipient in recipient_list
            if recipient in settings.ALLOWED_EMAILS_FOR_TESTING
        ]
        cc_list = [
            recipient
            for recipient in (cc_list or [])
            if recipient in settings.ALLOWED_EMAILS_FOR_TESTING
        ]
        bcc_list = [
            recipient
            for recipient in (bcc_list or [])
            if recipient in settings.ALLOWED_EMAILS_FOR_TESTING
        ]
        if not recipient_list and not cc_list and not bcc_list:
            return

    email_context = context.copy() if context else {}
    email_context["unsubscribe_link"] = settings.BASE_URL + reverse(
        "email_subscriptions"
    )
    # Strip the newline character that our formatter is likely to add in.
    subject = render_plain_text(
        f"email/{email_template}/subject.txt", email_context
    ).strip()
    if settings.ENVIRONMENT != "production":
        subject = f"[{settings.ENVIRONMENT}] " + subject
    text = render_plain_text(f"email/{email_template}/body.txt", email_context)
    html = render_to_string(f"email/{email_template}/body.html", email_context)

    msg = EmailMultiAlternatives(
        subject=subject,
        body=text,
        from_email=from_email or settings.DEFAULT_FROM_EMAIL,
        to=recipient_list,
        cc=cc_list,
        bcc=bcc_list,
    )
    msg.attach_alternative(html, "text/html")
    for filename, content, mimetype in attachments or []:
        msg.attach(filename, content, mimetype)
    msg.send()
