import os, json
from typing import Any

import requests
from dotenv import load_dotenv
from smartai.connection.drupal.models import DrupalContent

load_dotenv()


class DrupalManager:
    
    """
    Example:

        drupal_manager = DrupalManager()
        session_info = drupal_manager.login()
        if session_info:
            # articles = drupal_manager.get_articles(session_info)
            # print(f"Articles data: {json.dumps(articles, indent=2)}")
            data = {
                "title": "Test Article",
                "body": "This is a test article auto created",
                "type": ContentType.ARTICLE,
                "status": False
            }
            test_content = DrupalContent(**data)
            content = drupal_manager.create_content(session_info, test_content)
            print(f"Content data: {json.dumps(content, indent=2)}")
        else:
            print("Failed to login")
    """

    def __init__(self) -> None:
        """
        Initializes a DrupalManager instance by loading environment variables for
        base URL, username, and password. It sets up the login data and HTTP headers
        required for making requests to a Drupal server.
        """
        self.base_url = os.getenv("DRUPAL_BASE_URL")
        username = os.getenv("DRUPAL_USERNAME")
        password = os.getenv("DRUPAL_PASSWORD")
        self.login_data = {
            "name": username,
            "pass": password
        }
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json"
        }

    def login(self) -> dict[str, Any] | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
        url = f"{self.base_url}/user/login?_format=json"

        try:
            response = requests.post(url, data=json.dumps(self.login_data), headers=headers)

            if response.status_code == 200:
                data = response.json()
                csrf_token = data.get("csrf_token")
                logout_token = data.get("logout_token")
                current_user = data.get("current_user", {})
                session_cookie = response.cookies.get_dict()
                return {
                    "csrf_token": csrf_token,
                    "logout_token": logout_token,
                    "current_user": current_user,
                    "session_cookie": session_cookie,
                    "response": data
                }
            else:
                print(f"Login failed with status code: {response.status_code}")
                print(f"Response: {response.text}")
                return None
        except Exception as e:
            print(f"Error during login: {str(e)}")
            return None

    def get_articles(self, session_info: dict) -> Any | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-CSRF-Token": session_info["csrf_token"]
        }
        url = f"{self.base_url}/api/articles"
        session = requests.Session()
        for cookie_name, cookie_value in session_info["session_cookie"].items():
            session.cookies.set(cookie_name, cookie_value)
        response = session.get(url, headers=headers)
        if response.status_code == 200:
            return response.json()
        else:
            print(f"Failed to get articles: {response.status_code} {response.text}")
            return None

    def create_content(self, drupal_session_info: dict, drupal_content: DrupalContent) -> Any | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-CSRF-Token": drupal_session_info["csrf_token"]
        }
        url = f"{self.base_url}/node?_format=json"
        session = requests.Session()
        for cookie_name, cookie_value in drupal_session_info["session_cookie"].items():
            session.cookies.set(cookie_name, cookie_value)
        content_data = {
            # "type": [{"target_id": "article"}],
            "type": [{"target_id": drupal_content.type}],
            "title": [{"value": drupal_content.title}],
            "body": [{"value": drupal_content.body, "format": "basic_html"}],
            "status": [{"value": drupal_content.status}],
        }
        response = session.post(url, headers=headers, data=json.dumps(content_data))
        if response.status_code in [200, 201]:
            return response.json()
        else:
            print(f"Failed to create content: {response.status_code} {response.text}")
            return None
