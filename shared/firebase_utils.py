"""Firebase credentials shared by the analyzer and the insights phase."""

from firebase_admin import credentials


def get_firebase_credentials(config) -> credentials.Certificate:
    """Create Firebase credentials from config.

    Args:
        config: Configuration object with Firebase attributes

    Returns:
        Firebase Certificate credentials
    """
    return credentials.Certificate(
        {
            "type": "service_account",
            "project_id": config.FIREBASE_PROJECT_ID,
            "client_email": config.FIREBASE_CLIENT_EMAIL,
            "private_key": config.FIREBASE_PRIVATE_KEY,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )
