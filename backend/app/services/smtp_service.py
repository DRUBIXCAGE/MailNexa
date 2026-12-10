from __future__ import annotations

import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from app.core.config import get_app_settings
from app.models.invoice import Invoice
from app.models.order import Order


class _TrackingSMTP(smtplib.SMTP):
    last_data_response: tuple[int, bytes] | None = None

    def data(self, msg):  # type: ignore[override]
        res = super().data(msg)
        self.last_data_response = res
        return res


class _TrackingSMTPSSL(smtplib.SMTP_SSL):
    last_data_response: tuple[int, bytes] | None = None

    def data(self, msg):  # type: ignore[override]
        res = super().data(msg)
        self.last_data_response = res
        return res


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security_mode: str  # STARTTLS | SSL_TLS | NONE
    username: str
    password: str
    sender_name: str
    sender_email: str
    timeout_seconds: int = 20


@dataclass(frozen=True)
class SmtpTestResult:
    success: bool
    message: str
    smtp_code: int | None = None
    smtp_response: str | None = None


@dataclass(frozen=True)
class SmtpSendResult:
    state: str  # ACCEPTED | REJECTED | FAILED
    smtp_code: int | None
    smtp_response: str | None
    message_id: str
    error_detail: str | None = None


def _decode_smtp_bytes(raw: bytes | str | None) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace").strip()
    return str(raw).strip()


def _open_smtp_session(
    cfg: SmtpConfig,
    *,
    require_tls: bool | None = None,
) -> _TrackingSMTP | _TrackingSMTPSSL:
    enforce_tls = get_app_settings().smtp_require_tls if require_tls is None else require_tls
    context = ssl.create_default_context()
    mode = (cfg.security_mode or "STARTTLS").upper()

    if enforce_tls and mode not in ("STARTTLS", "SSL_TLS"):
        raise ssl.SSLError(
            "TLS is required (SMTP_REQUIRE_TLS=true); refusing cleartext SMTP connection."
        )

    if mode == "SSL_TLS":
        client: _TrackingSMTP | _TrackingSMTPSSL = _TrackingSMTPSSL(
            host=cfg.host,
            port=cfg.port,
            timeout=cfg.timeout_seconds,
            context=context,
        )
        client.ehlo()
    else:
        client = _TrackingSMTP(
            host=cfg.host,
            port=cfg.port,
            timeout=cfg.timeout_seconds,
        )
        client.ehlo()
        if mode == "STARTTLS":
            client.starttls(context=context)
            client.ehlo()

    if enforce_tls and not isinstance(getattr(client, "sock", None), ssl.SSLSocket):
        try:
            client.quit()
        except Exception:
            pass
        raise ssl.SSLError(
            "SMTP connection did not establish TLS; failing send rather than falling back to cleartext."
        )

    if cfg.username:
        client.login(cfg.username, cfg.password)

    return client


def test_smtp_connection(cfg: SmtpConfig) -> SmtpTestResult:
    if not cfg.host.strip():
        return SmtpTestResult(success=False, message="SMTP host is required.")
    try:
        with _open_smtp_session(cfg) as client:
            code, resp = client.noop()
            resp_text = _decode_smtp_bytes(resp)
            return SmtpTestResult(
                success=True,
                message=f"Connected to {cfg.host}:{cfg.port} ({cfg.security_mode}). Server responded: {code} {resp_text}",
                smtp_code=code,
                smtp_response=resp_text,
            )
    except smtplib.SMTPAuthenticationError as exc:
        err = _decode_smtp_bytes(exc.smtp_error)
        return SmtpTestResult(
            success=False,
            message=f"SMTP authentication failed ({exc.smtp_code}): {err}",
            smtp_code=exc.smtp_code,
            smtp_response=err,
        )
    except smtplib.SMTPResponseException as exc:
        err = _decode_smtp_bytes(exc.smtp_error)
        return SmtpTestResult(
            success=False,
            message=f"SMTP server rejected connection ({exc.smtp_code}): {err}",
            smtp_code=exc.smtp_code,
            smtp_response=err,
        )
    except (smtplib.SMTPException, ssl.SSLError, OSError) as exc:
        return SmtpTestResult(
            success=False,
            message=f"Could not connect to {cfg.host}:{cfg.port}: {exc}",
        )


def build_invoice_email_message(
    *,
    order: Order,
    invoice: Invoice,
    sender_name: str,
    sender_email: str,
    pdf_path: Path,
    envelope_token: str | None = None,
    unsubscribe_token: str | None = None,
    custom_subject: str | None = None,
    custom_html: str | None = None,
    inline_image_png: bytes | None = None,
    business_profile: dict[str, str] | None = None,
) -> tuple[EmailMessage, str]:
    from app.modules.templates.html_engine import render_html_template

    sender_domain = sender_email.partition("@")[2] or "localhost"
    message_id = make_msgid(domain=sender_domain)

    subject = f"Invoice {invoice.invoice_number} for Order {order.order_number}"
    if custom_subject and custom_subject.strip():
        subject = render_html_template(
            custom_subject.strip(),
            order,
            invoice,
            sender_name=sender_name,
            sender_email=sender_email,
            business_profile=business_profile,
            escape_html=False,
        )

    msg = EmailMessage()
    msg["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
    msg["To"] = order.customer.email
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if envelope_token:
        msg["X-MailNexa-Job-Token"] = envelope_token
    if unsubscribe_token:
        base_url = get_app_settings().app_base_url.rstrip("/")
        unsub_url = f"{base_url}/u/{unsubscribe_token}"
        msg["List-Unsubscribe"] = f"<mailto:unsub@{sender_domain}>, <{unsub_url}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    total_str = f"{invoice.currency} {invoice.grand_total:,.2f}"
    items_plain = "\n".join(
        f"  - {item.product_name} (Qty: {item.quantity.normalize()}) — {invoice.currency} {item.line_total:,.2f}"
        for item in order.items
    )

    biz = business_profile or {}
    biz_sig_parts: list[str] = []
    if (biz.get("business_name") or "").strip():
        biz_sig_parts.append((biz.get("business_name") or "").strip())
    elif sender_name or sender_email:
        biz_sig_parts.append(sender_name or sender_email)
    if (biz.get("business_phone") or "").strip():
        biz_sig_parts.append(f"Phone: {(biz.get('business_phone') or '').strip()}")
    if (biz.get("business_email") or "").strip():
        biz_sig_parts.append((biz.get("business_email") or "").strip())
    if (biz.get("business_address") or "").strip():
        biz_sig_parts.append((biz.get("business_address") or "").strip())
    sig_plain = "\n".join(biz_sig_parts) if biz_sig_parts else (sender_name or sender_email)
    sig_html = "<br>".join(sig_plain.splitlines())

    plain_body = (
        f"Hello {order.customer.name},\n\n"
        f"Please find your invoice attached.\n\n"
        f"Order ID: {order.order_number}\n"
        f"Invoice Number: {invoice.invoice_number}\n"
        f"Total: {total_str}\n\n"
        f"Items:\n{items_plain}\n\n"
        f"Regards,\n{sig_plain}\n"
    )

    items_html = "".join(
        f"<tr><td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;'>{item.product_name}</td>"
        f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;text-align:right;'>{item.quantity.normalize()}</td>"
        f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;text-align:right;'>{invoice.currency} {item.line_total:,.2f}</td></tr>"
        for item in order.items
    )

    if custom_html and custom_html.strip():
        html_body = render_html_template(
            custom_html,
            order,
            invoice,
            sender_name=sender_name,
            sender_email=sender_email,
            business_profile=business_profile,
            escape_html=True,
        )
    else:
        html_body = f"""<!doctype html>
<html>
  <body style="font-family:Arial,Helvetica,sans-serif;color:#0f172a;line-height:1.5;">
    <div style="max-width:560px;margin:0 auto;padding:24px;border:1px solid #e2e8f0;border-radius:8px;">
      <h2 style="margin:0 0 12px 0;font-size:18px;">Invoice {invoice.invoice_number}</h2>
      <p style="margin:0 0 16px 0;">Hello {order.customer.name}, please find your invoice PDF attached.</p>
      <table style="width:100%;border-collapse:collapse;margin-bottom:16px;font-size:14px;">
        <tr><td style="padding:4px 0;color:#475569;">Order ID</td><td style="padding:4px 0;font-weight:bold;text-align:right;">{order.order_number}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;">Invoice Number</td><td style="padding:4px 0;font-weight:bold;text-align:right;">{invoice.invoice_number}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;">Grand Total</td><td style="padding:4px 0;font-weight:bold;text-align:right;">{total_str}</td></tr>
      </table>
      <table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:16px;">
        <thead>
          <tr style="background:#f8fafc;">
            <th style="padding:6px 8px;text-align:left;border-bottom:1px solid #cbd5e1;">Item</th>
            <th style="padding:6px 8px;text-align:right;border-bottom:1px solid #cbd5e1;">Qty</th>
            <th style="padding:6px 8px;text-align:right;border-bottom:1px solid #cbd5e1;">Total</th>
          </tr>
        </thead>
        <tbody>{items_html}</tbody>
      </table>
      <p style="margin:0;color:#475569;font-size:13px;">Regards,<br>{sig_html}</p>
    </div>
  </body>
</html>"""

    img_cid = None
    if inline_image_png:
        img_cid = f"invoice-{invoice.invoice_number}@{sender_domain}"
        img_snippet = (
            f'<div style="margin-top:16px;">'
            f'<img src="cid:{img_cid}" alt="Invoice {invoice.invoice_number}" '
            f'style="max-width:100%;height:auto;border:1px solid #e2e8f0;" /></div>'
        )
        if "</body>" in html_body.lower():
            import re as _re

            html_body = _re.sub(r"</body>", img_snippet + "</body>", html_body, count=1, flags=_re.IGNORECASE)
        else:
            html_body = html_body + img_snippet

    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    if inline_image_png and img_cid:
        html_part = msg.get_payload()[1]
        html_part.add_related(
            inline_image_png,
            maintype="image",
            subtype="png",
            cid=f"<{img_cid}>",
            filename=f"{invoice.invoice_number}.png",
        )

    pdf_data = pdf_path.read_bytes()
    msg.add_attachment(
        pdf_data,
        maintype="application",
        subtype="pdf",
        filename=f"{invoice.invoice_number}.pdf",
    )
    return msg, message_id


def build_test_email_message(
    *,
    sender_name: str,
    sender_email: str,
    recipient: str,
    unsubscribe_token: str | None = None,
) -> tuple[EmailMessage, str]:
    sender_domain = sender_email.partition("@")[2] or "localhost"
    message_id = make_msgid(domain=sender_domain)

    msg = EmailMessage()
    msg["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
    msg["To"] = recipient
    msg["Subject"] = "MailNexa SMTP Test Email"
    msg["Message-ID"] = message_id
    if unsubscribe_token:
        base_url = get_app_settings().app_base_url.rstrip("/")
        msg["List-Unsubscribe"] = (
            f"<mailto:unsub@{sender_domain}>, <{base_url}/u/{unsubscribe_token}>"
        )
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    msg.set_content(
        f"This is a test email from MailNexa.\n\n"
        f"Sender: {sender_name or sender_email} <{sender_email}>\n"
        f"Message-ID: {message_id}\n"
    )
    msg.add_alternative(
        f"""<!doctype html>
<html>
  <body style="font-family:Arial,Helvetica,sans-serif;color:#0f172a;">
    <div style="max-width:520px;margin:0 auto;padding:20px;border:1px solid #e2e8f0;border-radius:8px;">
      <h2 style="margin:0 0 8px 0;font-size:18px;">MailNexa SMTP Test Email</h2>
      <p style="margin:0 0 12px 0;">Your SMTP configuration delivered this test message.</p>
      <p style="margin:0;color:#475569;font-size:13px;">Message-ID: {message_id}</p>
    </div>
  </body>
</html>""",
        subtype="html",
    )
    return msg, message_id


def send_email_via_smtp(
    cfg: SmtpConfig,
    msg: EmailMessage,
    message_id: str,
    *,
    envelope_from: str | None = None,
    require_tls: bool | None = None,
) -> SmtpSendResult:
    """Send an EmailMessage via real SMTP and record the genuine server response."""
    try:
        with _open_smtp_session(cfg, require_tls=require_tls) as client:
            refused = client.send_message(msg, from_addr=envelope_from) if envelope_from else client.send_message(msg)
            if refused:
                first_rcpt, (code, err) = next(iter(refused.items()))
                err_text = _decode_smtp_bytes(err)
                return SmtpSendResult(
                    state="REJECTED",
                    smtp_code=code,
                    smtp_response=f"{code} {err_text}".strip(),
                    message_id=message_id,
                    error_detail=f"Recipient {first_rcpt} was rejected: {code} {err_text}",
                )
            if client.last_data_response is not None:
                code, resp = client.last_data_response
                resp_text = _decode_smtp_bytes(resp)
                return SmtpSendResult(
                    state="ACCEPTED",
                    smtp_code=code,
                    smtp_response=f"{code} {resp_text}".strip(),
                    message_id=message_id,
                )
            return SmtpSendResult(
                state="ACCEPTED",
                smtp_code=250,
                smtp_response="250 Accepted",
                message_id=message_id,
            )
    except smtplib.SMTPRecipientsRefused as exc:
        first_rcpt, (code, err) = next(iter(exc.recipients.items()))
        err_text = _decode_smtp_bytes(err)
        return SmtpSendResult(
            state="REJECTED",
            smtp_code=code,
            smtp_response=f"{code} {err_text}".strip(),
            message_id=message_id,
            error_detail=f"Recipient {first_rcpt} was rejected: {code} {err_text}",
        )
    except smtplib.SMTPSenderRefused as exc:
        err_text = _decode_smtp_bytes(exc.smtp_error)
        return SmtpSendResult(
            state="REJECTED",
            smtp_code=exc.smtp_code,
            smtp_response=f"{exc.smtp_code} {err_text}".strip(),
            message_id=message_id,
            error_detail=f"Sender rejected by SMTP server: {exc.smtp_code} {err_text}",
        )
    except smtplib.SMTPDataError as exc:
        err_text = _decode_smtp_bytes(exc.smtp_error)
        return SmtpSendResult(
            state="REJECTED",
            smtp_code=exc.smtp_code,
            smtp_response=f"{exc.smtp_code} {err_text}".strip(),
            message_id=message_id,
            error_detail=f"SMTP server rejected message data: {exc.smtp_code} {err_text}",
        )
    except smtplib.SMTPAuthenticationError as exc:
        err_text = _decode_smtp_bytes(exc.smtp_error)
        return SmtpSendResult(
            state="FAILED",
            smtp_code=exc.smtp_code,
            smtp_response=f"{exc.smtp_code} {err_text}".strip(),
            message_id=message_id,
            error_detail=f"SMTP authentication failed: {exc.smtp_code} {err_text}",
        )
    except smtplib.SMTPResponseException as exc:
        err_text = _decode_smtp_bytes(exc.smtp_error)
        return SmtpSendResult(
            state="REJECTED",
            smtp_code=exc.smtp_code,
            smtp_response=f"{exc.smtp_code} {err_text}".strip(),
            message_id=message_id,
            error_detail=f"SMTP error response: {exc.smtp_code} {err_text}",
        )
    except (smtplib.SMTPException, ssl.SSLError, OSError) as exc:
        return SmtpSendResult(
            state="FAILED",
            smtp_code=None,
            smtp_response=None,
            message_id=message_id,
            error_detail=str(exc),
        )
