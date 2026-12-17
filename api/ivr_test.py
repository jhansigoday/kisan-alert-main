"""
ivr_test.py — Interactively trigger a live physical phone call.
This script checks your Twilio credentials, auto-detects your active ngrok URL,
and places a live outbound call to your keypad or smartphone!
"""

import logging
import os
import sys
from dotenv import load_dotenv
import requests

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

# Load env variables from backend folder
env_path = os.path.join(os.path.dirname(__file__), ".env")
load_dotenv(dotenv_path=env_path)

def main():
    account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN")
    from_number = os.environ.get("TWILIO_PHONE_NUMBER")

    logger.info("AgriVaani Live Outbound Call Trigger")

    # 1. Validation check
    if not account_sid or not auth_token or not from_number:
        logger.error("Twilio credentials not fully set in .env (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER)")
        sys.exit(1)

    try:
        from twilio.rest import Client
    except ImportError:
        logger.error("Twilio library is not installed in the environment. Run: pip install twilio")
        sys.exit(1)

    client = Client(account_sid, auth_token)

    # 2. Auto-detect running ngrok tunnel URL
    ngrok_url = None
    try:
        res = requests.get("http://127.0.0.1:4040/api/tunnels", timeout=3)
        if res.status_code == 200:
            tunnels = res.json().get("tunnels", [])
            for tunnel in tunnels:
                # Find the HTTPS forwarding tunnel pointing to port 5000
                if tunnel.get("proto") == "https" and ":5000" in tunnel.get("config", {}).get("addr", ""):
                    ngrok_url = tunnel.get("public_url")
                    logger.info("Auto-detected active ngrok tunnel URL: %s", ngrok_url)
                    break
            if not ngrok_url and tunnels:
                # Fallback to the first HTTPS tunnel found if port 5000 not strictly matched
                for tunnel in tunnels:
                    if tunnel.get("proto") == "https":
                        ngrok_url = tunnel.get("public_url")
                        logger.warning("Found ngrok tunnel (different port): %s", ngrok_url)
                        break
    except Exception:
        # ngrok API not reachable
        pass

    if not ngrok_url:
        logger.info("Could not auto-detect running ngrok tunnel. Make sure 'ngrok http 5000' is running.")
        ngrok_url = input("\nOr enter your active public URL manually (e.g. https://xxxx.ngrok-free.app): ").strip()
        if not ngrok_url.startswith("http"):
            logger.error("Active public URL must start with 'http://' or 'https://'")
            sys.exit(1)

    # Clean trailing slash if present
    if ngrok_url.endswith("/"):
        ngrok_url = ngrok_url[:-1]

    sys.path.insert(0, os.path.dirname(__file__))
    try:
        from farmer_profile import get_latest_phone_number
        db_phone = get_latest_phone_number()
    except Exception:
        db_phone = ""

    # Check for default test number in environment
    env_phone = os.environ.get("TEST_PHONE_NUMBER", "").strip()
    
    to_number = ""
    if env_phone:
        logger.info("Auto-retrieved default test phone number from .env")
        to_number = env_phone
    elif db_phone:
        ans = input(f"Auto-retrieved latest registered farmer phone: {db_phone}. Call this number? (Y/n): ").strip().lower()
        if ans in ["", "y", "yes"]:
            to_number = db_phone

    if not to_number:
        to_number = input("\nEnter your phone number with country code (e.g., +91XXXXXXXXXX): ").strip()
        
    if not to_number.startswith("+"):
        logger.warning("Phone number should start with '+' and have a country code.")
        proceed = input("Do you want to proceed anyway? (y/n): ").strip().lower()
        if proceed != 'y':
            logger.info("Aborted by user.")
            sys.exit(0)

    webhook_url = f"{ngrok_url}/api/ivr/incoming-call"
    logger.info("Webhook target set to: %s", webhook_url)
    
    # Auto-update the Twilio console Incoming Phone Number webhook configuration
    try:
        incoming_numbers = client.incoming_phone_numbers.list(phone_number=from_number)
        if incoming_numbers:
            number_sid = incoming_numbers[0].sid
            client.incoming_phone_numbers(number_sid).update(
                voice_url=webhook_url,
                voice_method="POST"
            )
            logger.info("Updated Twilio Console Phone Number (%s) Webhook to: %s", from_number, webhook_url)
        else:
            logger.warning("Could not find phone number %s in your Twilio account.", from_number)
    except Exception as e:
        logger.warning("Could not auto-update Twilio phone number webhook via API: %s", e)

    logger.info("Placing outbound call...")

    try:
        call = client.calls.create(
            to=to_number,
            from_=from_number,
            url=webhook_url,
        )
        logger.info("Call triggered successfully. SID=%s Status=%s", call.sid, call.status)
    except Exception as e:
        logger.error("Error placing call: %s", e)

if __name__ == "__main__":
    main()