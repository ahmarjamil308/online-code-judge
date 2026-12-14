import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

SMTP_HOST = os.getenv("SMTP_HOST", "mailpit")
SMTP_PORT = int(os.getenv("SMTP_PORT", "1025"))
FROM_EMAIL = os.getenv("FROM_EMAIL", "noreply@codejudge.local")

def send_email(to_email: str, subject: str, body: str) -> bool:
    msg = MIMEMultipart()
    msg["From"] = FROM_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=5) as server:
            server.sendmail(FROM_EMAIL, [to_email], msg.as_string())
        return True
    except Exception as e:
        print(f"Email send failed to {to_email}: {e}")
        return False

def send_welcome_email(to_email: str, full_name: str, role: str, temp_password: str = ""):
    body = f"Hello {full_name},\n\nYour {role} account on Online Code Judge has been created.\n"
    if temp_password:
        body += f"Temporary Password: {temp_password}\n"
    body += "\nPlease log in to get started."
    return send_email(to_email, "Welcome to Online Code Judge Platform", body)

def send_verification_email(to_email: str, token: str):
    link = f"http://localhost:8000/api/auth/verify?token={token}"
    body = f"Please verify your email address by visiting:\n{link}\n\nToken: {token}"
    return send_email(to_email, "Verify Your Email - Online Code Judge", body)

def send_password_reset_email(to_email: str, token: str):
    body = f"Use the following token to reset your password:\nReset Token: {token}"
    return send_email(to_email, "Password Reset Request - Online Code Judge", body)

def send_results_released_email(to_email: str, full_name: str, test_title: str):
    body = f"Hello {full_name},\n\nResults for '{test_title}' have been released by your instructor. Log in to view your final scores and feedback."
    return send_email(to_email, f"Results Released: {test_title}", body)
