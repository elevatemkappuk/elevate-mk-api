from notifications.providers.brevo import BrevoTransactionalEmailProvider


def send_transactional_email(
    *,
    recipient_email,
    recipient_name=None,
    template_id=None,
    template_params=None,
    subject=None,
    html_content=None,
    attachments=None,
    provider=None,
):
    """Send transactional email without exposing provider-specific details to callers."""
    provider = provider or BrevoTransactionalEmailProvider.from_settings()
    kwargs = {
        "recipient_email": recipient_email,
        "recipient_name": recipient_name,
        "template_id": template_id,
        "template_params": template_params,
        "subject": subject,
        "html_content": html_content,
    }
    if attachments:
        kwargs["attachments"] = attachments
    return provider.send(
        **kwargs,
    )


def send_transactional_html_email(
    *,
    recipient_email,
    recipient_name=None,
    subject,
    html_content,
    attachments=None,
    provider=None,
):
    """Explicitly send repository-rendered HTML without template fallback."""
    provider = provider or BrevoTransactionalEmailProvider.from_settings()
    return provider.send_html(
        recipient_email=recipient_email,
        recipient_name=recipient_name,
        subject=subject,
        html_content=html_content,
        attachments=attachments,
    )
