import os

import resend
from fastapi import HTTPException

RESEND_API_KEY = os.getenv("RESEND_API_KEY")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")
COMPANY_NAME = "DeepCoach"
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "support@deepcoach.co")

def get_branded_email_template(magic_link: str) -> str:
    """Return branded HTML email template"""
    return f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body {{
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
                line-height: 1.6;
                color: #333;
                max-width: 600px;
                margin: 0 auto;
                padding: 20px;
                background-color: #f5f5f5;
            }}
            .container {{
                background-color: white;
                border-radius: 8px;
                padding: 40px;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            }}
            .header {{
                text-align: center;
                margin-bottom: 30px;
            }}
            .logo {{
                font-size: 28px;
                font-weight: bold;
                color: #4F46E5;
                margin-bottom: 10px;
            }}
            .title {{
                font-size: 24px;
                font-weight: 600;
                color: #1a1a1a;
                margin-bottom: 20px;
            }}
            .content {{
                font-size: 16px;
                color: #555;
                margin-bottom: 30px;
            }}
            .button {{
                display: inline-block;
                padding: 14px 32px;
                background-color: #4F46E5;
                color: white !important;
                text-decoration: none;
                border-radius: 6px;
                font-weight: 600;
                font-size: 16px;
                text-align: center;
            }}
            .button:hover {{
                background-color: #4338CA;
            }}
            .button-container {{
                text-align: center;
                margin: 30px 0;
            }}
            .footer {{
                margin-top: 40px;
                padding-top: 20px;
                border-top: 1px solid #eee;
                font-size: 14px;
                color: #777;
                text-align: center;
            }}
            .security-notice {{
                font-size: 13px;
                color: #888;
                margin-top: 20px;
                font-style: italic;
            }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="logo">{COMPANY_NAME}</div>
            </div>

            <div class="title">Sign in to your account</div>

            <div class="content">
                <p>Hello!</p>
                <p>Click the button below to securely sign in to your account:</p>
            </div>

            <div class="button-container">
                <a href="{magic_link}" class="button">Sign In to {COMPANY_NAME}</a>
            </div>


            <div class="content">
                <p>If the button doesn't work, copy and paste this link into your browser:</p>
                <p style="word-break: break-all; color: #4F46E5;">{magic_link}</p>
            </div>

            <div class="security-notice">
                🔒 If you didn't request this link, you can safely ignore this email. Someone may have mistyped their email address.
            </div>

            <div class="footer">
                <p>Need help? Contact us at <a href="mailto:{SUPPORT_EMAIL}" style="color: #4F46E5;">{SUPPORT_EMAIL}</a></p>
                <p>&copy; 2025 {COMPANY_NAME}. All rights reserved.</p>
            </div>
        </div>
    </body>
    </html>
    """

async def send_magic_link_email(email: str, token: str):
    """Send branded magic link email via Resend"""
    magic_link = f"{FRONTEND_URL}/auth/verify?token={token}"

    html_content = get_branded_email_template(magic_link)

    # Plain text fallback for email clients that don't support HTML
    text_content = f"""
    Sign in to {COMPANY_NAME}

    Click the link below to securely sign in to your account:

    {magic_link}

    If you didn't request this link, you can safely ignore this email.

    Need help? Contact us at {SUPPORT_EMAIL}
    """

    resend.api_key = RESEND_API_KEY

    params = {
        "from": f"{COMPANY_NAME} <auth@deepcoach.co>",
        "to": [email],
        "subject": f"Sign in to {COMPANY_NAME}",
        "html": html_content,
        "text": text_content
    }

    try:
        email_response = resend.Emails.send(params)
        return email_response
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="We couldn't send the email right now. Please try again in a few moments."
        )
