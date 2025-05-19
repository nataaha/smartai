import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from typing import List, Optional, Union
from pathlib import Path

from smartai.utils.config import sync_init_config

class EmailSender:
    """
    @example
        # Initialize with default profile
        sender = EmailSender()
        
        # Or specify a different profile
        # sender = EmailSender(profile="gmail")
        
        # Send a simple email
        sender.send_email(
            to_emails="recipient@example.com",
            subject="Test Email",
            body="This is a test email sent from Python."
        )
        
        # Send email with attachments
        sender.send_email(
            to_emails=["recipient1@example.com", "recipient2@example.com"],
            cc_emails="manager@example.com",
            subject="Report with Attachments",
            body="Please find attached the monthly report.",
            body_html="<h1>Monthly Report</h1><p>Please find attached the monthly report.</p>",
            attachments=["report.pdf", "data.xlsx"]
        )
    """
    def __init__(self, profile: str = "default"):
        """
        Initialize the email sender with configuration from YAML file.
        
        Args:
            config_path: Path to YAML configuration file
            profile: Which SMTP profile to use from the config file
        """
        self.profile = profile
        self.smtp_config = self._load_config()
        
    def _load_config(self) -> dict:
        """Load SMTP configuration from YAML file."""
        try:
            config = sync_init_config()
            return config['smtp_settings'][self.profile]
        except KeyError:
            raise Exception(f"SMTP profile '{self.profile}' not found in config file")
    
    def send_email(
        self,
        to: Union[str, List[str]],
        subject: str,
        body: str,
        attachments: Optional[List[Union[str, Path]]] = None,
        cc: Optional[Union[str, List[str]]] = None,
        bcc: Optional[Union[str, List[str]]] = None,
        body_html: Optional[str] = None,
        from_email: Optional[str] = None
    ) -> bool:
        """
        Send an email with optional attachments.
        
        Args:
            to: Single email or list of recipient emails
            subject: Email subject
            body: Plain text email body
            attachments: List of file paths to attach
            cc: Single or list of CC emails
            bcc: Single or list of BCC emails
            body_html: HTML version of email body (optional)
            from_email: Override the from email address
            
        Returns:
            bool: True if email was sent successfully
        """
        # Convert single strings to lists
        if isinstance(to, str):
            to = [to]
        if isinstance(cc, str):
            cc = [cc]
        if isinstance(bcc, str):
            bcc = [bcc]
        
        # Create message container
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = from_email or self.smtp_config['username']
        msg['To'] = ', '.join(to)
        
        if cc:
            msg['Cc'] = ', '.join(cc)
        if bcc:
            msg['Bcc'] = ', '.join(bcc)
        
        # Attach body parts
        msg.attach(MIMEText(body, 'plain'))
        if body_html:
            msg.attach(MIMEText(body_html, 'html'))
        
        # Attach files
        if attachments:
            for file_path in attachments:
                if not os.path.isfile(file_path):
                    raise FileNotFoundError(f"Attachment not found: {file_path}")
                
                with open(file_path, 'rb') as attachment:
                    part = MIMEBase('application', 'octet-stream')
                    part.set_payload(attachment.read())
                
                encoders.encode_base64(part)
                part.add_header(
                    'Content-Disposition',
                    f'attachment; filename={os.path.basename(file_path)}'
                )
                msg.attach(part)
        
        # Convert message to string
        email_message = msg.as_string()
        
        # Send the email
        try:
            with smtplib.SMTP(
                host=self.smtp_config['server'],
                port=self.smtp_config['port'],
                timeout=self.smtp_config['timeout']
            ) as server:
                if self.smtp_config['use_tls']:
                    server.starttls()
                
                server.login(
                    self.smtp_config['username'],
                    self.smtp_config['password']
                )
                
                recipients = to.copy()
                if cc:
                    recipients.extend(cc)
                if bcc:
                    recipients.extend(bcc)
                
                server.sendmail(
                    from_email or self.smtp_config['username'],
                    recipients,
                    email_message
                )
            return True
        except Exception as e:
            print(f"Failed to send email: {e}")
            return False
