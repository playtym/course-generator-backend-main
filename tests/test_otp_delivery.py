import os

import resend
from dotenv import load_dotenv

# Load environment variables (API Key)
load_dotenv()

# Configure Resend
resend.api_key = os.getenv("RESEND_API_KEY")

# The Corporate Target
recipient = "aditya.ganguli@tatanexarc.com"

# 1. Subject Line Strategy: Put the code IN the subject
# This is a strong "transactional" signal that bypasses marketing filters.
subject = "928374 is your DeepCoach verification code"

# 2. Content Strategy: Zero Links
# We intentionally remove ALL hyperlinks. No http://... anywhere.
html_content = """
<div style="font-family: sans-serif; font-size: 16px; color: #333;">
    <p>Hello,</p>
    <p>Please use the following verification code to sign in:</p>
    <p style="font-size: 24px; font-weight: bold; margin: 16px 0;">928374</p>
    <p>This code will expire in 10 minutes.</p>
    <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;" />
    <p style="font-size: 12px; color: #666;">
        If you didn't request this, you can safely ignore this email.
    </p>
</div>
"""

# Plain text fallback is crucial for spam scores
text_content = "Hello, Your verification code is: 928374. This code expires in 10 minutes."

print(f"Sending OTP test to {recipient} from auth@deepcoach.co...")

try:
    r = resend.Emails.send({
        "from": "DeepCoach <auth@deepcoach.co>",
        "to": recipient,
        "subject": subject,
        "html": html_content,
        "text": text_content
    })
    print(f"✅ Success! Resend ID: {r.get('id')}")
    print("Check your corporate inbox/spam now.")
except Exception as e:
    print(f"❌ Failed: {e}")
