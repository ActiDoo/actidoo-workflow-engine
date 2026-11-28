# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import base64
import io
import logging
import mimetypes
import smtplib
import socket
import ssl
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from email.message import EmailMessage
from typing import Dict, Literal

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.requests_client import OAuth2Session
from requests import exceptions as http_errors
from urllib3.exceptions import NewConnectionError

from actidoo_wfe.helpers.http import build_url
from actidoo_wfe.helpers.markdown import markdown_to_html_document
from actidoo_wfe.helpers.string import get_boxed_text
from actidoo_wfe.settings import settings
from actidoo_wfe.testing.utils import in_test

log = logging.getLogger(__name__)

BodyFormat = Literal["text", "markdown", "html"]
SendOne = Callable[[list[str], list[str], list[str]], None]


def is_debugger_active() -> bool:
    """Return if the debugger is currently active, see https://stackoverflow.com/questions/38634988/check-if-program-runs-in-debug-mode"""
    # sys.monitoring is the new feature of Python 3.12 and newer versions of VSCode or PyCharm will use it.
    return hasattr(sys, "gettrace") and sys.gettrace() is not None or sys.monitoring.get_tool(sys.monitoring.DEBUGGER_ID) is not None


def shall_skip_sending_email() -> bool:
    return in_test() or is_debugger_active() or settings.email_skip


def log_email(
    subject: str,
    content: str,
    recipient_or_recipients_list: list[str] | str,
    attachments: Dict[str, io.BytesIO],
    cc_recipient_or_recipients_list: list[str] | str | None = None,
    body_format: BodyFormat = "text",
    bcc_recipient_or_recipients_list: list[str] | str | None = None,
):
    rec_str = ", ".join(_normalize_recipients(recipient_or_recipients_list))
    cc_list = _normalize_recipients(cc_recipient_or_recipients_list)
    cc_str = f" (cc: '{', '.join(cc_list)}')" if cc_list else ""
    bcc_list = _normalize_recipients(bcc_recipient_or_recipients_list)
    bcc_str = f" (bcc: '{', '.join(bcc_list)}')" if bcc_list else ""
    attachment_list = "\n\nATTACH: " + ", ".join(attachments.keys()) if attachments.keys() else ""
    log.info(
        f"Printing {body_format} email to '{rec_str}'{cc_str}{bcc_str}:\n" + get_boxed_text(subject + "\n\n" + content + attachment_list) + "\n",
    )


def _normalize_recipients(recipient_or_recipients_list: list[str] | str | None) -> list[str]:
    if recipient_or_recipients_list is None:
        return []
    if isinstance(recipient_or_recipients_list, str):
        recipient_or_recipients_list = [recipient_or_recipients_list]
    return [address.strip() for address in recipient_or_recipients_list if address and address.strip()]


def _graph_attachments_payload(attachments: Dict[str, io.BytesIO]) -> list[dict]:
    attachments_payload = []
    for name, attachment in attachments.items():
        attachment.seek(0)
        content_bytes = base64.b64encode(attachment.read()).decode("utf-8")
        attachment.seek(0)

        attachments_payload.append(
            {
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": name,
                "contentBytes": content_bytes,
            }
        )
    return attachments_payload


class MailBody:
    def __init__(self, text: str | None, html: str | None):
        if text is None and html is None:
            raise ValueError("A mail body needs a text or an html part.")
        self.text = text
        self.html = html

    @classmethod
    def from_content(cls, content: str, body_format: BodyFormat, text_alternative: str | None = None) -> "MailBody":
        if body_format == "text":
            return cls(text=content, html=None)
        if body_format == "markdown":
            return cls(text=content, html=markdown_to_html_document(content))
        if body_format == "html":
            return cls(text=text_alternative, html=content)
        raise ValueError(f"Unsupported mail body format: {body_format}")

    @property
    def preferred(self) -> str:
        return self.html if self.html is not None else self.text  # type: ignore[return-value]

    def apply_to(self, message: EmailMessage) -> None:
        if self.text is not None:
            message.set_content(self.text)
            if self.html is not None:
                message.add_alternative(self.html, subtype="html")
        else:
            message.set_content(self.html, subtype="html")


def _graph_payload(subject: str, body: MailBody, to_list: list[str], cc_list: list[str], bcc_list: list[str], attachments: Dict[str, io.BytesIO]) -> dict:
    return {
        "message": {
            "subject": subject,
            "body": {"contentType": "HTML" if body.html is not None else "Text", "content": body.preferred},
            "toRecipients": [{"emailAddress": {"address": address}} for address in to_list],
            "ccRecipients": [{"emailAddress": {"address": address}} for address in cc_list],
            "bccRecipients": [{"emailAddress": {"address": address}} for address in bcc_list],
            "attachments": _graph_attachments_payload(attachments),
        },
        "saveToSentItems": False,
    }


@contextmanager
def _graph_request() -> Iterator[None]:
    """Keep credential-bearing URLs and provider error descriptions out of tracebacks."""
    try:
        yield
    except http_errors.HTTPError as error:
        status = error.response.status_code if error.response is not None else "unknown"
        raise http_errors.HTTPError(f"Graph mail request returned HTTP {status}", response=error.response) from None
    except OAuthError as error:
        code = error.error if error.error in ("temporarily_unavailable", "server_error") else "authentication_failed"
        raise OAuthError(error=code) from None
    except Exception as error:  # noqa: BLE001 - provider exceptions can include the full token or send URL
        message = f"Graph mail request failed ({type(error).__name__})"
        if _connection_not_established(error) and not isinstance(error, (ssl.SSLError, http_errors.SSLError)):
            raise ConnectionRefusedError(message) from None
        if isinstance(
            error, (http_errors.Timeout, http_errors.ConnectionError, http_errors.ChunkedEncodingError, http_errors.ContentDecodingError, TimeoutError, ConnectionError, socket.gaierror, ssl.SSLError)
        ):
            raise type(error)(message) from None
        raise RuntimeError(message) from None


@contextmanager
def _graph_transport(subject: str, body: MailBody, attachments: Dict[str, io.BytesIO]) -> Iterator[SendOne]:
    query = {"Subscription-Key": settings.email_subscription_key}
    scope = "https://graph.microsoft.com/.default"
    client_id = settings.email_client_id
    client_secret = settings.email_client_secret

    with OAuth2Session(
        client_id=client_id,
        client_secret=client_secret,
        scope=scope,
    ) as client:
        # Fetch token
        timeout = settings.email_request_timeout_seconds
        with _graph_request():
            client.fetch_token(build_url(settings.email_token_endpoint, query), grant_type="client_credentials", timeout=timeout)
            send_endpoint_with_key = build_url(settings.email_send_endpoint, query)

        def send(to_list: list[str], cc_list: list[str], bcc_list: list[str]) -> None:
            payload = _graph_payload(subject, body, to_list, cc_list, bcc_list, attachments)
            with _graph_request():
                response = client.post(url=send_endpoint_with_key, json=payload, timeout=timeout)
                response.raise_for_status()

        yield send


def _smtp_message(subject: str, body: MailBody, from_address: str, to_list: list[str], cc_list: list[str], bcc_list: list[str], attachments: Dict[str, io.BytesIO]) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = from_address
    message["To"] = ", ".join(to_list)
    if cc_list:
        message["Cc"] = ", ".join(cc_list)
    if bcc_list:
        # send_message delivers to these addresses but never transmits the header
        message["Bcc"] = ", ".join(bcc_list)
    body.apply_to(message)

    for name, attachment in attachments.items():
        attachment.seek(0)
        data = attachment.read()
        attachment.seek(0)

        mime_type, _ = mimetypes.guess_type(name)
        maintype, subtype = ("application", "octet-stream")
        if mime_type:
            maintype, subtype = mime_type.split("/", 1)

        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return message


@contextmanager
def _smtp_transport(subject: str, body: MailBody, attachments: Dict[str, io.BytesIO]) -> Iterator[SendOne]:
    host = settings.email_smtp_host
    port = settings.email_smtp_port
    username = settings.email_smtp_username
    password = settings.email_smtp_password
    from_address = settings.email_from_address or settings.email_smtp_username

    if not host:
        raise ValueError("SMTP host is not configured (email_smtp_host).")
    if not from_address:
        raise ValueError("No sender configured (email_from_address or email_smtp_username).")

    context = ssl.create_default_context()
    timeout = settings.email_request_timeout_seconds
    if settings.email_smtp_use_ssl:
        connection = smtplib.SMTP_SSL(host, port, context=context, timeout=timeout)
    else:
        connection = smtplib.SMTP(host, port, timeout=timeout)

    with connection as server:
        if not settings.email_smtp_use_ssl:
            server.ehlo()
            if settings.email_smtp_use_tls:
                server.starttls(context=context)
                server.ehlo()
        if username or password:
            server.login(username, password)

        def send(to_list: list[str], cc_list: list[str], bcc_list: list[str]) -> None:
            server.send_message(_smtp_message(subject, body, from_address, to_list, cc_list, bcc_list, attachments))

        yield send


class TemporaryMailFailure(Exception):
    """The provider could not accept this message and a later attempt may succeed."""


class MailDeliveryUnknown(Exception):
    """Sending started and the provider may already have accepted the message."""


def _connection_not_established(error: BaseException | None) -> bool:
    # Requests wraps urllib3's connection refusal/DNS failure in a ConnectionError.
    while error is not None:
        if isinstance(error, (http_errors.ConnectTimeout, NewConnectionError, ConnectionRefusedError)):
            return True
        error = error.__cause__ or error.__context__
    return False


def _raise_mail_failure(error: Exception, sending: bool, partially_sent: bool) -> None:
    if partially_sent:
        raise MailDeliveryUnknown("Some envelopes were already accepted") from error
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        if error.recipients and all(400 <= code < 500 for code, _ in error.recipients.values()):
            raise TemporaryMailFailure("SMTP temporarily refused all recipients") from error
        raise error
    if isinstance(error, smtplib.SMTPResponseException):
        if 400 <= error.smtp_code < 500:
            raise TemporaryMailFailure(f"SMTP temporarily refused the request ({error.smtp_code})") from error
        raise error
    if isinstance(error, http_errors.HTTPError) and error.response is not None:
        status = error.response.status_code
        if status == 429 or (not sending and status >= 500):
            raise TemporaryMailFailure(f"Mail service temporarily refused the request ({status})") from error
        if sending and (status == 408 or status >= 500):
            raise MailDeliveryUnknown(f"Mail service returned {status} after submission") from error
        raise error
    if not sending and isinstance(error, OAuthError) and error.error in ("temporarily_unavailable", "server_error"):
        raise TemporaryMailFailure("Mail authentication service temporarily unavailable") from error
    if isinstance(error, (ssl.SSLError, http_errors.SSLError)):
        raise error
    if _connection_not_established(error):
        raise TemporaryMailFailure("Could not connect to the mail service") from error
    if isinstance(error, (TimeoutError, ConnectionError, socket.gaierror, smtplib.SMTPServerDisconnected, http_errors.Timeout, http_errors.ConnectionError)):
        if sending:
            raise MailDeliveryUnknown("Connection lost before acceptance was confirmed") from error
        raise TemporaryMailFailure("Mail service unavailable before submission") from error
    if sending and isinstance(error, (http_errors.ChunkedEncodingError, http_errors.ContentDecodingError)):
        raise MailDeliveryUnknown("Mail service response was interrupted") from error
    raise error


def send_mail(
    subject: str,
    content: str,
    recipient_or_recipients_list: list[str] | str,
    attachments: Dict[str, io.BytesIO],
    cc_recipient_or_recipients_list: list[str] | str | None = None,
    body_format: BodyFormat = "text",
    text_alternative: str | None = None,
    *,
    bcc_recipient_or_recipients_list: list[str] | str | None = None,
    recipients_see_each_other: bool = False,
    classify_delivery_errors: bool = False,
) -> bool:
    """Sends an email via Microsoft Graph API or SMTP.

    Args:
        subject (str): The subject of the email.
        content (str): The body of the email in the given body_format.
        recipient_or_recipients_list (list[str] | str): The recipient(s) of the email.
        attachments (dict[str, io.BytesIO]): The file-like objects to be attached to the email, keyed by file name.
        cc_recipient_or_recipients_list (list[str] | str | None): Optional cc recipient(s) of the email.
            Needs recipients_see_each_other. Dropped when the recipient override is active.
        body_format ("text" | "markdown" | "html"): How to interpret content. "markdown" is rendered to HTML
            with raw HTML escaped and the Markdown source sent as plain-text alternative. "html" is sent as-is;
            the caller is responsible for escaping any untrusted values.
        text_alternative (str | None): Plain-text alternative for body_format "html". Ignored otherwise.
        bcc_recipient_or_recipients_list (list[str] | str | None): Optional hidden recipient(s). They get a copy
            of every mail that goes out. Dropped when the recipient override is active.
        recipients_see_each_other (bool): Send one mail to all recipients and cc recipients, so everyone
            sees every address. Otherwise each recipient gets a mail of their own.
        classify_delivery_errors (bool): Distinguish a temporary refusal from an unknown delivery outcome for queued notifications.

    Returns:
        bool: True if the mail was handed to a transport, False if nothing was sent
            (no recipient, test/debug mode or email_skip).

    Raises:
        ValueError: If cc recipients are given without recipients_see_each_other.
        Exception: If sending the email fails with an exception.
    """

    # Prepend email subject prefix if it exists
    if settings.email_subject_prefix is not None and isinstance(
        settings.email_subject_prefix,
        str,
    ):
        subject = settings.email_subject_prefix + " " + subject

    # Append email subject suffix if it exists
    if settings.email_subject_suffix is not None and isinstance(
        settings.email_subject_suffix,
        str,
    ):
        subject = subject + " " + settings.email_subject_suffix

    override_recipients_list = settings.email_override_recipients_list
    override_recipients_enable = settings.email_override_recipients_enable
    recipients_list = _normalize_recipients(recipient_or_recipients_list)
    cc_list = _normalize_recipients(cc_recipient_or_recipients_list)
    bcc_list = _normalize_recipients(bcc_recipient_or_recipients_list)

    if cc_list and not recipients_see_each_other:
        raise ValueError("Cc recipients are visible to everyone in the mail. Pass recipients_see_each_other=True to send them.")
    if not recipients_list:
        log.warning(f"Not sending email '{subject}': no recipient.")
        return False

    if override_recipients_enable or len(override_recipients_list) > 0:
        recipients_list = override_recipients_list
        cc_list = []
        bcc_list = []

    body = MailBody.from_content(content, body_format, text_alternative)

    # Skip sending email in test/debug mode or when email_skip is set
    if shall_skip_sending_email():
        log_email(subject, content, recipients_list, attachments, cc_list, body_format, bcc_list)
        return False

    transport = (settings.email_transport or "GRAPH").upper()
    if transport == "SMTP":
        open_transport = _smtp_transport
    elif transport == "GRAPH":
        open_transport = _graph_transport
    else:
        raise ValueError(f"Unsupported email transport configured: {settings.email_transport}")

    if recipients_see_each_other:
        envelopes = [(recipients_list, cc_list, bcc_list)]
    else:
        envelopes = [([recipient], [], bcc_list) for recipient in recipients_list]

    successful_recipients: list[str] = []
    submission_error = None
    try:
        with open_transport(subject, body, attachments) as send:
            try:
                for to_list, envelope_cc_list, envelope_bcc_list in envelopes:
                    send(to_list, envelope_cc_list, envelope_bcc_list)
                    successful_recipients.extend(to_list)
            except Exception as error:
                # An SMTP QUIT error can mask the reply to the message itself.
                submission_error = error
                raise
    except Exception as error:
        log.error(
            f"error while sending email via {transport} to '{recipients_list}' (cc: '{cc_list}', bcc: '{bcc_list}'). Successful before was '{successful_recipients}'. Attachments = {list(attachments.keys())}"
        )
        if classify_delivery_errors:
            if successful_recipients == recipients_list and successful_recipients:
                # All envelopes were accepted before the transport failed to close.
                return True
            _raise_mail_failure(submission_error or error, sending=submission_error is not None, partially_sent=bool(successful_recipients))
        raise

    return True


def send_text_mail(
    subject: str,
    content: str,
    recipient_or_recipients_list: list[str] | str,
    attachments: Dict[str, io.BytesIO],
    cc_recipient_or_recipients_list: list[str] | str | None = None,
    *,
    bcc_recipient_or_recipients_list: list[str] | str | None = None,
    recipients_see_each_other: bool = False,
) -> bool:
    """Sends a plain text email, see send_mail."""
    return send_mail(
        subject=subject,
        content=content,
        recipient_or_recipients_list=recipient_or_recipients_list,
        attachments=attachments,
        cc_recipient_or_recipients_list=cc_recipient_or_recipients_list,
        body_format="text",
        bcc_recipient_or_recipients_list=bcc_recipient_or_recipients_list,
        recipients_see_each_other=recipients_see_each_other,
    )
