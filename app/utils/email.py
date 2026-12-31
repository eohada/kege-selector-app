import os
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

logger = logging.getLogger(__name__)

def send_email(to_email: str, subject: str, html_content: str, text_content: str = None) -> bool:
    """
    Отправляет email сообщение пользователю.

    Письма и их содержимое никогда не записываются в локальные debug-файлы.
    """
    if str(os.environ.get('SANDBOX_MODE') or '').strip().lower() in ('1', 'true', 'yes', 'on'):
        logger.info("Sandbox mode active: intercepted outgoing email (subject=%r) without SMTP delivery.", subject)
        return False

    smtp_host = os.environ.get('SMTP_HOST')
    smtp_port = os.environ.get('SMTP_PORT', '587')
    smtp_user = os.environ.get('SMTP_USER')
    smtp_password = os.environ.get('SMTP_PASSWORD')
    smtp_from = os.environ.get('SMTP_FROM') or smtp_user

    # Missing SMTP must fail closed; never simulate delivery by exposing a message body.
    if not smtp_host or not smtp_user or not smtp_password:
        logger.warning("Email delivery is unavailable because SMTP is not configured.")
        return False

    # Настройка сообщения
    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = smtp_from
    msg['To'] = to_email

    if text_content:
        msg.attach(MIMEText(text_content, 'plain', 'utf-8'))
    msg.attach(MIMEText(html_content, 'html', 'utf-8'))

    try:
        port = int(smtp_port)
        if port == 465:
            server = smtplib.SMTP_SSL(smtp_host, port, timeout=10)
        else:
            server = smtplib.SMTP(smtp_host, port, timeout=10)
            server.ehlo()
            server.starttls()
            server.ehlo()
        
        server.login(smtp_user, smtp_password)
        server.sendmail(smtp_from, [to_email], msg.as_string())
        server.quit()
        logger.info("Email successfully sent via SMTP")
        return True
    except Exception as e:
        logger.error("Failed to send email via SMTP (%s)", type(e).__name__)
        return False
