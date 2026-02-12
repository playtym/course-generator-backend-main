import re

from disposable_email_domains import blocklist

# Use comprehensive blocklist from disposable-email-domains library
DISPOSABLE_DOMAINS = set(blocklist)

# Public email providers that are NOT disposable but should be blocked for corporate auth
# These are permanent, legitimate providers - but not corporate emails
PUBLIC_EMAIL_PROVIDERS = {
    # Google
    'gmail.com', 'googlemail.com',
    # Microsoft
    'outlook.com', 'hotmail.com', 'live.com', 'msn.com',
    # Yahoo
    'yahoo.com', 'yahoo.co.uk', 'yahoo.ca', 'yahoo.com.au', 'yahoo.co.in',
    'ymail.com', 'rocketmail.com',
    # Apple
    'icloud.com', 'me.com', 'mac.com',
    # AOL / Verizon
    'aol.com', 'aim.com', 'verizon.net',
    # Other major providers
    'protonmail.com', 'proton.me', 'pm.me',
    'zoho.com', 'zohomail.com',
    'mail.com', 'email.com',
    'gmx.com', 'gmx.net',
    'yandex.com', 'yandex.ru',
    'qq.com', '163.com', '126.com',
    'naver.com', 'hanmail.net', 'daum.net',
    'rediffmail.com',
    'tutanota.com', 'tutamail.com', 'tuta.io',
    'fastmail.com', 'fastmail.fm',
}

def is_corporate_email(email: str) -> bool:
    """
    Check if email is corporate (not a public/disposable domain).
    Blocks both:
    - Disposable/temporary email domains (via disposable-email-domains library)
    - Public email providers (Gmail, Yahoo, Outlook, etc.)
    """
    domain = email.split('@')[-1].lower()

    # Block disposable domains
    if domain in DISPOSABLE_DOMAINS:
        return False

    # Block public email providers
    if domain in PUBLIC_EMAIL_PROVIDERS:
        return False

    return True

def validate_email_format(email: str) -> bool:
    """Validate email format using regex"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def get_friendly_error_message(email: str) -> str:
    """
    Return user-friendly error message based on email domain.
    """
    domain = email.split('@')[-1].lower()

    # Common public email providers
    common_providers = {
        'gmail.com': 'Gmail',
        'yahoo.com': 'Yahoo',
        'outlook.com': 'Outlook',
        'hotmail.com': 'Hotmail',
        'icloud.com': 'iCloud',
        'aol.com': 'AOL'
    }

    if domain in common_providers:
        provider_name = common_providers[domain]
        return (
            f"Please use your work email (like john@company.com). "
            f"{provider_name} addresses aren't supported for course creation. "
            f"If you don't have a work email, you can still access public courses as a consumer."
        )

    # Generic message for other blocked domains
    return (
        "Please use your work email (like john@company.com). "
        "Personal and disposable emails aren't supported for course creation. "
        "If you don't have a work email, you can still access public courses as a consumer."
    )
