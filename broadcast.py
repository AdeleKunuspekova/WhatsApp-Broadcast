import os
import sys
import time
import logging
import re
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import requests
from requests.exceptions import RequestException

import dotenv
dotenv.load_dotenv()
# ==============================================================================
# CONFIGURATION
# ==============================================================================

# Execution mode: 'dry-run' (default) or 'live'
# 'dry-run' will validate numbers and log actions but won't send messages or update the sheet.
# 'live' will send API requests and update the Google Sheet in real time.

# MODE = os.getenv("MODE", "dry-run").lower()
MODE = os.getenv("MODE")
# Central configuration dictionary for easy environment variable mapping
CONFIG = {
    # WhatsApp API Credentials
    "WHATSAPP_TOKEN": os.getenv("WHATSAPP_TOKEN"),
    "PHONE_NUMBER_ID": os.getenv("PHONE_NUMBER_ID"),
    "API_VERSION": os.getenv("API_VERSION"),

    # Google Sheets Configuration
    "SHEET_NAME": os.getenv("SHEET_NAME", "WhatsApp Broadcast"),
    "CREDENTIALS_FILE": os.getenv("CREDENTIALS_FILE", "credentials.json"),

    # Execution Pacing & Limits
    "PACING_DELAY_SECONDS": float(os.getenv("PACING_DELAY_SECONDS", "1.0")),
    "MAX_RETRIES": int(os.getenv("MAX_RETRIES", "3")),
}

# ==============================================================================
# LOGGING SETUP
# ==============================================================================
# Explicitly use Python's built-in logging module instead of print statements
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ==============================================================================
# CORE FUNCTIONS
# ==============================================================================


def init_gspread():
    """
    Initializes and returns the Google Sheet client and the specific worksheet.
    Terminates the entire script immediately via sys.exit() if credentials or sheet 
    are inaccessible to avoid cascading failures.

    Returns:
        gspread.models.Worksheet: The active Google Sheet worksheet object.
    """
    logger.info("Initializing Google Sheets connection...")
    scope = [
        'https://spreadsheets.google.com/feeds',
        'https://www.googleapis.com/auth/drive'
    ]
    try:
        # Load credentials from the specified JSON file
        creds = ServiceAccountCredentials.from_json_keyfile_name(
            CONFIG["CREDENTIALS_FILE"], scope)
        client = gspread.authorize(creds)

        # Open the specific spreadsheet and return the first sheet
        sheet = client.open(CONFIG["SHEET_NAME"]).sheet1
        logger.info(
            f"Successfully connected to Google Sheet: '{CONFIG['SHEET_NAME']}'")
        return sheet
    except FileNotFoundError:
        logger.critical(
            f"FATAL ERROR: Credentials file '{CONFIG['CREDENTIALS_FILE']}' not found.")
        sys.exit(1)
    except gspread.exceptions.SpreadsheetNotFound:
        logger.critical(
            f"FATAL ERROR: Google Sheet '{CONFIG['SHEET_NAME']}' not found. Check the name and permissions.")
        sys.exit(1)
    except Exception as e:
        logger.critical(
            f"FATAL ERROR: Could not connect to Google Sheets. Details: {e}")
        sys.exit(1)


def sanitize_phone(phone_str):
    """
    Sanitizes the phone number string.
    Removes spaces, dashes, and parentheses. Ensures it is in a format suitable
    for E.164 (starts with '+' and contains only digits).

    Args:
        phone_str (str/int): The raw phone number input from the sheet.

    Returns:
        str: A clean, valid phone number string starting with '+'.

    Raises:
        ValueError: If the number cannot be formatted to a valid format.
    """
    if not isinstance(phone_str, str):
        phone_str = str(phone_str)

    # Strip common visual separators: spaces, dashes, parentheses
    cleaned = re.sub(r'[\s\-\(\)]', '', phone_str)

    # Check if we have any invalid characters left (anything not a digit or '+')
    if re.search(r'[^\d+]', cleaned):
        raise ValueError("Contains invalid alphanumeric characters.")

    # If the number doesn't start with '+', add it.
    # (Assumption: User included country code but forgot the plus sign)
    # if not cleaned.startswith('+'):
    #     cleaned = '+' + cleaned

    # Ensure what follows the '+' are only digits and within valid length limits (up to 15 digits)
    if not re.match(r'^\d{7,15}$', cleaned):
        raise ValueError(
            "Does not match E.164 standard (invalid length or structure).")

    return cleaned


def send_whatsapp_api(phone, text, retry_count=0):
    """
    Sends a message via the official WhatsApp Business Cloud API.
    Handles rate limiting (HTTP 429) via exponential backoff and network flakiness.
    Fatally exits on authentication errors (HTTP 401/403).

    Args:
        phone (str): The destination phone number.
        text (str): The message payload.
        retry_count (int): Internal counter for recursion during retries.

    Returns:
        tuple: (bool, str) representing (Success_status, Result_Message)
    """
    url = f"https://graph.facebook.com/{CONFIG['API_VERSION']}/{CONFIG['PHONE_NUMBER_ID']}/messages"

    headers = {
        "Authorization": f"Bearer {CONFIG['WHATSAPP_TOKEN']}",
        "Content-Type": "application/json"
    }

    # The WhatsApp Cloud API expects the 'to' parameter as a string of digits WITHOUT the '+' prefix.
    api_phone = phone.lstrip('+')

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": api_phone,
        "type": "text",
        "text": {
            "preview_url": False,
            "body": text
        }
    }

    try:
        # Set a 10-second timeout to prevent the script from hanging indefinitely
        response = requests.post(url, headers=headers,
                                 json=payload, timeout=10)

        # 5. Fatal Errors: Authentication issues
        if response.status_code in (401, 403):
            logger.critical(
                f"FATAL ERROR: Authentication failed (HTTP {response.status_code}). Check your WHATSAPP_TOKEN and PHONE_NUMBER_ID.")
            sys.exit(1)

        # 3. Rate Limiting (HTTP 429)
        if response.status_code == 429:
            if retry_count < CONFIG["MAX_RETRIES"]:
                # Exponential backoff: 2s, 4s, 8s
                backoff_time = (2 ** retry_count) * 2
                logger.warning(
                    f"Rate limited (HTTP 429) for {phone}. Retrying in {backoff_time}s... (Attempt {retry_count + 1}/{CONFIG['MAX_RETRIES']})")
                time.sleep(backoff_time)
                return send_whatsapp_api(phone, text, retry_count + 1)
            else:
                logger.error(
                    f"Max retries reached for rate limiting on number {phone}.")
                return False, f"Failed: Rate limit exceeded after {CONFIG['MAX_RETRIES']} retries."

        # Raise an exception for any other 4xx or 5xx HTTP codes not explicitly handled
        response.raise_for_status()

        return True, "Success"

    except requests.exceptions.HTTPError as e:
        # Catch unexpected HTTP errors (e.g., 400 Bad Request if the number is not registered)
        error_msg = e.response.json().get("error", {}).get("message", e.response.text)
        logger.error(f"HTTP error sending to {phone}: {error_msg}")
        return False, f"Failed: HTTP {e.response.status_code} - {error_msg[:50]}"

    except RequestException as e:
        # 4. Network/Connection Flakiness (Timeouts, DNS failures, etc.)
        if retry_count < CONFIG["MAX_RETRIES"]:
            logger.warning(
                f"Network connection error for {phone}. Waiting 5s and retrying... (Attempt {retry_count + 1}/{CONFIG['MAX_RETRIES']})")
            time.sleep(5)
            return send_whatsapp_api(phone, text, retry_count + 1)
        else:
            logger.error(
                f"Connection failed entirely after {CONFIG['MAX_RETRIES']} retries for number {phone}: {e}")
            return False, "Failed: Connection Error"


def main_broadcast_loop():
    """
    Main orchestrator function.
    Reads the Google Sheet, iterates over rows, applies business logic (idempotency,
    sanitization), triggers the API call based on the execution mode, and updates the sheet.
    """
    logger.info(f"Starting WhatsApp Broadcaster in '{MODE.upper()}' mode.")

    sheet = init_gspread()

    try:
        # Retrieve all rows as a list of dictionaries. Header row determines dict keys.
        records = sheet.get_all_records()
        # Retrieve header row explicitly to reliably map column indices later
        headers = sheet.row_values(1)
    except Exception as e:
        logger.critical(
            f"FATAL ERROR: Failed to fetch records or headers from Google Sheet. Details: {e}")
        sys.exit(1)

    if not records:
        logger.info("The Google Sheet is empty. Nothing to process.")
        return

    # Verify that required columns exist in the sheet
    required_columns = ["Phone Number", "Message Text", "Status", "Timestamp"]
    for col in required_columns:
        if col not in headers:
            logger.critical(
                f"FATAL ERROR: Required column '{col}' is missing from the Google Sheet.")
            sys.exit(1)

    # Calculate 1-based column indices for updating specific cells later
    status_col_idx = headers.index("Status") + 1
    timestamp_col_idx = headers.index("Timestamp") + 1

    # Iterate over records. `get_all_records()` skips the header, so data starts at row 2.
    for idx, row in enumerate(records):
        sheet_row_index = idx + 2

        phone_raw = row.get("Phone Number", "")
        message_text = row.get("Message Text", "")
        status = row.get("Status", "")

        # 1. Idempotency Check: Skip rows already successfully processed
        if str(status).strip().lower() == "success":
            logger.debug(
                f"Row {sheet_row_index}: Skipping '{phone_raw}' (already marked as Success).")
            continue

        # Skip visually empty rows
        if not phone_raw or not message_text:
            logger.debug(
                f"Row {sheet_row_index}: Missing phone number or message text. Skipping.")
            continue

        # 2. Number Sanitization & Validation
        try:
            phone_clean = sanitize_phone(phone_raw)
        except ValueError as e:
            logger.warning(
                f"Row {sheet_row_index}: Invalid phone format '{phone_raw}' -> {e}")
            if MODE == "live":
                sheet.update_cell(sheet_row_index, status_col_idx,
                                  f"Failed: Invalid Format ({e})")
                sheet.update_cell(sheet_row_index, timestamp_col_idx,
                                  time.strftime("%Y-%m-%d %H:%M:%S"))
            continue

        # Execution Mode Logic
        if MODE == "dry-run":
            # Just log the simulated action
            logger.info(
                f"DRY-RUN: Would send message to {phone_clean}: '{message_text}'")

        elif MODE == "live":
            logger.info(f"LIVE: Sending message to {phone_clean}...")

            # Execute the API Call
            success, result_status = send_whatsapp_api(
                phone_clean, message_text)
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")

            # Update the Sheet in real-time
            try:
                # We do two separate API calls here to guarantee both cells update correctly.
                # In highly optimized scenarios, batch_update could be used, but cell-by-cell
                # fulfills the "immediate tracking" requirement strictly.
                sheet.update_cell(
                    sheet_row_index, status_col_idx, result_status)
                sheet.update_cell(
                    sheet_row_index, timestamp_col_idx, timestamp)
            except Exception as e:
                logger.error(
                    f"Row {sheet_row_index}: Failed to update Google Sheet status: {e}")

            # Log the outcome
            if success:
                logger.info(
                    f"Row {sheet_row_index}: Message successfully sent to {phone_clean}.")
            else:
                logger.error(
                    f"Row {sheet_row_index}: Failed to send message to {phone_clean} -> {result_status}")

            # 6. Pacing: Add a configurable delay between successful/attempted sends
            logger.debug(
                f"Pacing: Waiting {CONFIG['PACING_DELAY_SECONDS']}s...")
            time.sleep(CONFIG["PACING_DELAY_SECONDS"])

    logger.info(
        f"WhatsApp Broadcast processing completed in '{MODE.upper()}' mode.")


if __name__ == "__main__":
    # Ensure the script handles unexpected root-level crashes gracefully
    try:
        main_broadcast_loop()
    except KeyboardInterrupt:
        logger.info(
            "\nExecution interrupted by user (Ctrl+C). Exiting cleanly.")
        sys.exit(0)
    except Exception as e:
        logger.critical(f"FATAL ERROR: An unexpected error occurred: {e}")
        sys.exit(1)
