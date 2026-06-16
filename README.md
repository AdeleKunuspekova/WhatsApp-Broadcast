# WhatsApp Broadcast Script

This is a Python script that reads a list of phone numbers and messages from a Google Sheet and sends them via the official WhatsApp Business Cloud API. It supports rate limiting, exponential backoff, and a dry-run mode for safe testing.

## Prerequisites

1. **Python 3.7+**
2. **WhatsApp Business Cloud API Setup**: You need a Meta Developer account, an app with the WhatsApp product added, and a generated Access Token and Phone Number ID.
3. **Google Cloud Console Setup**:
   - Enable the Google Sheets API and Google Drive API.
   - Create a Service Account and download its JSON key file.
   - Share your target Google Sheet with the Service Account email address.

## Installation

1. Clone or download this repository.
2. Install the required Python packages:

   ```bash
   pip install -r requirements.txt
   ```

## Configuration

1. **Google Sheets Credentials**:
   Place your downloaded Service Account JSON key file in the project directory and name it `credentials.json` (or update `CREDENTIALS_FILE` in your `.env`).

2. **Google Sheet Structure**:
   Create a Google Sheet (default name is "WhatsApp Broadcast") and ensure it has the following exact column headers in the first row:
   - `Phone Number`
   - `Message Text`
   - `Status`
   - `Timestamp`

3. **Environment Variables**:
   Copy the example environment file and fill in your details:

   ```bash
   cp .env.example .env
   ```

   Edit the `.env` file with your specific configuration:
   - `WHATSAPP_TOKEN`: Your Meta API Bearer Token.
   - `PHONE_NUMBER_ID`: Your Meta Phone Number ID.
   - `MODE`: Set to `live` to actually send messages. (Defaults to `dry-run` for testing).
   - `SHEET_NAME`: Name of your Google Sheet.
   - `CREDENTIALS_FILE`: Path to your Google credentials JSON file.

## Usage

Run the script from the command line:

```bash
python broadcast.py
```

### Execution Modes

- **Dry-run Mode (Default)**: Validates phone numbers and logs what would happen without actually sending messages or updating the sheet. It's recommended to run this first.
- **Live Mode**: Actively sends messages through the WhatsApp API and updates the "Status" and "Timestamp" columns in your Google Sheet in real-time. To use live mode, set `MODE=live` in your `.env` file or export it in your shell.

## Features

- **Idempotency**: Skips rows that have "Success" in the Status column.
- **Sanitization**: Automatically cleans phone numbers (removes spaces, dashes) and ensures E.164 format.
- **Rate Limiting Handling**: Implements exponential backoff if the WhatsApp API returns a 429 Too Many Requests status.
- **Real-time Tracking**: Updates the Google Sheet row-by-row as messages are sent.
