from smartai.connection.email_manager import EmailSender


def get_email_sender(profile: str = "default"):
    return EmailSender(profile=profile)