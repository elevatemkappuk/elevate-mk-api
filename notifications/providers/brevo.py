import logging
import json
import base64
from dataclasses import dataclass

from brevo import Brevo
from brevo.transactional_emails import (
    SendTransacEmailRequestReplyTo,
    SendTransacEmailRequestSender,
    SendTransacEmailRequestToItem,
)
from django.conf import settings

from notifications.exceptions import (
    TransactionalEmailConfigurationError,
    TransactionalEmailError,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TransactionalEmailDeliveryResult:
    provider: str
    provider_message_id: str | None


class BrevoTransactionalEmailProvider:
    provider_name = "brevo"

    def __init__(self, *, api_key, sender_email, sender_name, reply_to_email="", reply_to_name=""):
        self.api_key = api_key
        self.sender_email = sender_email
        self.sender_name = sender_name
        self.reply_to_email = reply_to_email
        self.reply_to_name = reply_to_name

    @classmethod
    def from_settings(cls):
        return cls(
            api_key=settings.BREVO_API_KEY,
            sender_email=settings.BREVO_SENDER_EMAIL,
            sender_name=settings.BREVO_SENDER_NAME,
            reply_to_email=settings.BREVO_REPLY_TO_EMAIL,
            reply_to_name=settings.BREVO_REPLY_TO_NAME,
        )

    def send(
        self,
        *,
        recipient_email,
        recipient_name=None,
        template_id=None,
        template_params=None,
        subject=None,
        html_content=None,
        attachments=None,
    ):
        """Preserve the existing template/parameter delivery contract."""
        return self._send(
            recipient_email=recipient_email,
            recipient_name=recipient_name,
            template_id=template_id,
            template_params=template_params,
            subject=subject,
            html_content=html_content,
            attachments=attachments,
        )

    def send_html(
        self,
        *,
        recipient_email,
        recipient_name=None,
        subject,
        html_content,
        attachments=None,
    ):
        """Deliver repository-rendered HTML without a Brevo template ID."""
        if not subject or not html_content:
            raise TransactionalEmailConfigurationError(
                "A subject and HTML content are required for direct HTML delivery."
            )
        return self._send(
            recipient_email=recipient_email,
            recipient_name=recipient_name,
            template_id=None,
            template_params=None,
            subject=subject,
            html_content=html_content,
            attachments=attachments,
        )

    def _send(
        self,
        *,
        recipient_email,
        recipient_name=None,
        template_id=None,
        template_params=None,
        subject=None,
        html_content=None,
        attachments=None,
    ):
        self._validate_configuration()
        template_id = self._normalize_template_id(template_id)
        if template_id is None and not (subject and html_content):
            raise TransactionalEmailConfigurationError(
                "A template ID or a subject with HTML content is required for transactional email delivery."
            )

        request = {
            "sender": SendTransacEmailRequestSender(
                email=self.sender_email,
                name=self.sender_name,
            ),
            "to": [
                SendTransacEmailRequestToItem(
                    email=recipient_email,
                    name=recipient_name,
                )
            ],
        }
        if template_id is not None:
            request["template_id"] = template_id
            request["params"] = template_params or {}
        if subject is not None:
            request["subject"] = subject
        if html_content is not None:
            request["html_content"] = html_content
        if attachments:
            request["attachment"] = [
                {"name": item["name"], "content": base64.b64encode(item["content"]).decode("ascii")}
                for item in attachments
            ]
        if self.reply_to_email:
            request["reply_to"] = SendTransacEmailRequestReplyTo(
                email=self.reply_to_email,
                name=self.reply_to_name or self.sender_name,
            )

        try:
            result = Brevo(api_key=self.api_key).transactional_emails.send_transac_email(**request)
        except Exception as error:
            error_code = self._safe_error_code(error)
            logger.error(
                "Brevo transactional email delivery failed. status=%s code=%s exception_type=%s failure_category=%s template_id=%s payload_fields=%s",
                getattr(error, "status_code", None),
                error_code,
                type(error).__name__,
                self._safe_failure_category(error),
                template_id,
                ",".join(sorted(request.keys())),
            )
            raise TransactionalEmailError("Transactional email delivery failed.") from error

        message_id = getattr(result, "message_id", None)
        logger.info(
            "Brevo transactional email delivered. template_id=%s message_id=%s",
            template_id,
            message_id,
        )
        return TransactionalEmailDeliveryResult(
            provider=self.provider_name,
            provider_message_id=message_id,
        )

    def _validate_configuration(self):
        missing = [
            name
            for name, value in (
                ("BREVO_API_KEY", self.api_key),
                ("BREVO_SENDER_EMAIL", self.sender_email),
                ("BREVO_SENDER_NAME", self.sender_name),
            )
            if not value
        ]
        if missing:
            raise TransactionalEmailConfigurationError(
                "Transactional email delivery is not configured: " + ", ".join(missing)
            )

    @staticmethod
    def _normalize_template_id(template_id):
        if template_id in (None, ""):
            return None
        try:
            template_id = int(template_id)
        except (TypeError, ValueError) as error:
            raise TransactionalEmailConfigurationError(
                "Transactional email template ID must be a positive integer."
            ) from error
        if template_id <= 0:
            raise TransactionalEmailConfigurationError(
                "Transactional email template ID must be a positive integer."
            )
        return template_id

    @staticmethod
    def _safe_error_code(error):
        body = getattr(error, "body", None)
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except json.JSONDecodeError:
                body = None
        if not isinstance(body, dict):
            return None
        return body.get("code")

    @staticmethod
    def _safe_failure_category(error):
        """Classify provider failures without recording exception text or payload data."""
        status_code = getattr(error, "status_code", None)
        try:
            status_code = int(status_code)
        except (TypeError, ValueError):
            status_code = None
        if status_code == 429:
            return "provider_rate_limit"
        if status_code is not None and 400 <= status_code < 500:
            return "provider_rejection"
        if status_code is not None and status_code >= 500:
            return "provider_server_error"

        exception_name = type(error).__name__.lower()
        if any(token in exception_name for token in ("timeout", "timedout")):
            return "network_timeout"
        if any(token in exception_name for token in ("connection", "connect", "transport", "protocol")):
            return "network_connection"
        if any(token in exception_name for token in ("parse", "json", "decode", "validation", "serialization")):
            return "response_processing"
        return "unknown_provider_failure"
